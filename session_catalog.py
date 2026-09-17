import json
import sqlite3
import time
from pathlib import Path


CATALOG_FILENAME = ".session_catalog.sqlite3"
SCHEMA_VERSION = 2


SESSION_COLUMNS = (
    "session_id",
    "participant_id",
    "collection_country_code",
    "device_uuid",
    "vehicle_type",
    "phone_position",
    "started_at_ms",
    "stopped_at_ms",
    "trimmed_start_ms",
    "trimmed_end_ms",
    "uploaded_at_ms",
    "confirmed_at_ms",
    "sync_key",
    "sample_count",
    "s3_key",
    "status",
)


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def default_catalog_path(output_dir):
    return Path(output_dir) / CATALOG_FILENAME


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, factory=ClosingConnection)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    initialize(connection)
    return connection


def initialize(connection):
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            participant_id TEXT NOT NULL,
            collection_country_code TEXT,
            device_uuid TEXT,
            vehicle_type TEXT,
            phone_position TEXT,
            started_at_ms INTEGER,
            stopped_at_ms INTEGER,
            trimmed_start_ms INTEGER,
            trimmed_end_ms INTEGER,
            uploaded_at_ms INTEGER,
            confirmed_at_ms INTEGER,
            sync_key TEXT,
            sample_count INTEGER,
            s3_key TEXT NOT NULL,
            status TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            catalogued_at_ms INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS sessions_participant_idx
            ON sessions(participant_id, uploaded_at_ms);
        CREATE INDEX IF NOT EXISTS sessions_vehicle_type_idx
            ON sessions(vehicle_type);
        CREATE INDEX IF NOT EXISTS sessions_phone_position_idx
            ON sessions(phone_position);
        CREATE INDEX IF NOT EXISTS sessions_sync_key_idx
            ON sessions(sync_key);

        CREATE TABLE IF NOT EXISTS downloads (
            session_id TEXT PRIMARY KEY REFERENCES sessions(session_id)
                ON DELETE CASCADE,
            payload_path TEXT,
            metadata_path TEXT,
            json_path TEXT,
            file_size_bytes INTEGER,
            download_status TEXT NOT NULL,
            downloaded_at_ms INTEGER,
            last_attempt_at_ms INTEGER NOT NULL,
            error TEXT
        );

        CREATE INDEX IF NOT EXISTS downloads_status_idx
            ON downloads(download_status);
        """
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(sessions)")}
    if "collection_country_code" not in columns:
        connection.execute("ALTER TABLE sessions ADD COLUMN collection_country_code TEXT")
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    connection.commit()


def upsert_sessions(connection, items):
    for item in items:
        upsert_session(connection, item)
    connection.commit()


def upsert_session(connection, item):
    session_id = required_text(item, "session_id")
    participant_id = required_text(item, "participant_id")
    s3_key = required_text(item, "s3_key")
    status = str(item.get("status") or "received")
    values = {
        key: integer_or_none(item.get(key)) if key.endswith("_ms") or key == "sample_count" else item.get(key)
        for key in SESSION_COLUMNS
    }
    values.update(
        {
            "session_id": session_id,
            "participant_id": participant_id,
            "s3_key": s3_key,
            "status": status,
            "metadata_json": json.dumps(item, default=str, separators=(",", ":")),
            "catalogued_at_ms": current_time_ms(),
        }
    )
    columns = SESSION_COLUMNS + ("metadata_json", "catalogued_at_ms")
    placeholders = ", ".join(f":{column}" for column in columns)
    updates = ", ".join(
        f"{column} = excluded.{column}"
        for column in columns
        if column != "session_id"
    )
    connection.execute(
        f"""
        INSERT INTO sessions ({', '.join(columns)})
        VALUES ({placeholders})
        ON CONFLICT(session_id) DO UPDATE SET {updates}
        """,
        values,
    )


def record_download(connection, session_id, result, output_dir):
    payload_path = Path(result["payload_path"])
    file_size = payload_path.stat().st_size
    now_ms = current_time_ms()
    connection.execute(
        """
        INSERT INTO downloads (
            session_id, payload_path, metadata_path, json_path,
            file_size_bytes, download_status, downloaded_at_ms,
            last_attempt_at_ms, error
        ) VALUES (?, ?, ?, ?, ?, 'downloaded', ?, ?, NULL)
        ON CONFLICT(session_id) DO UPDATE SET
            payload_path = excluded.payload_path,
            metadata_path = excluded.metadata_path,
            json_path = excluded.json_path,
            file_size_bytes = excluded.file_size_bytes,
            download_status = 'downloaded',
            downloaded_at_ms = excluded.downloaded_at_ms,
            last_attempt_at_ms = excluded.last_attempt_at_ms,
            error = NULL
        """,
        (
            session_id,
            stored_path(payload_path, output_dir),
            stored_path(result.get("metadata_path"), output_dir),
            stored_path(result.get("json_path"), output_dir),
            file_size,
            now_ms,
            now_ms,
        ),
    )
    connection.commit()


def record_download_failure(connection, session_id, error):
    now_ms = current_time_ms()
    connection.execute(
        """
        INSERT INTO downloads (
            session_id, download_status, last_attempt_at_ms, error
        ) VALUES (?, 'failed', ?, ?)
        ON CONFLICT(session_id) DO UPDATE SET
            download_status = 'failed',
            last_attempt_at_ms = excluded.last_attempt_at_ms,
            error = excluded.error
        """,
        (session_id, now_ms, str(error)),
    )
    connection.commit()


def pending_download_items(connection, output_dir=None):
    where_clause = (
        ""
        if output_dir is not None
        else "WHERE d.download_status IS NULL OR d.download_status = 'failed'"
    )
    rows = connection.execute(
        f"""
        SELECT s.metadata_json, d.download_status, d.payload_path
        FROM sessions AS s
        LEFT JOIN downloads AS d ON d.session_id = s.session_id
        {where_clause}
        ORDER BY s.sync_key, s.session_id
        """
    ).fetchall()
    pending = []
    for row in rows:
        is_pending = row["download_status"] in (None, "failed")
        if output_dir is not None and row["download_status"] == "downloaded":
            payload_path = row["payload_path"]
            is_pending = not payload_path or not resolved_path(
                payload_path, output_dir
            ).exists()
        if is_pending:
            pending.append(json.loads(row["metadata_json"]))
    return pending


def session_items(connection, downloaded_only=False):
    if downloaded_only:
        rows = connection.execute(
            """
            SELECT s.metadata_json
            FROM sessions AS s
            JOIN downloads AS d ON d.session_id = s.session_id
            WHERE d.download_status = 'downloaded'
            ORDER BY s.sync_key, s.session_id
            """
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT metadata_json FROM sessions ORDER BY sync_key, session_id"
        ).fetchall()
    return [json.loads(row["metadata_json"]) for row in rows]


def downloaded_session_rows(connection, output_dir):
    rows = connection.execute(
        """
        SELECT s.metadata_json, d.payload_path, d.file_size_bytes
        FROM sessions AS s
        JOIN downloads AS d ON d.session_id = s.session_id
        WHERE d.download_status = 'downloaded'
        ORDER BY d.payload_path, s.session_id
        """
    ).fetchall()
    result = []
    for row in rows:
        item = json.loads(row["metadata_json"])
        item["_payload_path"] = str(resolved_path(row["payload_path"], output_dir))
        item["_file_size_bytes"] = row["file_size_bytes"]
        result.append(item)
    return result


def count_sessions(connection):
    return connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]


def rebuild_from_sidecars(output_dir, catalog_path):
    output_dir = Path(output_dir).expanduser()
    imported = 0
    errors = []
    with connect(catalog_path) as connection:
        for payload_path in list_payload_files(output_dir):
            metadata_path = sidecar_path_for(payload_path)
            if metadata_path is None:
                continue
            try:
                item = json.loads(metadata_path.read_text(encoding="utf-8"))
                if not isinstance(item, dict):
                    raise ValueError("metadata JSON must be an object")
                upsert_session(connection, item)
                result = {
                    "payload_path": str(payload_path),
                    "metadata_path": str(metadata_path),
                    "json_path": None,
                }
                record_download(connection, item["session_id"], result, output_dir)
                imported += 1
            except Exception as exc:
                errors.append({"path": str(metadata_path), "error": str(exc)})
        connection.commit()
    return {"imported_count": imported, "error_count": len(errors), "errors": errors}


def list_payload_files(output_dir):
    files = []
    files.extend(path for path in output_dir.rglob("*.json.gz") if path.is_file())
    for path in output_dir.rglob("*.json"):
        if not path.is_file() or path.name.endswith(".metadata.json") or path.name.startswith("."):
            continue
        if Path(f"{path}.gz").exists():
            continue
        files.append(path)
    return sorted(files)


def sidecar_path_for(payload_path):
    candidates = (
        payload_path.with_suffix(f"{payload_path.suffix}.metadata.json"),
        payload_path.with_suffix(".metadata.json"),
    )
    return next((path for path in candidates if path.exists()), None)


def stored_path(path, output_dir):
    if not path:
        return None
    path = Path(path).resolve()
    root = Path(output_dir).resolve()
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def resolved_path(path, output_dir):
    path = Path(path)
    return path if path.is_absolute() else Path(output_dir) / Path(*path.parts)


def required_text(item, key):
    value = item.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Session metadata requires non-empty {key}")
    return value


def integer_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def current_time_ms():
    return time.time_ns() // 1_000_000
