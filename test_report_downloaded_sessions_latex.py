import sys
import unittest
from pathlib import Path
from unittest import mock


MODULE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE_DIR))

import report_downloaded_sessions_latex


class ReportDownloadedSessionsLatexTests(unittest.TestCase):
    def test_main_passes_normalized_country_code_to_shared_report(self):
        report = {"summary_rows": [], "errors": []}
        with (
            mock.patch.object(
                report_downloaded_sessions_latex,
                "read_config",
                return_value={},
            ),
            mock.patch.object(
                report_downloaded_sessions_latex,
                "configured_output_dir",
                return_value=Path("downloads"),
            ),
            mock.patch.object(
                report_downloaded_sessions_latex,
                "configured_catalog_file",
                return_value=Path("missing-catalog.sqlite3"),
            ),
            mock.patch.object(
                report_downloaded_sessions_latex.report_downloaded_sessions,
                "build_report",
                return_value=report,
            ) as build_report,
            mock.patch.object(
                report_downloaded_sessions_latex,
                "render_latex_report",
                return_value="latex",
            ),
            mock.patch("builtins.print"),
        ):
            report_downloaded_sessions_latex.main(["--country-code", "kr"])

        build_report.assert_called_once_with(
            Path("downloads"),
            scan_payloads=False,
            catalog_file=None,
            country_code="KR",
        )

    def test_escape_latex_escapes_reserved_characters(self):
        escaped = report_downloaded_sessions_latex.escape_latex(
            r"a_b & 5% $x# {y} ~^ C:\data"
        )

        self.assertEqual(
            escaped,
            r"a\_b \& 5\% \$x\# \{y\} \textasciitilde{}"
            r"\textasciicircum{} C:\textbackslash{}data",
        )

    def test_render_latex_table_formats_header_and_total_rule(self):
        rendered = report_downloaded_sessions_latex.render_latex_table(
            [
                ["Participant", "bus", "Total"],
                ["participant_001", "2", "2"],
                ["Total", "2", "2"],
            ],
            caption="Mode counts",
            label="tab:mode-counts",
        )

        self.assertIn(r"\begin{tabular}{lrr}", rendered)
        self.assertIn(
            r"\textbf{Participant} & \textbf{bus} & \textbf{Total} \\",
            rendered,
        )
        self.assertIn("    \\hline\n    Total & 2 & 2", rendered)
        self.assertIn(r"participant\_001 & 2 & 2", rendered)

    def test_render_latex_report_includes_all_tables_and_errors(self):
        report = {
            "summary_rows": [("Output directory", r"C:\data")],
            "mode_count_rows": [["Participant", "Total"]],
            "duration_rows": [["Participant", "Total"]],
            "participant_rows": [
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
            ],
            "mode_rows": [["Mode", "Sessions", "Participants", "Duration", "Samples"]],
            "mode_barometer_rows": [
                [
                    "Mode",
                    "Barometer availability",
                    "Sessions",
                    "Participants",
                    "Duration",
                    "Samples",
                ]
            ],
            "phone_position_rows": [
                ["Phone position", "Sessions", "Participants", "Duration"]
            ],
            "errors": [{"path": "bad_file", "error": "invalid"}],
            "error_rows": [["Path", "Error"], ["bad_file", "invalid"]],
        }

        rendered = report_downloaded_sessions_latex.render_latex_report(report)

        self.assertEqual(rendered.count(r"\begin{table}[htbp]"), 8)
        self.assertIn(r"\caption{Downloaded Session Summary}", rendered)
        self.assertIn(
            r"\caption{Transport Mode Summary by Barometer Availability}",
            rendered,
        )
        self.assertIn(r"\label{tab:downloaded-session-errors}", rendered)
        self.assertIn(r"C:\textbackslash{}data", rendered)


if __name__ == "__main__":
    unittest.main()
