import sys
import unittest
from pathlib import Path


MODULE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE_DIR))

import report_downloaded_sessions_latex


class ReportDownloadedSessionsLatexTests(unittest.TestCase):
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
