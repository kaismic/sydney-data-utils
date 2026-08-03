import argparse
import gzip
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import session_catalog
from session_config import (
    DEFAULT_CONFIG_FILE,
    configured_catalog_file,
    configured_output_dir,
    read_config,
)


SENSOR_GROUPS = (
    ("Acceleration", ("ax", "ay", "az"), "m/s^2"),
    ("Gyroscope", ("gx", "gy", "gz"), "rad/s"),
    ("Magnetometer", ("mx", "my", "mz"), "uT"),
    ("Pressure", ("p",), "hPa"),
)

MAX_PLOT_POINTS = 20000
PARTICIPANT_ID_PATTERN = re.compile(r"^participant_\d{3}$")
UNKNOWN = "unknown"


@dataclass(frozen=True)
class SessionRecord:
    path: Path
    session_id: str
    participant_id: str
    vehicle_type: str
    phone_position: str
    started_at_ms: int | None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Browse downloaded .json.gz sessions as line charts with left/right "
            "keyboard navigation."
        )
    )
    parser.add_argument(
        "directory",
        nargs="?",
        type=Path,
        help="Directory to scan recursively. Defaults to output-dir in the config.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_FILE,
        help=f"Session config JSON file. Defaults to {DEFAULT_CONFIG_FILE.name}.",
    )
    parser.add_argument(
        "--scan-payloads",
        action="store_true",
        help=(
            "Decode every payload before opening the viewer to populate dropdown "
            "metadata missing from sidecars. This can be slow."
        ),
    )
    args = parser.parse_args(argv)

    config = read_config(args.config)
    directory = args.directory or configured_output_dir(config)
    catalog_file = configured_catalog_file(config, directory)
    if catalog_file.exists():
        records = build_catalog_session_records(
            catalog_file,
            directory,
            scan_payloads=args.scan_payloads,
        )
    else:
        records = build_session_records(
            list_session_files(directory),
            scan_payloads=args.scan_payloads,
        )
    if not records:
        raise SystemExit(f"No .json.gz files found under {directory}")

    run_browser(records)


def list_session_files(directory):
    root = Path(directory).expanduser()
    return sorted(path for path in root.rglob("*.json.gz") if path.is_file())


def build_session_records(files, scan_payloads=False):
    records = []
    for path in files:
        metadata = load_sidecar_metadata(path)
        payload = {}
        if scan_payloads:
            try:
                payload = load_payload(path)
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                payload = {}
        records.append(session_record_for(path, payload, metadata))
    return records


def build_catalog_session_records(catalog_file, output_dir, scan_payloads=False):
    with session_catalog.connect(catalog_file) as catalog:
        rows = session_catalog.downloaded_session_rows(catalog, output_dir)
    records = []
    for metadata in rows:
        path = Path(metadata["_payload_path"])
        payload = {}
        if scan_payloads:
            try:
                payload = load_payload(path)
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                payload = {}
        records.append(session_record_for(path, payload, metadata))
    return records


def session_record_for(path, payload, metadata=None):
    metadata = metadata or {}
    return SessionRecord(
        path=Path(path),
        session_id=str(first_value(payload, metadata, "session_id") or Path(path).stem),
        participant_id=participant_id_for(path, payload, metadata),
        vehicle_type=normalized_text(
            first_value(payload, metadata, "vehicle_type", "transport_mode")
        ),
        phone_position=normalized_text(first_value(payload, metadata, "phone_position")),
        started_at_ms=integer_or_none(
            first_value(payload, metadata, "started_at_ms", "trimmed_start_ms")
        ),
    )


def load_payload(path):
    path = Path(path)
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_sidecar_metadata(path):
    path = Path(path)
    candidates = [
        path.with_suffix(f"{path.suffix}.metadata.json"),
        path.with_suffix(".metadata.json"),
    ]
    for candidate in candidates:
        if candidate.exists():
            with candidate.open("r", encoding="utf-8") as stream:
                data = json.load(stream)
            if isinstance(data, dict):
                return data
    return {}


def first_value(payload, metadata, *keys):
    for key in keys:
        for source in (payload, metadata):
            value = source.get(key)
            if value is not None and value != "":
                return value
    return None


def participant_id_for(path, payload, metadata):
    value = first_value(payload, metadata, "participant_id")
    if value:
        return str(value)
    return participant_id_from_path(path) or UNKNOWN


def participant_id_from_path(path):
    for part in Path(path).parts:
        if PARTICIPANT_ID_PATTERN.fullmatch(part):
            return part
    return None


def normalized_text(value):
    if value is None or value == "":
        return UNKNOWN
    return str(value).strip().lower() or UNKNOWN


def integer_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def prepare_series(samples, max_points=MAX_PLOT_POINTS):
    if not isinstance(samples, list) or not samples:
        raise ValueError("No samples found in session payload.")

    rows = []
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        ts = number_or_none(sample.get("ts"))
        if ts is None:
            continue
        rows.append((ts, sample))

    rows.sort(key=lambda row: row[0])
    if not rows:
        raise ValueError("No samples have a valid 'ts' timestamp.")

    if max_points and len(rows) > max_points:
        stride = max(1, (len(rows) + max_points - 1) // max_points)
        rows = rows[::stride]

    first_ts = rows[0][0]
    time_s = [(ts - first_ts) / 1000.0 for ts, _sample in rows]

    series = []
    for label, columns, unit in SENSOR_GROUPS:
        values = [sensor_value(sample, columns) for _ts, sample in rows]
        series.append(
            {
                "label": label,
                "columns": columns,
                "unit": unit,
                "time_s": time_s,
                "values": values,
                "has_values": any(value is not None for value in values),
            }
        )
    return series


def sensor_value(sample, columns):
    values = [number_or_none(sample.get(column)) for column in columns]
    if any(value is None for value in values):
        return None
    if len(values) == 1:
        return values[0]
    return math.sqrt(sum(value * value for value in values))


def number_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def session_title(payload, path):
    metadata = load_sidecar_metadata(path)
    record = session_record_for(path, payload, metadata)
    details = [
        record.session_id,
        record.participant_id,
        f"start: {format_timestamp(record.started_at_ms)}",
        record.vehicle_type,
        record.phone_position,
    ]
    return " | ".join(value for value in details if value)


def session_title_for_record(payload, record):
    details = [
        str(payload.get("session_id") or record.session_id),
        record.participant_id,
        f"start: {format_timestamp(record.started_at_ms)}",
        normalized_text(payload.get("vehicle_type") or record.vehicle_type),
        normalized_text(payload.get("phone_position") or record.phone_position),
    ]
    return " | ".join(value for value in details if value)


def format_timestamp(timestamp_ms):
    if timestamp_ms is None:
        return UNKNOWN
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).isoformat()


def session_dropdown_label(record):
    session_id = record.session_id or record.path.name
    short_session_id = session_id[:8]
    return f"{short_session_id} | {record.vehicle_type} | {record.phone_position}"


def unique_labels(records, label_fn):
    counts = defaultdict(int)
    labels = []
    for record in records:
        base_label = label_fn(record)
        counts[base_label] += 1
        if counts[base_label] == 1:
            labels.append(base_label)
        else:
            labels.append(f"{base_label} ({counts[base_label]})")
    return labels


def run_browser(records):
    try:
        import tkinter as tk
        from tkinter import ttk

        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        from matplotlib.figure import Figure
    except ImportError as exc:
        raise SystemExit(
            "Missing plotting dependency. Install matplotlib and ensure tkinter is available."
        ) from exc

    browser = SessionPlotBrowser(
        records=records,
        tk=tk,
        ttk=ttk,
        figure_cls=Figure,
        canvas_cls=FigureCanvasTkAgg,
    )
    browser.run()


class SessionPlotBrowser:
    def __init__(self, records, tk, ttk, figure_cls, canvas_cls):
        self.records = list(records)
        self.participant_records = defaultdict(list)
        for record in self.records:
            self.participant_records[record.participant_id].append(record)
        self.participants = sorted(self.participant_records)
        self.session_labels_by_participant = {
            participant: unique_labels(
                self.participant_records[participant],
                session_dropdown_label,
            )
            for participant in self.participants
        }
        self.tk = tk
        self.index = 0
        self.updating_controls = False

        self.root = tk.Tk()
        self.root.title("Session data viewer")
        self.root.geometry("1200x850")

        toolbar = ttk.Frame(self.root, padding=(8, 8, 8, 4))
        toolbar.pack(side=tk.TOP, fill=tk.X)

        self.previous_button = ttk.Button(toolbar, text="<", width=4, command=self.previous)
        self.previous_button.pack(side=tk.LEFT)

        self.next_button = ttk.Button(toolbar, text=">", width=4, command=self.next)
        self.next_button.pack(side=tk.LEFT, padx=(6, 12))

        ttk.Label(toolbar, text="Participant").pack(side=tk.LEFT)
        self.participant_var = tk.StringVar()
        self.participant_combo = ttk.Combobox(
            toolbar,
            textvariable=self.participant_var,
            values=self.participants,
            state="readonly",
            width=18,
        )
        self.participant_combo.pack(side=tk.LEFT, padx=(6, 12))
        self.participant_combo.bind("<<ComboboxSelected>>", self.on_participant_selected)

        ttk.Label(toolbar, text="Session").pack(side=tk.LEFT)
        self.session_var = tk.StringVar()
        self.session_combo = ttk.Combobox(
            toolbar,
            textvariable=self.session_var,
            state="readonly",
            width=34,
        )
        self.session_combo.pack(side=tk.LEFT, padx=(6, 12))
        self.session_combo.bind("<<ComboboxSelected>>", self.on_session_selected)

        self.status = ttk.Label(toolbar, anchor=tk.W)
        self.status.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.figure = figure_cls(figsize=(12, 8), constrained_layout=True)
        self.canvas = canvas_cls(self.figure, master=self.root)
        self.canvas.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.root.bind("<Left>", lambda _event: self.previous())
        self.root.bind("<Right>", lambda _event: self.next())
        self.root.bind("<Escape>", lambda _event: self.root.destroy())
        self.render()

    def run(self):
        self.root.mainloop()

    def previous(self):
        if self.index > 0:
            self.index -= 1
            self.render()

    def next(self):
        if self.index < len(self.files) - 1:
            self.index += 1
            self.render()

    @property
    def files(self):
        return [record.path for record in self.records]

    def on_participant_selected(self, _event=None):
        if self.updating_controls:
            return
        participant = self.participant_var.get()
        participant_records = self.participant_records.get(participant, [])
        if not participant_records:
            self.update_session_dropdown(participant)
            return

        self.index = self.records.index(participant_records[0])
        self.render()

    def on_session_selected(self, _event=None):
        if self.updating_controls:
            return
        participant = self.participant_var.get()
        selected_index = self.session_combo.current()
        if selected_index < 0:
            return
        participant_records = self.participant_records.get(participant, [])
        if selected_index >= len(participant_records):
            return
        self.index = self.records.index(participant_records[selected_index])
        self.render()

    def update_session_dropdown(self, participant, selected_record=None):
        labels = self.session_labels_by_participant.get(participant, [])
        self.session_combo.config(values=labels)
        if not labels:
            self.session_var.set("")
            return

        if selected_record in self.participant_records.get(participant, []):
            selected_index = self.participant_records[participant].index(selected_record)
            self.session_combo.current(selected_index)
            return

        self.session_combo.current(-1)
        self.session_var.set("")

    def sync_controls_to_current(self, record):
        self.updating_controls = True
        try:
            self.participant_var.set(record.participant_id)
            self.update_session_dropdown(record.participant_id, selected_record=record)
        finally:
            self.updating_controls = False

    def render(self):
        record = self.records[self.index]
        path = record.path
        self.figure.clear()
        self.sync_controls_to_current(record)
        self.status.config(
            text=f"{self.index + 1}/{len(self.records)}  {path}"
        )
        self.previous_button.config(state="normal" if self.index > 0 else "disabled")
        self.next_button.config(
            state="normal" if self.index < len(self.records) - 1 else "disabled"
        )

        try:
            payload = load_payload(path)
            samples = payload.get("samples")
            series = prepare_series(samples)
            axes = self.figure.subplots(len(SENSOR_GROUPS), 1, sharex=True)
            self.figure.suptitle(session_title_for_record(payload, record))
            for axis, item in zip(axes, series):
                plot_series(axis, item)
            axes[-1].set_xlabel("Time since first sample (seconds)")
        except Exception as exc:
            axis = self.figure.subplots(1, 1)
            axis.axis("off")
            axis.text(0.5, 0.5, str(exc), ha="center", va="center", wrap=True)

        self.canvas.draw_idle()


def plot_series(axis, item):
    axis.set_title(item["label"])
    axis.set_ylabel(item["unit"])
    axis.grid(True, alpha=0.3)

    if not item["has_values"]:
        axis.text(
            0.5,
            0.5,
            "No data",
            ha="center",
            va="center",
            transform=axis.transAxes,
        )
        return

    x_values = []
    y_values = []
    for x_value, y_value in zip(item["time_s"], item["values"]):
        if y_value is None:
            continue
        x_values.append(x_value)
        y_values.append(y_value)

    label = item["columns"][0] if len(item["columns"]) == 1 else "magnitude"
    axis.plot(x_values, y_values, linewidth=0.9, label=label)
    axis.legend(loc="upper right")


if __name__ == "__main__":
    main()
