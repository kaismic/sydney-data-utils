import argparse
import gzip
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from session_config import DEFAULT_CONFIG_FILE, configured_table, read_config

try:
    from boto3.dynamodb.conditions import Attr
except ModuleNotFoundError:
    Attr = None

try:
    from botocore.exceptions import MissingDependencyException
except ModuleNotFoundError:
    class MissingDependencyException(Exception):
        pass


PARTICIPANT_ID_PATTERN = re.compile(r"^participant_\d{3}$")
SYNC_CHECKPOINT_FILTER = PARTICIPANT_ID_PATTERN.pattern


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
):
    output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = read_checkpoint(checkpoint_file)
    last_uploaded_at_ms = checkpoint_uploaded_at_ms(checkpoint, since_ms)

    ddb_table = dynamodb_table(table)
    total_s3_session_count = count_received_sessions(ddb_table)
    new_sessions = list_received_sessions(
        ddb_table,
        uploaded_after_ms=last_uploaded_at_ms,
    )
    new_sessions.sort(key=lambda item: int(item["uploaded_at_ms"]))

    s3 = s3_client()
    downloaded = []
    failures = []
    for item in new_sessions:
        try:
            result = download_session(
                s3=s3,
                bucket=bucket,
                item=item,
                output_dir=output_dir,
                decompress=decompress,
                overwrite=overwrite,
            )
            if result["downloaded"]:
                downloaded.append(result)
        except Exception as exc:
            failures.append(
                {
                    "session_id": item.get("session_id"),
                    "s3_key": item.get("s3_key"),
                    "error": str(exc),
                }
            )

    if new_sessions and not failures:
        updated_checkpoint_ms = max(int(item["uploaded_at_ms"]) for item in new_sessions)
        write_checkpoint(
            checkpoint_file,
            {
                "last_uploaded_at_ms": updated_checkpoint_ms,
                "source_table": table,
                "source_bucket": bucket,
                "participant_id_pattern": SYNC_CHECKPOINT_FILTER,
            },
        )

    return {
        "total_s3_session_count": total_s3_session_count,
        "total_downloaded_count": len(downloaded),
        "total_download_failure_count": len(failures),
        "failed_downloads": failures,
    }


def count_received_sessions(table):
    total = 0
    scan_kwargs = {
        "FilterExpression": received_session_filter_expression(),
    }
    while True:
        response = table.scan(**scan_kwargs)
        total += len(allowed_sync_sessions(response.get("Items", [])))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return total
        scan_kwargs["ExclusiveStartKey"] = last_key


def list_participant_upload_stats(table):
    sessions = list_received_sessions(table)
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


def list_received_sessions(table, uploaded_after_ms=None):
    filter_expression = received_session_filter_expression()
    if uploaded_after_ms is not None:
        filter_expression = filter_expression & received_after_filter(
            uploaded_after_ms
        )

    items = []
    scan_kwargs = {"FilterExpression": filter_expression}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(allowed_sync_sessions(response.get("Items", [])))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return items
        scan_kwargs["ExclusiveStartKey"] = last_key


def received_session_filter_expression():
    return attr("status").eq("received")


def received_after_filter(uploaded_after_ms):
    return attr("uploaded_at_ms").gt(uploaded_after_ms)


def attr(name):
    if Attr is None:
        return _NoopAttr()
    return Attr(name)


class _NoopAttr:
    def eq(self, _value):
        return _NoopFilter()

    def gt(self, _value):
        return _NoopFilter()


class _NoopFilter:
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
    value = data.get("last_uploaded_at_ms", 0)
    if not isinstance(value, int) or value < 0:
        raise ValueError(f"Invalid checkpoint value in {path}")
    return data


def write_checkpoint(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def checkpoint_uploaded_at_ms(checkpoint, since_ms):
    if since_ms is not None:
        return since_ms
    if checkpoint.get("participant_id_pattern") != SYNC_CHECKPOINT_FILTER:
        return 0
    return checkpoint.get("last_uploaded_at_ms", 0)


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
