import json
import tempfile
import unittest
from pathlib import Path

import session_catalog


def session_item(session_id="session-1"):
    return {
        "session_id": session_id,
        "participant_id": "participant_001",
        "device_uuid": "device-a",
        "vehicle_type": "bus",
        "phone_position": "pocket",
        "uploaded_at_ms": 1000,
        "confirmed_at_ms": 2000,
        "sync_key": f"0000000002000#{session_id}",
        "sample_count": 42,
        "s3_key": f"raw/participant_001/device-a/{session_id}.json.gz",
        "status": "received",
    }


class SessionCatalogTests(unittest.TestCase):
    def test_existing_catalog_gains_country_column_without_losing_sessions(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "catalog.sqlite3"
            with session_catalog.connect(path) as catalog:
                session_catalog.upsert_sessions(catalog, [session_item()])
                catalog.execute("ALTER TABLE sessions DROP COLUMN collection_country_code")
                catalog.execute("PRAGMA user_version = 1")
                catalog.commit()
            with session_catalog.connect(path) as catalog:
                columns = {row[1] for row in catalog.execute("PRAGMA table_info(sessions)")}
                self.assertIn("collection_country_code", columns)
                self.assertEqual(session_catalog.count_sessions(catalog), 1)
                self.assertEqual(catalog.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_tracks_metadata_and_download_state_separately(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            catalog_path = root / ".session_catalog.sqlite3"
            payload_path = root / "raw" / "participant_001" / "device-a" / "session-1.json.gz"
            payload_path.parent.mkdir(parents=True)
            payload_path.write_bytes(b"payload")
            metadata_path = Path(f"{payload_path}.metadata.json")
            metadata_path.write_text("{}", encoding="utf-8")

            with session_catalog.connect(catalog_path) as catalog:
                session_catalog.upsert_sessions(catalog, [session_item()])
                self.assertEqual(len(session_catalog.pending_download_items(catalog)), 1)
                session_catalog.record_download(
                    catalog,
                    "session-1",
                    {
                        "payload_path": str(payload_path),
                        "metadata_path": str(metadata_path),
                        "json_path": None,
                    },
                    root,
                )
                rows = session_catalog.downloaded_session_rows(catalog, root)

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["session_id"], "session-1")
            self.assertEqual(Path(rows[0]["_payload_path"]), payload_path)
            self.assertEqual(rows[0]["_file_size_bytes"], 7)

    def test_failed_download_remains_pending(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_path = Path(tmp_dir) / "catalog.sqlite3"
            with session_catalog.connect(catalog_path) as catalog:
                session_catalog.upsert_sessions(catalog, [session_item()])
                session_catalog.record_download_failure(catalog, "session-1", "network")

                pending = session_catalog.pending_download_items(catalog)

            self.assertEqual([item["session_id"] for item in pending], ["session-1"])

    def test_missing_downloaded_file_becomes_pending(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            payload_path = root / "session-1.json.gz"
            payload_path.write_bytes(b"payload")
            catalog_path = root / "catalog.sqlite3"
            with session_catalog.connect(catalog_path) as catalog:
                session_catalog.upsert_sessions(catalog, [session_item()])
                session_catalog.record_download(
                    catalog,
                    "session-1",
                    {
                        "payload_path": str(payload_path),
                        "metadata_path": None,
                        "json_path": None,
                    },
                    root,
                )
                payload_path.unlink()

                pending = session_catalog.pending_download_items(catalog, root)

            self.assertEqual(
                [item["session_id"] for item in pending], ["session-1"]
            )

    def test_rebuild_imports_existing_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            payload_path = root / "raw" / "participant_001" / "device-a" / "session-1.json.gz"
            payload_path.parent.mkdir(parents=True)
            payload_path.write_bytes(b"payload")
            Path(f"{payload_path}.metadata.json").write_text(
                json.dumps(session_item()), encoding="utf-8"
            )
            catalog_path = root / "catalog.sqlite3"

            result = session_catalog.rebuild_from_sidecars(root, catalog_path)
            with session_catalog.connect(catalog_path) as catalog:
                rows = session_catalog.downloaded_session_rows(catalog, root)

            self.assertEqual(result["imported_count"], 1)
            self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
