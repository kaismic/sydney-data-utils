import argparse
import json
import sys
from pathlib import Path

import query_sessions
from session_config import (
    DEFAULT_CONFIG_FILE,
    configured_catalog_file,
    configured_output_dir,
    configured_table,
    config_bool,
    config_int,
    config_value,
    read_config,
    required_config_value,
)

try:
    from botocore.exceptions import MissingDependencyException
except ModuleNotFoundError:
    class MissingDependencyException(Exception):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Download uploaded transport sessions using session-download.json."
    )
    parser.add_argument(
        "config_file",
        nargs="?",
        type=Path,
        default=DEFAULT_CONFIG_FILE,
        help=f"Download config JSON file. Defaults to {DEFAULT_CONFIG_FILE.name}.",
    )
    args = parser.parse_args(argv)

    config = read_config(args.config_file)
    result = run_from_config(config)
    print(json.dumps(result, indent=2, default=str))


def run_from_config(config):
    bucket = required_config_value(config, "bucket")
    download_s3_key = config_value(config, "download-s3-key")

    if download_s3_key:
        return query_sessions.load_session(bucket, download_s3_key)

    if not config_bool(config, "sync-new", default=False):
        raise ValueError(
            'Download config must set "sync-new": true or provide "download-s3-key".'
        )

    output_dir = configured_output_dir(config)
    checkpoint_file = config_value(config, "checkpoint-file")
    if checkpoint_file:
        checkpoint_file = Path(checkpoint_file)
    else:
        checkpoint_file = output_dir / ".download_checkpoint.json"

    return query_sessions.sync_new_sessions(
        bucket=bucket,
        table=configured_table(config),
        output_dir=output_dir,
        checkpoint_file=checkpoint_file,
        since_ms=config_int(config, "since-ms"),
        decompress=config_bool(config, "decompress", default=False),
        overwrite=config_bool(config, "overwrite", default=False),
        catalog_file=configured_catalog_file(config, output_dir),
        refresh_metadata=config_bool(config, "refresh-metadata", default=False),
    )


if __name__ == "__main__":
    try:
        main()
    except (MissingDependencyException, query_sessions._MissingAwsDependency) as exc:
        query_sessions.print_aws_dependency_error(exc)
        sys.exit(2)
