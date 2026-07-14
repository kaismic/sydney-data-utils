import argparse
import json
import sys
from pathlib import Path

import query_sessions
from session_config import DEFAULT_CONFIG_FILE, configured_table, read_config

try:
    from botocore.exceptions import MissingDependencyException
except ModuleNotFoundError:
    class MissingDependencyException(Exception):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Inspect uploaded session stats from DynamoDB without downloading payloads."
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
    args = parser.parse_args(argv)

    config = read_config(args.config_file)
    table = query_sessions.dynamodb_table(configured_table(config))
    if args.list_sessions:
        result = query_sessions.list_received_sessions(table)
    else:
        result = query_sessions.list_participant_upload_stats(table)

    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    try:
        main()
    except (MissingDependencyException, query_sessions._MissingAwsDependency) as exc:
        query_sessions.print_aws_dependency_error(exc)
        sys.exit(2)
