import argparse
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path

import report_observed_hz


def write_catalog(path, sessions):
    with closing(sqlite3.connect(path)) as catalog:
        catalog.execute(
            """
            CREATE TABLE sessions (
                participant_id TEXT,
                collection_country_code TEXT,
                device_uuid TEXT,
                metadata_json TEXT NOT NULL
            )
            """
        )
        catalog.executemany(
            """
            INSERT INTO sessions (
                participant_id,
                collection_country_code,
                device_uuid,
                metadata_json
            )
            VALUES (?, ?, ?, ?)
            """,
            [
                (
                    session["participant_id"],
                    session.get("collection_country_code"),
                    session["device_uuid"],
                    json.dumps(session["metadata"]),
                )
                for session in sessions
            ],
        )
        catalog.commit()


class ReportObservedHzTests(unittest.TestCase):
    def test_finds_device_sensor_and_global_ranges(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_file = Path(tmp_dir) / ".session_catalog.sqlite3"
            write_catalog(
                catalog_file,
                [
                    {
                        "participant_id": "participant_001",
                        "device_uuid": "device-a",
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": 49.75},
                                "gyroscope": {"observed_hz": "100"},
                            }
                        },
                    },
                    {
                        "participant_id": "participant_001",
                        "device_uuid": "device-a",
                        "metadata": {
                            "sensor_manifest": json.dumps(
                                {
                                    "accelerometer": {"observed_hz": "45.5"},
                                    "gyroscope": {"observed_hz": 98.25},
                                }
                            )
                        },
                    },
                    {
                        "participant_id": "participant_002",
                        "device_uuid": "device-b",
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": 52},
                                "barometer": {"observed_hz": 5},
                            }
                        },
                    },
                ],
            )

            report = report_observed_hz.build_report(catalog_file)

        self.assertEqual(
            report["per_participant_device_sensor"][
                ("participant_001", "device-a", "accelerometer")
            ],
            report_observed_hz.RateRange(45.5, 49.75),
        )
        self.assertEqual(
            report["per_participant_device_sensor"][
                ("participant_001", "device-a", "gyroscope")
            ],
            report_observed_hz.RateRange(98.25, 100),
        )
        self.assertEqual(
            report["per_sensor"]["accelerometer"],
            report_observed_hz.RateRange(45.5, 52),
        )
        self.assertEqual(
            report["overall"], report_observed_hz.RateRange(5, 100)
        )
        self.assertCountEqual(
            report["per_sensor_values"]["accelerometer"],
            [49.75, 45.5, 52.0],
        )
        _, sensor_rows, _ = report_observed_hz.report_rows(report)
        self.assertIn(
            [
                "accelerometer",
                "45.5000",
                "52.0000",
                "49.0833",
                "49.7500",
            ],
            sensor_rows,
        )

    def test_ignores_missing_and_invalid_observed_rates(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_file = Path(tmp_dir) / ".session_catalog.sqlite3"
            write_catalog(
                catalog_file,
                [
                    {
                        "participant_id": None,
                        "device_uuid": None,
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": True},
                                "gyroscope": {"observed_hz": "not-a-number"},
                                "magnetometer": {"available": True},
                                "barometer": {"observed_hz": 4.5},
                            }
                        },
                    },
                    {
                        "participant_id": "participant_001",
                        "device_uuid": "device-a",
                        "metadata": {"sensor_manifest": "invalid JSON"},
                    },
                ],
            )

            report = report_observed_hz.build_report(catalog_file)

        self.assertEqual(
            report["per_participant_device_sensor"],
            {
                ("unknown", "unknown", "barometer"):
                    report_observed_hz.RateRange(4.5, 4.5)
            },
        )
        self.assertEqual(
            report["per_sensor"],
            {"barometer": report_observed_hz.RateRange(4.5, 4.5)},
        )
        self.assertEqual(report["per_sensor_values"], {"barometer": [4.5]})

    def test_filters_sessions_by_collection_country_code(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_file = Path(tmp_dir) / ".session_catalog.sqlite3"
            write_catalog(
                catalog_file,
                [
                    {
                        "participant_id": "participant_kr",
                        "collection_country_code": "KR",
                        "device_uuid": "device-kr",
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": 50}
                            }
                        },
                    },
                    {
                        "participant_id": "participant_au",
                        "collection_country_code": "AU",
                        "device_uuid": "device-au",
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": 100}
                            }
                        },
                    },
                    {
                        "participant_id": "participant_unknown",
                        "collection_country_code": None,
                        "device_uuid": "device-unknown",
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": 200}
                            }
                        },
                    },
                    {
                        "participant_id": "participant_blank",
                        "collection_country_code": "  ",
                        "device_uuid": "device-blank",
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": 25}
                            }
                        },
                    },
                ],
            )

            report = report_observed_hz.build_report(
                catalog_file, country_code="kr"
            )
            unlabelled_report = report_observed_hz.build_report(
                catalog_file, unlabelled=True
            )

        self.assertEqual(
            report["per_participant_device_sensor"],
            {
                ("participant_kr", "device-kr", "accelerometer"):
                    report_observed_hz.RateRange(50, 50)
            },
        )
        self.assertEqual(
            report["per_sensor_values"], {"accelerometer": [50.0]}
        )
        self.assertEqual(report["overall"], report_observed_hz.RateRange(50, 50))
        self.assertEqual(
            unlabelled_report["per_sensor_values"],
            {"accelerometer": [200.0, 25.0]},
        )
        self.assertCountEqual(
            (
                participant_id
                for participant_id, _, _ in
                unlabelled_report["per_participant_device_sensor"]
            ),
            ["participant_unknown", "participant_blank"],
        )

    def test_rejects_combined_country_filters(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_file = Path(tmp_dir) / ".session_catalog.sqlite3"
            write_catalog(catalog_file, [])

            with self.assertRaisesRegex(ValueError, "mutually exclusive"):
                report_observed_hz.build_report(
                    catalog_file, country_code="KR", unlabelled=True
                )

    def test_main_prints_all_report_sections(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_file = Path(tmp_dir) / ".session_catalog.sqlite3"
            write_catalog(
                catalog_file,
                [
                    {
                        "participant_id": "participant_001",
                        "device_uuid": "device-a",
                        "metadata": {
                            "sensor_manifest": {
                                "accelerometer": {"observed_hz": 49.75}
                            }
                        },
                    }
                ],
            )
            output = io.StringIO()
            with redirect_stdout(output):
                result = report_observed_hz.main([str(catalog_file)])

        rendered = output.getvalue()
        self.assertEqual(result, 0)
        self.assertIn("Observed Hz by Participant, Device, and Sensor", rendered)
        self.assertIn("Global Observed Hz by Sensor (All Devices)", rendered)
        self.assertIn("Global Observed Hz (All Devices and Sensors)", rendered)
        self.assertIn("Mean observed_hz", rendered)
        self.assertIn("Median observed_hz", rendered)
        self.assertIn("participant_001", rendered)
        self.assertIn("device-a", rendered)
        self.assertIn("accelerometer", rendered)
        self.assertIn("49.75", rendered)

    def test_main_prints_latex_tables(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_file = Path(tmp_dir) / ".session_catalog.sqlite3"
            write_catalog(
                catalog_file,
                [
                    {
                        "participant_id": "participant_001",
                        "device_uuid": "device&a",
                        "metadata": {
                            "sensor_manifest": {
                                "linear_acceleration": {"observed_hz": 49.756}
                            }
                        },
                    }
                ],
            )
            output = io.StringIO()
            with redirect_stdout(output):
                result = report_observed_hz.main(
                    [
                        str(catalog_file),
                        "--latex",
                        "--decimal-places",
                        "2",
                    ]
                )

        rendered = output.getvalue()
        self.assertEqual(result, 0)
        self.assertEqual(rendered.count(r"\begin{table}[htbp]"), 3)
        self.assertIn(r"\begin{tabular}{lllrr}", rendered)
        self.assertIn(r"\begin{tabular}{lrrrr}", rendered)
        self.assertIn(r"participant\_001", rendered)
        self.assertIn(r"device\&a", rendered)
        self.assertIn(r"linear\_acceleration", rendered)
        self.assertIn("49.76", rendered)
        self.assertIn(r"\caption{Global Observed Hz by Sensor (All Devices)}", rendered)

    def test_latex_report_renders_empty_tables(self):
        rendered = report_observed_hz.render_latex_report(
            {
                "per_participant_device_sensor": {},
                "per_sensor": {},
                "per_sensor_values": {},
                "overall": None,
            }
        )

        self.assertEqual(rendered.count(r"\begin{table}[htbp]"), 3)
        self.assertNotIn("(no observed_hz values found)", rendered)

    def test_formats_rates_to_four_decimal_places(self):
        self.assertEqual(report_observed_hz.format_rate(49.123456), "49.1235")
        self.assertEqual(report_observed_hz.format_rate(49.75), "49.7500")

    def test_formats_rates_to_requested_decimal_places(self):
        self.assertEqual(report_observed_hz.format_rate(49.756, 2), "49.76")
        self.assertEqual(report_observed_hz.format_rate(49.756, 0), "50")

    def test_rejects_negative_decimal_places(self):
        with self.assertRaisesRegex(
            argparse.ArgumentTypeError, "non-negative integer"
        ):
            report_observed_hz.non_negative_int("-1")

    def test_normalizes_country_code(self):
        self.assertEqual(report_observed_hz.country_code(" kr "), "KR")

    def test_rejects_invalid_country_code(self):
        with self.assertRaisesRegex(
            argparse.ArgumentTypeError, "two-letter country code"
        ):
            report_observed_hz.country_code("KOR")


if __name__ == "__main__":
    unittest.main()
