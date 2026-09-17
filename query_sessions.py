import argparse
import gzip
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import session_catalog
from session_config import DEFAULT_CONFIG_FILE, configured_table, read_config

try:
    from boto3.dynamodb.conditions import Key
except ModuleNotFoundError:
    Key = None

try:
    from botocore.exceptions import MissingDependencyException
except ModuleNotFoundError:
    class MissingDependencyException(Exception):
        pass


PARTICIPANT_ID_PATTERN = re.compile(r"^participant_\d{3}$")
SYNC_CHECKPOINT_FILTER = PARTICIPANT_ID_PATTERN.pattern
SYNC_INDEX_NAME = "received-sync-index"
SYNC_PARTITION = "received"
SYNC_CHECKPOINT_VERSION = 2


class _MissingAwsDependency(RuntimeError):
    pass


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Inspect or download received transport session records."
    )
    parser.add_argument(
        "config_file",
        nargs="?",
        type=Path,
        default=DEFAULT_CONFIG_FILE,
        help=f"Session config JSON file. Defaults to {DEFAULT_CONFIG_FILE.name}.",
    )
    parser.add_argument(
        "--download-s3-key",
        help="Load and print one gzipped JSON payload from S3.",
    )
    parser.add_argument(
        "--participant-stats",
        action="store_true",
        help="Print per-participant upload counts and latest upload details.",
    )
    parser.add_argument(
        "--list-sessions",
        action="store_true",
        help="Print received session metadata rows from DynamoDB.",
    )
    args = parser.parse_args(argv)

    config = read_config(args.config_file)
    bucket = config.get("bucket")

    if args.download_s3_key:
        require_bucket(bucket)
        result = load_session(bucket, args.download_s3_key)
    else:
        table = dynamodb_table(configured_table(config))
        if args.list_sessions:
            result = list_received_sessions(table)
        else:
            result = list_participant_upload_stats(table)

    print(json.dumps(result, indent=2, default=str))


def require_bucket(bucket):
    if not bucket:
        raise ValueError('Config value "bucket" is required for this operation')


def boto3_module():
    try:
        import boto3
    except ModuleNotFoundError as exc:
        raise _MissingAwsDependency(
            "Missing AWS dependency. Install with: python -m pip install boto3"
        ) from exc
    return boto3


def dynamodb_table(table_name):
    return boto3_module().resource("dynamodb").Table(table_name)


def s3_client():
    return boto3_module().client("s3")


def load_session(bucket, s3_key):
    if not is_allowed_sync_s3_key(s3_key):
        raise ValueError(f"S3 key is not for an allowed participant: {s3_key}")
    obj = s3_client().get_object(Bucket=bucket, Key=s3_key)
    raw = gzip.decompress(obj["Body"].read())
    return json.loads(raw)


def sync_new_sessions(
    bucket,
    table,
    output_dir,
    checkpoint_file,
    since_ms,
    decompress,
    overwrite,
    catalog_file=None,
    refresh_metadata=False,
):
    output_dir.mkdir(parents=True, exist_ok=True)
    catalog_file = Path(catalog_file or session_catalog.default_catalog_path(output_dir))
    catalog_was_present = catalog_file.exists()
    checkpoint = read_checkpoint(checkpoint_file)
    if not catalog_was_present:
        checkpoint = {}
    last_sync_key = checkpoint_sync_key(
        checkpoint,
        since_ms,
        source_table=table,
        source_bucket=bucket,
    )

    ddb_table = dynamodb_table(table)
    discovered_sessions = query_received_sessions(
        ddb_table,
        after_sync_key=last_sync_key,
    )
    new_sessions = allowed_sync_sessions(discovered_sessions)

    with session_catalog.connect(catalog_file) as catalog:
        session_catalog.upsert_sessions(catalog, new_sessions)
        refreshed_count = (
            refresh_existing_metadata(ddb_table, catalog, output_dir)
            if refresh_metadata else 0
        )
        pending_sessions = session_catalog.pending_download_items(catalog)

        if discovered_sessions:
            updated_sync_key = discovered_sessions[-1]["sync_key"]
            write_checkpoint(
                checkpoint_file,
                {
                    "version": SYNC_CHECKPOINT_VERSION,
                    "last_sync_key": updated_sync_key,
                    "source_table": table,
                    "source_bucket": bucket,
                    "participant_id_pattern": SYNC_CHECKPOINT_FILTER,
                    "source_index": SYNC_INDEX_NAME,
                },
            )

        s3 = s3_client()
        downloaded = []
        failures = []
        for item in pending_sessions:
            try:
                result = download_session(
                    s3=s3,
                    bucket=bucket,
                    item=item,
                    output_dir=output_dir,
                    decompress=decompress,
                    overwrite=overwrite,
                )
                session_catalog.record_download(
                    catalog, item["session_id"], result, output_dir
                )
                if result["downloaded"]:
                    downloaded.append(result)
            except Exception as exc:
                session_catalog.record_download_failure(
                    catalog, item["session_id"], exc
                )
                failures.append(
                    {
                        "session_id": item.get("session_id"),
                        "s3_key": item.get("s3_key"),
                        "error": str(exc),
                    }
                )

        total_catalog_session_count = session_catalog.count_sessions(catalog)

    return {
        "catalog_file": str(catalog_file),
        "total_catalog_session_count": total_catalog_session_count,
        "total_discovered_count": len(new_sessions),
        "total_downloaded_count": len(downloaded),
        "total_download_failure_count": len(failures),
        "total_refreshed_metadata_count": refreshed_count,
        "failed_downloads": failures,
    }


def refresh_existing_metadata(table, catalog, output_dir):
    """Refresh downloaded metadata without changing payloads or sync checkpoint."""
    refreshed = 0
    for old in session_catalog.session_items(catalog, downloaded_only=True):
        session_id = old["session_id"]
        item = table.get_item(
            Key={"session_id": session_id}, ConsistentRead=True
        ).get("Item")
        if (item is None or item.get("session_id") != session_id
                or item.get("participant_id") != old.get("participant_id")
                or item.get("s3_key") != old.get("s3_key")
                or item.get("status") != "received"):
            raise ValueError(f"Remote metadata mismatch for {session_id}")
        payload_path = output_dir / safe_s3_key_path(item["s3_key"])
        if not payload_path.is_file():
            raise ValueError(f"Downloaded payload is missing: {payload_path}")
        item = json.loads(json.dumps(item, default=str))
        metadata_path = payload_path.with_suffix(
            f"{payload_path.suffix}.metadata.json"
        )
        if item == old:
            continue
        temporary = metadata_path.with_name(f"{metadata_path.name}.tmp")
        try:
            temporary.write_text(
                json.dumps(item, indent=2, default=str), encoding="utf-8"
            )
            temporary.replace(metadata_path)
        finally:
            temporary.unlink(missing_ok=True)
        session_catalog.upsert_session(catalog, item)
        catalog.commit()
        refreshed += 1
    return refreshed


def count_received_sessions(table):
    return len(list_received_sessions(table))


def list_participant_upload_stats(table):
    return participant_upload_stats(list_received_sessions(table))


def participant_upload_stats(sessions):
    participants = {}

    for item in sessions:
        participant_id = item["participant_id"]
        uploaded_at_ms = int(item["uploaded_at_ms"])
        participant = participants.setdefault(
            participant_id,
            {
                "participant_id": participant_id,
                "total_upload_count": 0,
                "last_session_id": None,
                "last_s3_key": None,
                "last_uploaded_at_ms": None,
                "last_uploaded_at": None,
            },
        )

        participant["total_upload_count"] += 1
        if (
            participant["last_uploaded_at_ms"] is None
            or uploaded_at_ms > participant["last_uploaded_at_ms"]
        ):
            participant["last_session_id"] = item.get("session_id")
            participant["last_s3_key"] = item.get("s3_key")
            participant["last_uploaded_at_ms"] = uploaded_at_ms
            participant["last_uploaded_at"] = uploaded_at_iso(uploaded_at_ms)

    return {
        "total_participant_count": len(participants),
        "participants": [
            participants[participant_id]
            for participant_id in sorted(participants)
        ],
    }


def uploaded_at_iso(uploaded_at_ms):
    return datetime.fromtimestamp(uploaded_at_ms / 1000, tz=timezone.utc).isoformat()


def list_received_sessions(table, after_sync_key=None):
    return allowed_sync_sessions(
        query_received_sessions(table, after_sync_key=after_sync_key)
    )


def query_received_sessions(table, after_sync_key=None):
    items = []
    key_condition = key("sync_partition").eq(SYNC_PARTITION)
    if after_sync_key:
        key_condition = key_condition & key("sync_key").gt(after_sync_key)
    query_kwargs = {
        "IndexName": SYNC_INDEX_NAME,
        "KeyConditionExpression": key_condition,
    }
    while True:
        response = table.query(**query_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return items
        query_kwargs["ExclusiveStartKey"] = last_key


def key(name):
    if Key is None:
        return _NoopKey()
    return Key(name)


class _NoopKey:
    def eq(self, _value):
        return _NoopCondition()

    def gt(self, _value):
        return _NoopCondition()


class _NoopCondition:
    def __and__(self, _other):
        return self


def allowed_sync_sessions(items):
    return [item for item in items if is_allowed_sync_participant(item)]


def is_allowed_sync_participant(item):
    participant_id = item.get("participant_id")
    return (
        isinstance(participant_id, str)
        and bool(PARTICIPANT_ID_PATTERN.fullmatch(participant_id))
    )


def is_allowed_sync_s3_key(s3_key):
    parts = PurePosixPath(s3_key).parts
    if len(parts) < 2 or parts[0] != "raw":
        return False
    return is_allowed_sync_participant({"participant_id": parts[1]})


def download_session(s3, bucket, item, output_dir, decompress, overwrite):
    s3_key = item["s3_key"]
    payload_path = output_dir / safe_s3_key_path(s3_key)
    payload_path.parent.mkdir(parents=True, exist_ok=True)

    downloaded = False
    if overwrite or not payload_path.exists():
        tmp_path = payload_path.with_name(f"{payload_path.name}.tmp")
        try:
            s3.download_file(bucket, s3_key, str(tmp_path))
            tmp_path.replace(payload_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()
        downloaded = True

    metadata_path = payload_path.with_suffix(f"{payload_path.suffix}.metadata.json")
    metadata_path.write_text(json.dumps(item, indent=2, default=str), encoding="utf-8")

    json_path = None
    if decompress:
        json_path = payload_path.with_suffix("")
        if overwrite or not json_path.exists():
            with gzip.open(payload_path, "rb") as source:
                with json_path.open("wb") as target:
                    shutil.copyfileobj(source, target)

    return {
        "session_id": item.get("session_id"),
        "uploaded_at_ms": int(item["uploaded_at_ms"]),
        "s3_key": s3_key,
        "payload_path": str(payload_path),
        "metadata_path": str(metadata_path),
        "json_path": str(json_path) if json_path else None,
        "downloaded": downloaded,
    }


def safe_s3_key_path(s3_key):
    key_path = PurePosixPath(s3_key)
    if key_path.is_absolute():
        raise ValueError(f"Unsafe S3 key path: {s3_key}")
    parts = key_path.parts
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Unsafe S3 key path: {s3_key}")
    return Path(*parts)


def read_checkpoint(path):
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("version") == SYNC_CHECKPOINT_VERSION:
        value = data.get("last_sync_key", "")
        if not isinstance(value, str):
            raise ValueError(f"Invalid checkpoint value in {path}")
    return data


def write_checkpoint(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def checkpoint_sync_key(
    checkpoint,
    since_ms,
    source_table=None,
    source_bucket=None,
):
    if since_ms is not None:
        if since_ms < 0:
            raise ValueError("since-ms must not be negative")
        return f"{since_ms:013d}#"
    if checkpoint.get("version") != SYNC_CHECKPOINT_VERSION:
        return ""
    if checkpoint.get("participant_id_pattern") != SYNC_CHECKPOINT_FILTER:
        return ""
    if checkpoint.get("source_index") != SYNC_INDEX_NAME:
        return ""
    if source_table is not None and checkpoint.get("source_table") != source_table:
        return ""
    if source_bucket is not None and checkpoint.get("source_bucket") != source_bucket:
        return ""
    return checkpoint.get("last_sync_key", "")


def print_aws_dependency_error(exc):
    print("AWS credential setup needs an extra Python dependency.", file=sys.stderr)
    print("", file=sys.stderr)
    print(str(exc), file=sys.stderr)
    print("", file=sys.stderr)
    print(
        'Install it into this Python environment with: python -m pip install "botocore[crt]"',
        file=sys.stderr,
    )


if __name__ == "__main__":
    try:
        main()
    except (MissingDependencyException, _MissingAwsDependency) as exc:
        print_aws_dependency_error(exc)
        sys.exit(2)
