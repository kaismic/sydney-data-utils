import argparse
import gzip
import json
import math
from pathlib import Path

from session_config import DEFAULT_CONFIG_FILE, configured_output_dir, read_config


SENSOR_GROUPS = (
    ("Acceleration", ("ax", "ay", "az"), "m/s^2"),
    ("Gyroscope", ("gx", "gy", "gz"), "rad/s"),
    ("Magnetometer", ("mx", "my", "mz"), "uT"),
    ("Pressure", ("p",), "hPa"),
)

MAX_PLOT_POINTS = 20000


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
    args = parser.parse_args(argv)

    config = read_config(args.config)
    directory = args.directory or configured_output_dir(config)
    files = list_session_files(directory)
    if not files:
        raise SystemExit(f"No .json.gz files found under {directory}")

    run_browser(files)


def list_session_files(directory):
    root = Path(directory).expanduser()
    return sorted(path for path in root.rglob("*.json.gz") if path.is_file())


def load_payload(path):
    path = Path(path)
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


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
    session_id = payload.get("session_id") or Path(path).name
    vehicle_type = payload.get("vehicle_type")
    phone_position = payload.get("phone_position")
    details = [str(session_id)]
    if vehicle_type:
        details.append(str(vehicle_type))
    if phone_position:
        details.append(str(phone_position))
    return " | ".join(details)


def run_browser(files):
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
        files=files,
        tk=tk,
        ttk=ttk,
        figure_cls=Figure,
        canvas_cls=FigureCanvasTkAgg,
    )
    browser.run()


class SessionPlotBrowser:
    def __init__(self, files, tk, ttk, figure_cls, canvas_cls):
        self.files = list(files)
        self.tk = tk
        self.index = 0

        self.root = tk.Tk()
        self.root.title("Session data viewer")
        self.root.geometry("1200x850")

        toolbar = ttk.Frame(self.root, padding=(8, 8, 8, 4))
        toolbar.pack(side=tk.TOP, fill=tk.X)

        self.previous_button = ttk.Button(toolbar, text="<", width=4, command=self.previous)
        self.previous_button.pack(side=tk.LEFT)

        self.next_button = ttk.Button(toolbar, text=">", width=4, command=self.next)
        self.next_button.pack(side=tk.LEFT, padx=(6, 12))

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

    def render(self):
        path = self.files[self.index]
        self.figure.clear()
        self.status.config(
            text=f"{self.index + 1}/{len(self.files)}  {path}"
        )
        self.previous_button.config(state="normal" if self.index > 0 else "disabled")
        self.next_button.config(
            state="normal" if self.index < len(self.files) - 1 else "disabled"
        )

        try:
            payload = load_payload(path)
            samples = payload.get("samples")
            series = prepare_series(samples)
            axes = self.figure.subplots(len(SENSOR_GROUPS), 1, sharex=True)
            self.figure.suptitle(session_title(payload, path))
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
