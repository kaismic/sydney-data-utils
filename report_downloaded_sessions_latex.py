import argparse
from pathlib import Path

import report_downloaded_sessions
from session_config import (
    DEFAULT_CONFIG_FILE,
    configured_catalog_file,
    configured_output_dir,
    read_config,
)


SECTIONS = (
    (
        "Downloaded Session Summary",
        "tab:downloaded-session-summary",
        "summary_rows",
        "ll",
    ),
    (
        "Transport Mode Count vs Participants",
        "tab:transport-mode-count-by-participant",
        "mode_count_rows",
        None,
    ),
    (
        "Total Uploaded Session Duration vs Participants",
        "tab:session-duration-by-participant",
        "duration_rows",
        None,
    ),
    (
        "Participant Summary",
        "tab:participant-summary",
        "participant_rows",
        "lrrrrrll",
    ),
    (
        "Transport Mode Summary",
        "tab:transport-mode-summary",
        "mode_rows",
        "lrrrr",
    ),
    (
        "Transport Mode Summary by Barometer Availability",
        "tab:transport-mode-summary-by-barometer",
        "mode_barometer_rows",
        "llrrrr",
    ),
    (
        "Phone Position Summary",
        "tab:phone-position-summary",
        "phone_position_rows",
        "lrrr",
    ),
)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Print LaTeX summary tables for downloaded sessions under output-dir "
            "in session-download.json."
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
        type=report_downloaded_sessions.country_code,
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
    report = report_downloaded_sessions.build_report(
        directory,
        scan_payloads=args.scan_payloads,
        catalog_file=catalog_file if catalog_file.exists() else None,
        country_code=args.country_code,
    )
    print(render_latex_report(report))


def render_latex_report(report):
    rendered = []
    for caption, label, row_key, alignment in SECTIONS:
        rows = report[row_key]
        if row_key == "summary_rows":
            rows = [["Metric", "Value"], *rows]
        rendered.append(
            render_latex_table(
                rows,
                caption=caption,
                label=label,
                alignment=alignment,
            )
        )

    if report["errors"]:
        rendered.append(
            render_latex_table(
                report["error_rows"],
                caption="Read/Parse Errors",
                label="tab:downloaded-session-errors",
                alignment="ll",
            )
        )
    return "\n\n".join(rendered)


def render_latex_table(rows, caption, label, alignment=None):
    if not rows:
        raise ValueError("a LaTeX table requires at least one row")

    column_count = len(rows[0])
    if not column_count or any(len(row) != column_count for row in rows):
        raise ValueError("LaTeX table rows must have a consistent column count")

    alignment = alignment or ("l" + "r" * (column_count - 1))
    if len(alignment) != column_count:
        raise ValueError("LaTeX table alignment must match the column count")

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
    for row_index, row in enumerate(rows[1:], start=1):
        if row_index > 1 and str(row[0]) == "Total":
            lines.append(r"    \hline")
        lines.append(
            "    " + " & ".join(escape_latex(value) for value in row) + r" \\"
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


if __name__ == "__main__":
    main()
