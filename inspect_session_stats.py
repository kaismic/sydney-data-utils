import argparse
import json
import sys
from pathlib import Path

import query_sessions
import session_catalog
from session_config import (
    DEFAULT_CONFIG_FILE,
    configured_catalog_file,
    configured_output_dir,
    configured_table,
    read_config,
)

try:
    from botocore.exceptions import MissingDependencyException
except ModuleNotFoundError:
    class MissingDependencyException(Exception):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Inspect uploaded session stats from the local session catalogue."
    )
    parser.add_argument(
        "config_file",
        nargs="?",
        type=Path,
        default=DEFAULT_CONFIG_FILE,
        help=f"Session config JSON file. Defaults to {DEFAULT_CONFIG_FILE.name}.",
    )
    parser.add_argument(
        "--list-sessions",
        action="store_true",
        help="Print all received session metadata rows instead of participant stats.",
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        help="Query DynamoDB instead of the local SQLite catalogue.",
    )
    parser.add_argument(
        "--country-code",
        help="Show only sessions labelled with this two-letter collection country code.",
    )
    args = parser.parse_args(argv)

    config = read_config(args.config_file)
    if args.remote:
        table = query_sessions.dynamodb_table(configured_table(config))
        sessions = query_sessions.list_received_sessions(table)
    else:
        output_dir = configured_output_dir(config)
        catalog_file = configured_catalog_file(config, output_dir)
        if not catalog_file.exists():
            raise SystemExit(
                f"Session catalogue not found: {catalog_file}. "
                "Run download_sessions.py or rebuild_session_catalog.py first."
            )
        with session_catalog.connect(catalog_file) as catalog:
            sessions = session_catalog.session_items(catalog)
    if args.country_code:
        country_code = args.country_code.strip().upper()
        if len(country_code) != 2 or not country_code.isalpha():
            raise ValueError("--country-code must be two letters")
        sessions = [item for item in sessions
                    if item.get("collection_country_code") == country_code]
    result = (
        sessions
        if args.list_sessions
        else query_sessions.participant_upload_stats(sessions)
    )

    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    try:
        main()
    except (MissingDependencyException, query_sessions._MissingAwsDependency) as exc:
        query_sessions.print_aws_dependency_error(exc)
        sys.exit(2)
