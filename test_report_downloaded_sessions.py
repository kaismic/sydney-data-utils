import argparse
import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


MODULE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE_DIR))

import report_downloaded_sessions
import session_catalog


class ReportDownloadedSessionsTests(unittest.TestCase):
    def test_format_duration_always_includes_hours_minutes_and_seconds(self):
        self.assertEqual(report_downloaded_sessions.format_duration(0), "00:00:00")
        self.assertEqual(report_downloaded_sessions.format_duration(3155), "00:52:35")
        self.assertEqual(
            report_downloaded_sessions.format_duration((52 * 60 + 35) * 60),
            "52:35:00",
        )

    def test_list_session_files_avoids_metadata_and_decompressed_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "raw" / "participant_001" / "device-a").mkdir(parents=True)
            gzip_path = root / "raw" / "participant_001" / "device-a" / "s1.json.gz"
            json_copy = root / "raw" / "participant_001" / "device-a" / "s1.json"
            metadata = root / "raw" / "participant_001" / "device-a" / "s1.json.gz.metadata.json"
            json_only = root / "raw" / "participant_001" / "device-a" / "s2.json"
            hidden = root / ".download_checkpoint.json"

            gzip_path.write_bytes(b"")
            json_copy.write_text("{}", encoding="utf-8")
            metadata.write_text("{}", encoding="utf-8")
            json_only.write_text("{}", encoding="utf-8")
            hidden.write_text("{}", encoding="utf-8")

            self.assertEqual(
                report_downloaded_sessions.list_session_files(root),
                [gzip_path, json_only],
            )

    def test_build_report_counts_modes_and_durations_by_participant(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            first = root / "raw" / "participant_001" / "device-a" / "s1.json.gz"
            second = root / "raw" / "participant_001" / "device-a" / "s2.json.gz"
            third = root / "raw" / "participant_002" / "device-b" / "s3.json.gz"
            write_gzip_json(
                first,
                {
                    "session_id": "s1",
                    "vehicle_type": "bus",
                    "phone_position": "hand",
                    "sensor_manifest": {"barometer": {"available": True}},
                    "trimmed_start_ms": 1000,
                    "trimmed_end_ms": 61000,
                    "uploaded_at_ms": 100000,
                    "samples": [{"ts": 1000}, {"ts": 61000}],
                },
            )
            write_gzip_json(
                second,
                {
                    "session_id": "s2",
                    "vehicle_type": "train",
                    "phone_position": "pocket",
                    "sensor_manifest": {"barometer": {"available": False}},
                    "trimmed_start_ms": 2000,
                    "trimmed_end_ms": 122000,
                    "uploaded_at_ms": 200000,
                    "samples": [{"ts": 2000}, {"ts": 122000}],
                },
            )
            write_gzip_json(
                third,
                {
                    "session_id": "s3",
                    "vehicle_type": "bus",
                    "phone_position": "bag",
                    "samples": [{"ts": 0}, {"ts": 30000}],
                },
            )
            (third.with_suffix(".gz.metadata.json")).write_text(
                json.dumps(
                    {
                        "participant_id": "participant_002",
                        "vehicle_type": "bus",
                        "phone_position": "bag",
                        "sensor_manifest": {"barometer": {"available": False}},
                        "trimmed_start_ms": 0,
                        "trimmed_end_ms": 30000,
                        "sample_count": 4,
                    }
                ),
                encoding="utf-8",
            )

            report = report_downloaded_sessions.build_report(root)

        self.assertEqual(len(report["sessions"]), 3)
        self.assertIn(["participant_001", "1", "1", "2"], report["mode_count_rows"])
        self.assertIn(["participant_002", "1", "", "1"], report["mode_count_rows"])
        self.assertIn(["Total", "2", "1", "3"], report["mode_count_rows"])
        self.assertIn(
            ["participant_001", "00:01:00", "00:02:00", "00:03:00"],
            report["duration_rows"],
        )
        self.assertIn(
            ["participant_002", "00:00:30", "", "00:00:30"],
            report["duration_rows"],
        )
        self.assertIn(
            ["Total", "00:01:30", "00:02:00", "00:03:30"],
            report["duration_rows"],
        )
        self.assertIn(["bus", "2", "2", "00:01:30", "6"], report["mode_rows"])
        self.assertIn(["Total", "3", "2", "00:03:30", "8"], report["mode_rows"])
        self.assertIn(
            ["bus", "available", "1", "1", "00:01:00", "2"],
            report["mode_barometer_rows"],
        )
        self.assertIn(
            ["bus", "unavailable", "1", "1", "00:00:30", "4"],
            report["mode_barometer_rows"],
        )
        self.assertIn(
            ["train", "unavailable", "1", "1", "00:02:00", "2"],
            report["mode_barometer_rows"],
        )
        self.assertIn(
            ["Total", "", "3", "2", "00:03:30", "8"],
            report["mode_barometer_rows"],
        )

    def test_load_session_info_uses_sidecar_without_decoding_payload(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "raw" / "participant_001" / "device-a" / "s1.json.gz"
            write_gzip_json(path, {"samples": [{"ts": 1}]})
            path.with_suffix(".gz.metadata.json").write_text(
                json.dumps(
                    {
                        "session_id": "s1",
                        "participant_id": "participant_001",
                        "device_uuid": "device-a",
                        "vehicle_type": "bus",
                        "sensor_manifest": json.dumps(
                            {"barometer": {"available": True}}
                        ),
                        "trimmed_start_ms": 1000,
                        "trimmed_end_ms": 31000,
                        "sample_count": 1234,
                        "uploaded_at_ms": 40000,
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch.object(
                report_downloaded_sessions,
                "load_json",
                side_effect=AssertionError("payload should not be decoded"),
            ):
                session = report_downloaded_sessions.load_session_info(path)

        self.assertFalse(session.payload_decoded)
        self.assertEqual(session.duration_seconds, 30)
        self.assertEqual(session.sample_count, 1234)
        self.assertTrue(session.barometer_available)

    def test_scan_payloads_can_fill_fields_missing_from_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "raw" / "participant_001" / "device-a" / "s1.json.gz"
            write_gzip_json(
                path,
                {
                    "phone_position": "hand",
                    "samples": [{"ts": 1000}, {"ts": 2000}],
                },
            )
            path.with_suffix(".gz.metadata.json").write_text(
                json.dumps({"session_id": "s1"}),
                encoding="utf-8",
            )

            session = report_downloaded_sessions.load_session_info(
                path,
                scan_payload=True,
            )

        self.assertTrue(session.payload_decoded)
        self.assertEqual(session.phone_position, "hand")

    def test_catalog_report_does_not_read_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            path = root / "raw" / "participant_001" / "device-a" / "s1.json.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"payload")
            catalog_file = root / "catalog.sqlite3"
            item = {
                "session_id": "s1",
                "participant_id": "participant_001",
                "collection_country_code": "KR",
                "device_uuid": "device-a",
                "vehicle_type": "bus",
                "phone_position": "hand",
                "sensor_manifest": {"barometer": {"available": False}},
                "trimmed_start_ms": 1000,
                "trimmed_end_ms": 31000,
                "sample_count": 10,
                "uploaded_at_ms": 40000,
                "s3_key": "raw/participant_001/device-a/s1.json.gz",
                "status": "received",
            }
            with session_catalog.connect(catalog_file) as catalog:
                session_catalog.upsert_sessions(catalog, [item])
                session_catalog.record_download(
                    catalog,
                    "s1",
                    {
                        "payload_path": str(path),
                        "metadata_path": None,
                        "json_path": None,
                    },
                    root,
                )

            with mock.patch.object(
                report_downloaded_sessions,
                "load_sidecar_metadata",
                side_effect=AssertionError("sidecar should not be read"),
            ):
                report = report_downloaded_sessions.build_report(
                    root, catalog_file=catalog_file
                )

        self.assertEqual(len(report["sessions"]), 1)
        self.assertEqual(report["sessions"][0].collection_country_code, "KR")
        self.assertEqual(report["sessions"][0].sample_count, 10)
        self.assertFalse(report["sessions"][0].barometer_available)
        self.assertIn(
            ["bus", "unavailable", "1", "1", "00:00:30", "10"],
            report["mode_barometer_rows"],
        )

    def test_report_filters_sessions_by_collection_country_code(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            for session_id, participant_id, country in (
                ("s1", "participant_001", "KR"),
                ("s2", "participant_002", "AU"),
            ):
                path = (
                    root
                    / "raw"
                    / participant_id
                    / "device-a"
                    / f"{session_id}.json.gz"
                )
                write_gzip_json(path, {"samples": []})
                path.with_suffix(".gz.metadata.json").write_text(
                    json.dumps(
                        {
                            "session_id": session_id,
                            "participant_id": participant_id,
                            "collection_country_code": country,
                            "vehicle_type": "bus",
                            "sample_count": 1,
                        }
                    ),
                    encoding="utf-8",
                )

            report = report_downloaded_sessions.build_report(
                root, country_code=" kr "
            )

        self.assertEqual(report["country_code"], "KR")
        self.assertEqual(
            [session.session_id for session in report["sessions"]], ["s1"]
        )
        self.assertIn(("Collection country", "KR"), report["summary_rows"])
        self.assertIn(["Total", "1", "1"], report["mode_count_rows"])

    def test_rejects_invalid_country_code(self):
        with self.assertRaisesRegex(ValueError, "two-letter country code"):
            report_downloaded_sessions.build_report("downloads", country_code="KOR")

        with self.assertRaises(argparse.ArgumentTypeError):
            report_downloaded_sessions.country_code("KOR")

    def test_render_report_includes_requested_section_titles(self):
        report = {
            "summary_rows": [("Payload files read", "0")],
            "mode_count_rows": [["Participant", "Total"]],
            "duration_rows": [["Participant", "Total"]],
            "participant_rows": [["Participant", "Sessions"]],
            "mode_rows": [["Mode", "Sessions"]],
            "mode_barometer_rows": [["Mode", "Barometer availability"]],
            "phone_position_rows": [["Phone position", "Sessions"]],
            "errors": [],
        }

        rendered = report_downloaded_sessions.render_report(report)

        self.assertIn("Transport Mode Count vs Participants", rendered)
        self.assertIn("Total Uploaded Session Duration vs Participants", rendered)
        self.assertIn(
            "Transport Mode Summary by Barometer Availability", rendered
        )

    def test_render_table_adds_separator_before_total_row(self):
        rendered = report_downloaded_sessions.render_table(
            [
                ["Participant", "bus", "Total"],
                ["participant_001", "2", "2"],
                ["Total", "2", "2"],
            ]
        )

        self.assertEqual(
            rendered,
            "\n".join(
                [
                    "Participant      bus  Total",
                    "---------------  ---  -----",
                    "participant_001  2    2",
                    "---------------  ---  -----",
                    "Total            2    2",
                ]
            ),
        )


def write_gzip_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(payload, stream)


if __name__ == "__main__":
    unittest.main()
