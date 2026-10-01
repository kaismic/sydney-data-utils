import argparse
import gzip
import json
import re
from collections import Counter, defaultdict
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


PARTICIPANT_ID_PATTERN = re.compile(r"^participant_\d{3}$")
UNKNOWN = "unknown"


@dataclass(frozen=True)
class SessionInfo:
    path: Path
    session_id: str
    participant_id: str
    collection_country_code: str | None
    device_id: str
    vehicle_type: str
    barometer_available: bool | None
    phone_position: str
    duration_seconds: float | None
    sample_count: int
    uploaded_at_ms: int | None
    file_size_bytes: int
    payload_decoded: bool


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Display summary tables for downloaded sessions under output-dir in "
            "session-download.json."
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
            "Decode every payload to fill metadata absent from sidecars. This is "
            "slower and uses memory proportional to the largest session."
        ),
    )
    parser.add_argument(
        "--country-code",
        type=country_code,
        metavar="CC",
        help=(
            "Include only sessions labelled with this two-letter collection "
            "country code (for example, KR or AU)."
        ),
    )
    args = parser.parse_args(argv)

    config = read_config(args.config)
    directory = args.directory or configured_output_dir(config)
    catalog_file = configured_catalog_file(config, directory)
    report = build_report(
        directory,
        scan_payloads=args.scan_payloads,
        catalog_file=catalog_file if catalog_file.exists() else None,
        country_code=args.country_code,
    )
    print(render_report(report))


def country_code(value):
    try:
        return normalized_country_code(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def normalized_country_code(value):
    normalized = str(value).strip().upper()
    if len(normalized) != 2 or not normalized.isalpha():
        raise ValueError("must be a two-letter country code")
    return normalized


def build_report(
    directory,
    scan_payloads=False,
    catalog_file=None,
    country_code=None,
):
    root = Path(directory).expanduser()
    if country_code is not None:
        country_code = normalized_country_code(country_code)
    if catalog_file:
        sessions, errors = load_catalog_sessions(
            root, catalog_file, scan_payloads=scan_payloads
        )
    else:
        sessions, errors = load_sessions(root, scan_payloads=scan_payloads)
    if country_code is not None:
        sessions = [
            session for session in sessions
            if session.collection_country_code == country_code
        ]
    return {
        "root": root,
        "country_code": country_code,
        "sessions": sessions,
        "errors": errors,
        "summary_rows": summary_rows(root, sessions, errors, country_code),
        "mode_count_rows": participant_mode_count_rows(sessions),
        "duration_rows": participant_duration_rows(sessions),
        "participant_rows": participant_summary_rows(sessions),
        "mode_rows": mode_summary_rows(sessions),
        "mode_barometer_rows": mode_barometer_summary_rows(sessions),
        "phone_position_rows": phone_position_rows(sessions),
        "error_rows": error_rows(errors),
    }


def load_sessions(root, scan_payloads=False):
    sessions = []
    errors = []
    for path in list_session_files(root):
        try:
            sessions.append(
                load_session_info(path, scan_payload=scan_payloads)
            )
        except Exception as exc:
            errors.append({"path": str(path), "error": str(exc)})
    return sessions, errors


def load_catalog_sessions(root, catalog_file, scan_payloads=False):
    sessions = []
    errors = []
    with session_catalog.connect(catalog_file) as catalog:
        rows = session_catalog.downloaded_session_rows(catalog, root)
    for metadata in rows:
        path = Path(metadata["_payload_path"])
        try:
            sessions.append(
                load_session_info(
                    path,
                    scan_payload=scan_payloads,
                    metadata=metadata,
                )
            )
        except Exception as exc:
            errors.append({"path": str(path), "error": str(exc)})
    return sessions, errors


def list_session_files(directory):
    root = Path(directory).expanduser()
    if not root.exists():
        return []

    files = []
    files.extend(path for path in root.rglob("*.json.gz") if is_payload_file(path))
    for path in root.rglob("*.json"):
        if not is_payload_file(path):
            continue
        gzip_twin = Path(f"{path}.gz")
        if gzip_twin.exists():
            continue
        files.append(path)
    return sorted(files)


def is_payload_file(path):
    name = path.name.lower()
    return path.is_file() and not name.endswith(".metadata.json") and not name.startswith(".")


def load_session_info(path, scan_payload=False, metadata=None):
    metadata = load_sidecar_metadata(path) if metadata is None else metadata
    payload_decoded = scan_payload or not metadata
    payload = load_json(path) if payload_decoded else {}
    if not isinstance(payload, dict):
        raise ValueError("payload JSON must be an object")
    samples = payload.get("samples")
    if not isinstance(samples, list):
        samples = []

    return SessionInfo(
        path=Path(path),
        session_id=str(first_value(payload, metadata, "session_id") or Path(path).stem),
        participant_id=participant_id_for(path, payload, metadata),
        collection_country_code=stored_country_code(
            first_value(payload, metadata, "collection_country_code")
        ),
        device_id=str(
            first_value(payload, metadata, "device_uuid", "device_id")
            or device_id_from_path(path)
            or UNKNOWN
        ),
        vehicle_type=normalized_text(
            first_value(payload, metadata, "vehicle_type", "transport_mode")
        ),
        barometer_available=sensor_available(payload, metadata, "barometer"),
        phone_position=normalized_text(
            first_value(payload, metadata, "phone_position")
        ),
        duration_seconds=duration_seconds(payload, metadata, samples),
        sample_count=sample_count(payload, metadata, samples),
        uploaded_at_ms=integer_or_none(
            first_value(payload, metadata, "uploaded_at_ms")
        ),
        file_size_bytes=metadata_file_size(metadata, path),
        payload_decoded=payload_decoded,
    )


def load_json(path):
    path = Path(path)
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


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
    path_value = participant_id_from_path(path)
    return path_value or UNKNOWN


def participant_id_from_path(path):
    for part in Path(path).parts:
        if PARTICIPANT_ID_PATTERN.fullmatch(part):
            return part
    return None


def device_id_from_path(path):
    parts = Path(path).parts
    for index, part in enumerate(parts):
        if PARTICIPANT_ID_PATTERN.fullmatch(part) and index + 1 < len(parts):
            return parts[index + 1]
    return None


def normalized_text(value):
    if value is None or value == "":
        return UNKNOWN
    return str(value).strip().lower() or UNKNOWN


def stored_country_code(value):
    if value is None:
        return None
    return str(value).strip().upper() or None


def sensor_available(payload, metadata, sensor_name):
    manifest = first_value(payload, metadata, "sensor_manifest")
    if isinstance(manifest, str):
        try:
            manifest = json.loads(manifest)
        except (TypeError, ValueError):
            return None
    if not isinstance(manifest, dict):
        return None

    sensor = manifest.get(sensor_name)
    if not isinstance(sensor, dict):
        return None
    available = sensor.get("available")
    return available if isinstance(available, bool) else None


def duration_seconds(payload, metadata, samples):
    pairs = (
        ("trimmed_start_ms", "trimmed_end_ms"),
        ("started_at_ms", "stopped_at_ms"),
    )
    for start_key, end_key in pairs:
        start = integer_or_none(first_value(payload, metadata, start_key))
        end = integer_or_none(first_value(payload, metadata, end_key))
        if start is not None and end is not None and end >= start:
            return (end - start) / 1000.0

    timestamps = [
        ts for ts in (integer_or_none(sample.get("ts")) for sample in samples if isinstance(sample, dict))
        if ts is not None
    ]
    if timestamps:
        return (max(timestamps) - min(timestamps)) / 1000.0
    return None


def sample_count(payload, metadata, samples):
    value = integer_or_none(first_value(payload, metadata, "sample_count"))
    if value is not None:
        return value
    return len(samples)


def integer_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def metadata_file_size(metadata, path):
    value = integer_or_none(metadata.get("_file_size_bytes"))
    return value if value is not None else Path(path).stat().st_size


def summary_rows(root, sessions, errors, country_code=None):
    total_duration = sum_duration(session.duration_seconds for session in sessions)
    rows = [
        ("Output directory", str(root)),
        ("Session files indexed", str(len(sessions))),
        (
            "Payloads decoded",
            str(sum(session.payload_decoded for session in sessions)),
        ),
        ("Read/parse errors", str(len(errors))),
        ("Participants", str(len({session.participant_id for session in sessions}))),
        ("Devices", str(len({session.device_id for session in sessions}))),
        ("Transport modes", str(len({session.vehicle_type for session in sessions}))),
        ("Total duration", format_duration(total_duration)),
        ("Total samples", format_int(sum(session.sample_count for session in sessions))),
        ("Total payload bytes", format_bytes(sum(session.file_size_bytes for session in sessions))),
        ("Earliest upload", format_timestamp(min_uploaded_at(sessions))),
        ("Latest upload", format_timestamp(max_uploaded_at(sessions))),
    ]
    if country_code is not None:
        rows.insert(1, ("Collection country", country_code))
    return rows


def participant_mode_count_rows(sessions):
    participants = sorted({session.participant_id for session in sessions})
    modes = sorted({session.vehicle_type for session in sessions})
    counts = Counter((session.participant_id, session.vehicle_type) for session in sessions)
    rows = []
    for participant in participants:
        total = sum(counts[(participant, mode)] for mode in modes)
        rows.append(
            [participant]
            + [str(counts[(participant, mode)] or "") for mode in modes]
            + [str(total)]
        )
    if rows:
        rows.append(
            ["Total"]
            + [str(sum(counts[(participant, mode)] for participant in participants) or "") for mode in modes]
            + [str(len(sessions))]
        )
    return [["Participant"] + modes + ["Total"]] + rows


def participant_duration_rows(sessions):
    participants = sorted({session.participant_id for session in sessions})
    modes = sorted({session.vehicle_type for session in sessions})
    durations = defaultdict(float)
    for session in sessions:
        if session.duration_seconds is None:
            continue
        durations[(session.participant_id, session.vehicle_type)] += session.duration_seconds

    rows = []
    for participant in participants:
        total = sum(durations[(participant, mode)] for mode in modes)
        rows.append(
            [participant]
            + [
                format_duration(durations[(participant, mode)]) if durations[(participant, mode)] else ""
                for mode in modes
            ]
            + [format_duration(total)]
        )
    if rows:
        rows.append(
            ["Total"]
            + [
                format_duration(sum(durations[(participant, mode)] for participant in participants))
                for mode in modes
            ]
            + [format_duration(sum_duration(session.duration_seconds for session in sessions))]
        )
    return [["Participant"] + modes + ["Total"]] + rows


def participant_summary_rows(sessions):
    grouped = group_by(sessions, lambda session: session.participant_id)
    rows = []
    for participant in sorted(grouped):
        participant_sessions = grouped[participant]
        duration = sum_duration(session.duration_seconds for session in participant_sessions)
        rows.append(
            [
                participant,
                str(len(participant_sessions)),
                format_duration(duration),
                format_duration(duration / len(participant_sessions) if participant_sessions else 0),
                format_int(sum(session.sample_count for session in participant_sessions)),
                str(len({session.device_id for session in participant_sessions})),
                ", ".join(sorted({session.vehicle_type for session in participant_sessions})),
                format_timestamp(max_uploaded_at(participant_sessions)),
            ]
        )
    if rows:
        total_duration = sum_duration(session.duration_seconds for session in sessions)
        rows.append(
            [
                "Total",
                str(len(sessions)),
                format_duration(total_duration),
                format_duration(total_duration / len(sessions) if sessions else 0),
                format_int(sum(session.sample_count for session in sessions)),
                str(len({session.device_id for session in sessions})),
                ", ".join(sorted({session.vehicle_type for session in sessions})),
                format_timestamp(max_uploaded_at(sessions)),
            ]
        )
    return [
        [
            "Participant",
            "Sessions",
            "Duration",
            "Avg duration",
            "Samples",
            "Devices",
            "Modes",
            "Latest upload",
        ]
    ] + rows


def mode_summary_rows(sessions):
    grouped = group_by(sessions, lambda session: session.vehicle_type)
    rows = []
    for mode in sorted(grouped):
        mode_sessions = grouped[mode]
        rows.append(
            [
                mode,
                str(len(mode_sessions)),
                str(len({session.participant_id for session in mode_sessions})),
                format_duration(sum_duration(session.duration_seconds for session in mode_sessions)),
                format_int(
                    sum(session.sample_count for session in mode_sessions)
                ),
            ]
        )
    if rows:
        rows.append(
            [
                "Total",
                str(len(sessions)),
                str(len({session.participant_id for session in sessions})),
                format_duration(sum_duration(session.duration_seconds for session in sessions)),
                format_int(sum(session.sample_count for session in sessions)),
            ]
        )
    return [["Mode", "Sessions", "Participants", "Duration", "Samples"]] + rows


def mode_barometer_summary_rows(sessions):
    grouped = group_by(
        sessions,
        lambda session: (
            session.vehicle_type,
            format_availability(session.barometer_available),
        ),
    )
    rows = []
    for mode, availability in sorted(grouped):
        mode_sessions = grouped[(mode, availability)]
        rows.append(
            [
                mode,
                availability,
                str(len(mode_sessions)),
                str(len({session.participant_id for session in mode_sessions})),
                format_duration(
                    sum_duration(
                        session.duration_seconds for session in mode_sessions
                    )
                ),
                format_int(sum(session.sample_count for session in mode_sessions)),
            ]
        )
    if rows:
        rows.append(
            [
                "Total",
                "",
                str(len(sessions)),
                str(len({session.participant_id for session in sessions})),
                format_duration(
                    sum_duration(session.duration_seconds for session in sessions)
                ),
                format_int(sum(session.sample_count for session in sessions)),
            ]
        )
    return [
        [
            "Mode",
            "Barometer availability",
            "Sessions",
            "Participants",
            "Duration",
            "Samples",
        ]
    ] + rows


def phone_position_rows(sessions):
    grouped = group_by(sessions, lambda session: session.phone_position)
    rows = []
    for phone_position in sorted(grouped):
        position_sessions = grouped[phone_position]
        rows.append(
            [
                phone_position,
                str(len(position_sessions)),
                str(len({session.participant_id for session in position_sessions})),
                format_duration(sum_duration(session.duration_seconds for session in position_sessions)),
            ]
        )
    if rows:
        rows.append(
            [
                "Total",
                str(len(sessions)),
                str(len({session.participant_id for session in sessions})),
                format_duration(sum_duration(session.duration_seconds for session in sessions)),
            ]
        )
    return [["Phone position", "Sessions", "Participants", "Duration"]] + rows


def error_rows(errors):
    rows = [["Path", "Error"]]
    rows.extend([error["path"], error["error"]] for error in errors)
    return rows


def group_by(items, key_fn):
    grouped = defaultdict(list)
    for item in items:
        grouped[key_fn(item)].append(item)
    return grouped


def sum_duration(values):
    return sum(value for value in values if value is not None)


def min_uploaded_at(sessions):
    values = [session.uploaded_at_ms for session in sessions if session.uploaded_at_ms is not None]
    return min(values) if values else None


def max_uploaded_at(sessions):
    values = [session.uploaded_at_ms for session in sessions if session.uploaded_at_ms is not None]
    return max(values) if values else None


def render_report(report):
    sections = [
        ("Downloaded Session Summary", [["Metric", "Value"]] + report["summary_rows"]),
        ("Transport Mode Count vs Participants", report["mode_count_rows"]),
        ("Total Uploaded Session Duration vs Participants", report["duration_rows"]),
        ("Participant Summary", report["participant_rows"]),
        ("Transport Mode Summary", report["mode_rows"]),
        (
            "Transport Mode Summary by Barometer Availability",
            report["mode_barometer_rows"],
        ),
        ("Phone Position Summary", report["phone_position_rows"]),
    ]
    if report["errors"]:
        sections.append(("Read/Parse Errors", report["error_rows"]))

    rendered = []
    for title, rows in sections:
        rendered.append(title)
        rendered.append(render_table(rows))
    return "\n\n".join(rendered)


def render_table(rows):
    if not rows:
        return "(none)"
    string_rows = [[str(value) for value in row] for row in rows]
    widths = [max(len(row[index]) for row in string_rows) for index in range(len(string_rows[0]))]
    lines = []
    for row_index, row in enumerate(string_rows):
        if row_index > 1 and row[0] == "Total":
            lines.append("  ".join("-" * width for width in widths).rstrip())
        lines.append("  ".join(value.ljust(widths[index]) for index, value in enumerate(row)).rstrip())
        if row_index == 0:
            lines.append("  ".join("-" * width for width in widths).rstrip())
    return "\n".join(lines)


def format_duration(seconds):
    seconds = int(round(seconds or 0))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_availability(available):
    if available is None:
        return UNKNOWN
    return "available" if available else "unavailable"


def format_int(value):
    return f"{value:,}"


def format_bytes(value):
    units = ("B", "KB", "MB", "GB")
    size = float(value)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(size):,} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{value:,} B"


def format_timestamp(uploaded_at_ms):
    if uploaded_at_ms is None:
        return ""
    return datetime.fromtimestamp(uploaded_at_ms / 1000, tz=timezone.utc).isoformat()


if __name__ == "__main__":
    main()
