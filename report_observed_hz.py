"""Report observed sensor-rate ranges from the local session catalogue."""

import argparse
import json
import math
import sqlite3
import statistics
import sys
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from session_config import (
    DEFAULT_CONFIG_FILE,
    configured_catalog_file,
    configured_output_dir,
    read_config,
)


UNKNOWN_DEVICE = "unknown"
UNKNOWN_PARTICIPANT = "unknown"
DEFAULT_DECIMAL_PLACES = 4


@dataclass
class RateRange:
    minimum: float
    maximum: float

    def add(self, value):
        self.minimum = min(self.minimum, value)
        self.maximum = max(self.maximum, value)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Display sensor observed_hz ranges by participant and device, "
            "plus global per-sensor statistics from the local session catalogue."
        )
    )
    parser.add_argument(
        "catalog_file",
        nargs="?",
        type=Path,
        help=(
            "SQLite session catalogue. Defaults to catalog-file in the config, "
            "or .session_catalog.sqlite3 inside output-dir."
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_FILE,
        help=f"Session config JSON file. Defaults to {DEFAULT_CONFIG_FILE.name}.",
    )
    parser.add_argument(
        "--latex",
        action="store_true",
        help="Print the report as LaTeX table and tabular environments.",
    )
    parser.add_argument(
        "--decimal-places",
        type=non_negative_int,
        default=DEFAULT_DECIMAL_PLACES,
        metavar="N",
        help=(
            "Number of decimal places used for displayed rates. "
            f"Defaults to {DEFAULT_DECIMAL_PLACES}."
        ),
    )
    country_filter = parser.add_mutually_exclusive_group()
    country_filter.add_argument(
        "--country-code",
        type=country_code,
        metavar="CC",
        help=(
            "Include only sessions labelled with this two-letter collection "
            "country code (for example, KR or AU)."
        ),
    )
    country_filter.add_argument(
        "--unlabelled",
        action="store_true",
        help="Include only sessions without a collection country code.",
    )
    args = parser.parse_args(argv)

    try:
        catalog_file = args.catalog_file or catalog_file_from_config(args.config)
        report = build_report(
            catalog_file,
            country_code=args.country_code,
            unlabelled=args.unlabelled,
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    renderer = render_latex_report if args.latex else render_report
    print(renderer(report, decimal_places=args.decimal_places))
    return 0


def non_negative_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("must be a non-negative integer") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return number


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


def catalog_file_from_config(config_file):
    config = read_config(config_file)
    output_dir = configured_output_dir(config)
    return configured_catalog_file(config, output_dir)


def build_report(catalog_file, country_code=None, unlabelled=False):
    catalog_file = Path(catalog_file).expanduser().resolve()
    if not catalog_file.is_file():
        raise ValueError(f"Session catalogue not found: {catalog_file}")
    if country_code is not None and unlabelled:
        raise ValueError("country_code and unlabelled filters are mutually exclusive")
    if country_code is not None:
        country_code = normalized_country_code(country_code)

    per_participant_device_sensor = {}
    per_sensor = {}
    per_sensor_values = {}
    overall = None
    with closing(read_only_connection(catalog_file)) as catalog:
        query = "SELECT participant_id, device_uuid, metadata_json FROM sessions"
        parameters = ()
        if country_code is not None:
            query += " WHERE UPPER(TRIM(collection_country_code)) = ?"
            parameters = (country_code,)
        elif unlabelled:
            query += (
                " WHERE collection_country_code IS NULL"
                " OR TRIM(collection_country_code) = ''"
            )
        rows = catalog.execute(query, parameters)
        for row in rows:
            participant_id = normalized_participant_id(row["participant_id"])
            device_uuid = normalized_device_uuid(row["device_uuid"])
            for sensor, observed_hz in observed_rates(row["metadata_json"]):
                add_rate(
                    per_participant_device_sensor,
                    (participant_id, device_uuid, sensor),
                    observed_hz,
                )
                add_rate(per_sensor, sensor, observed_hz)
                per_sensor_values.setdefault(sensor, []).append(observed_hz)
                if overall is None:
                    overall = RateRange(observed_hz, observed_hz)
                else:
                    overall.add(observed_hz)

    return {
        "catalog_file": catalog_file,
        "per_participant_device_sensor": per_participant_device_sensor,
        "per_sensor": per_sensor,
        "per_sensor_values": per_sensor_values,
        "overall": overall,
    }


def read_only_connection(catalog_file):
    uri = catalog_file.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def observed_rates(metadata_json):
    try:
        metadata = json.loads(metadata_json)
    except (TypeError, ValueError):
        return
    if not isinstance(metadata, dict):
        return

    manifest = metadata.get("sensor_manifest")
    if isinstance(manifest, str):
        try:
            manifest = json.loads(manifest)
        except (TypeError, ValueError):
            return
    if not isinstance(manifest, dict):
        return

    for sensor, details in manifest.items():
        if not isinstance(details, dict):
            continue
        observed_hz = finite_number_or_none(details.get("observed_hz"))
        if observed_hz is not None:
            yield str(sensor), observed_hz


def finite_number_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def normalized_device_uuid(value):
    if value is None:
        return UNKNOWN_DEVICE
    normalized = str(value).strip()
    return normalized or UNKNOWN_DEVICE


def normalized_participant_id(value):
    if value is None:
        return UNKNOWN_PARTICIPANT
    normalized = str(value).strip()
    return normalized or UNKNOWN_PARTICIPANT


def add_rate(ranges, key, value):
    if key not in ranges:
        ranges[key] = RateRange(value, value)
    else:
        ranges[key].add(value)


def render_report(report, decimal_places=DEFAULT_DECIMAL_PLACES):
    device_rows, sensor_rows, overall_rows = report_rows(report, decimal_places)

    return "\n\n".join(
        (
            "Observed Hz by Participant, Device, and Sensor\n"
            + render_table(device_rows),
            "Global Observed Hz by Sensor (All Devices)\n"
            + render_table(sensor_rows),
            "Global Observed Hz (All Devices and Sensors)\n"
            + render_table(overall_rows),
        )
    )


def report_rows(report, decimal_places=DEFAULT_DECIMAL_PLACES):
    device_rows = [
        [
            "Participant ID",
            "Device UUID",
            "Sensor",
            "Minimum observed_hz",
            "Maximum observed_hz",
        ]
    ]
    for (participant_id, device_uuid, sensor), rate_range in sorted(
        report["per_participant_device_sensor"].items(),
        key=lambda item: tuple(value.casefold() for value in item[0]),
    ):
        device_rows.append(
            [
                participant_id,
                device_uuid,
                sensor,
                format_rate(rate_range.minimum, decimal_places),
                format_rate(rate_range.maximum, decimal_places),
            ]
        )

    sensor_rows = [
        [
            "Sensor",
            "Minimum observed_hz",
            "Maximum observed_hz",
            "Mean observed_hz",
            "Median observed_hz",
        ]
    ]
    for sensor, rate_range in sorted(
        report["per_sensor"].items(), key=lambda item: item[0].casefold()
    ):
        values = report["per_sensor_values"][sensor]
        sensor_rows.append(
            [
                sensor,
                format_rate(rate_range.minimum, decimal_places),
                format_rate(rate_range.maximum, decimal_places),
                format_rate(statistics.fmean(values), decimal_places),
                format_rate(statistics.median(values), decimal_places),
            ]
        )

    overall = report["overall"]
    overall_rows = [["Minimum observed_hz", "Maximum observed_hz"]]
    if overall is not None:
        overall_rows.append(
            [
                format_rate(overall.minimum, decimal_places),
                format_rate(overall.maximum, decimal_places),
            ]
        )

    return device_rows, sensor_rows, overall_rows


def render_latex_report(report, decimal_places=DEFAULT_DECIMAL_PLACES):
    device_rows, sensor_rows, overall_rows = report_rows(report, decimal_places)
    return "\n\n".join(
        (
            render_latex_table(
                device_rows,
                caption="Observed Hz by Participant, Device, and Sensor",
                label="tab:observed-hz-by-participant-device-sensor",
                alignment="lllrr",
            ),
            render_latex_table(
                sensor_rows,
                caption="Global Observed Hz by Sensor (All Devices)",
                label="tab:global-observed-hz-by-sensor",
                alignment="lrrrr",
            ),
            render_latex_table(
                overall_rows,
                caption="Global Observed Hz (All Devices and Sensors)",
                label="tab:global-observed-hz",
                alignment="rr",
            ),
        )
    )


def render_latex_table(rows, caption, label, alignment):
    lines = [
        r"\begin{table}[htbp]",
        r"  \centering",
        f"  \\caption{{{escape_latex(caption)}}}",
        f"  \\label{{{escape_latex(label)}}}",
        f"  \\begin{{tabular}}{{{alignment}}}",
        r"    \hline",
        "    "
        + " & ".join(f"\\textbf{{{escape_latex(value)}}}" for value in rows[0])
        + r" \\",
        r"    \hline",
    ]
    lines.extend(
        "    " + " & ".join(escape_latex(value) for value in row) + r" \\"
        for row in rows[1:]
    )
    lines.extend(
        [
            r"    \hline",
            r"  \end{tabular}",
            r"\end{table}",
        ]
    )
    return "\n".join(lines)


def escape_latex(value):
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
        "\n": r"\newline{}",
        "\r": "",
        "\t": " ",
    }
    return "".join(replacements.get(character, character) for character in str(value))


def render_table(rows):
    if len(rows) == 1:
        return "(no observed_hz values found)"
    widths = [
        max(len(row[index]) for row in rows) for index in range(len(rows[0]))
    ]
    lines = []
    for row_index, row in enumerate(rows):
        lines.append(
            "  ".join(
                value.ljust(widths[column]) for column, value in enumerate(row)
            ).rstrip()
        )
        if row_index == 0:
            lines.append("  ".join("-" * width for width in widths).rstrip())
    return "\n".join(lines)


def format_rate(value, decimal_places=DEFAULT_DECIMAL_PLACES):
    return f"{value:.{decimal_places}f}"


if __name__ == "__main__":
    raise SystemExit(main())
