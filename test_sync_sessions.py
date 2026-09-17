import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import query_sessions
import session_catalog


class FakeTable:
    def __init__(self, items):
        self.items = items

    def query(self, **_kwargs):
        return {"Items": self.items}

    def get_item(self, **kwargs):
        return {"Item": next((row for row in self.items
                              if row["session_id"] == kwargs["Key"]["session_id"]), None)}


class FakeS3:
    def __init__(self, fail=False):
        self.fail = fail

    def download_file(self, _bucket, _key, destination):
        if self.fail:
            raise RuntimeError("network unavailable")
        Path(destination).write_bytes(b"payload")


def item():
    return {
        "session_id": "session-1",
        "participant_id": "participant_001",
        "device_uuid": "device-a",
        "vehicle_type": "bus",
        "phone_position": "hand",
        "uploaded_at_ms": 1000,
        "confirmed_at_ms": 2000,
        "sync_key": "0000000002000#session-1",
        "s3_key": "raw/participant_001/device-a/session-1.json.gz",
        "status": "received",
        "sample_count": 2,
    }


class SyncSessionsTests(unittest.TestCase):
    def test_refresh_updates_sidecar_and_catalog_without_payload_or_checkpoint_change(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            old = item()
            payload = root.joinpath(*Path(old["s3_key"]).parts)
            payload.parent.mkdir(parents=True)
            payload.write_bytes(b"original payload")
            sidecar = payload.with_suffix(f"{payload.suffix}.metadata.json")
            sidecar.write_text(json.dumps(old), encoding="utf-8")
            checkpoint = root / ".download_checkpoint.json"
            checkpoint.write_text('{"last_sync_key":"old"}', encoding="utf-8")
            remote = {**old, "collection_country_code": "KR"}
            with session_catalog.connect(root / "catalog.sqlite3") as catalog:
                session_catalog.upsert_sessions(catalog, [old])
                session_catalog.record_download(catalog, old["session_id"], {
                    "payload_path": str(payload), "metadata_path": str(sidecar),
                    "json_path": None,
                }, root)
                self.assertEqual(query_sessions.refresh_existing_metadata(
                    FakeTable([remote]), catalog, root), 1)
                self.assertEqual(query_sessions.refresh_existing_metadata(
                    FakeTable([remote]), catalog, root), 0)
                self.assertEqual(session_catalog.session_items(catalog)[0][
                    "collection_country_code"], "KR")
                self.assertEqual(len(session_catalog.pending_download_items(catalog)), 0)
            self.assertEqual(json.loads(sidecar.read_text())["collection_country_code"], "KR")
            self.assertEqual(payload.read_bytes(), b"original payload")
            self.assertEqual(checkpoint.read_text(), '{"last_sync_key":"old"}')

    def test_sync_catalogues_metadata_and_records_download(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            catalog_file = root / "catalog.sqlite3"
            checkpoint_file = root / "checkpoint.json"
            with (
                mock.patch.object(
                    query_sessions, "dynamodb_table", return_value=FakeTable([item()])
                ),
                mock.patch.object(
                    query_sessions, "s3_client", return_value=FakeS3()
                ),
            ):
                result = query_sessions.sync_new_sessions(
                    bucket="bucket",
                    table="table",
                    output_dir=root,
                    checkpoint_file=checkpoint_file,
                    since_ms=None,
                    decompress=False,
                    overwrite=False,
                    catalog_file=catalog_file,
                )

            checkpoint = json.loads(checkpoint_file.read_text(encoding="utf-8"))
            with session_catalog.connect(catalog_file) as catalog:
                rows = session_catalog.downloaded_session_rows(catalog, root)

        self.assertEqual(result["total_downloaded_count"], 1)
        self.assertEqual(checkpoint["last_sync_key"], item()["sync_key"])
        self.assertEqual([row["session_id"] for row in rows], ["session-1"])

    def test_failed_payload_advances_remote_cursor_and_remains_retryable(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            catalog_file = root / "catalog.sqlite3"
            checkpoint_file = root / "checkpoint.json"
            with (
                mock.patch.object(
                    query_sessions, "dynamodb_table", return_value=FakeTable([item()])
                ),
                mock.patch.object(
                    query_sessions, "s3_client", return_value=FakeS3(fail=True)
                ),
            ):
                result = query_sessions.sync_new_sessions(
                    bucket="bucket",
                    table="table",
                    output_dir=root,
                    checkpoint_file=checkpoint_file,
                    since_ms=None,
                    decompress=False,
                    overwrite=False,
                    catalog_file=catalog_file,
                )

            with session_catalog.connect(catalog_file) as catalog:
                pending = session_catalog.pending_download_items(catalog)
            checkpoint_exists = checkpoint_file.exists()

        self.assertEqual(result["total_download_failure_count"], 1)
        self.assertTrue(checkpoint_exists)
        self.assertEqual([value["session_id"] for value in pending], ["session-1"])


if __name__ == "__main__":
    unittest.main()
