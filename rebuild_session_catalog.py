import argparse
import json
from pathlib import Path

from session_catalog import rebuild_from_sidecars
from session_config import (
    DEFAULT_CONFIG_FILE,
    configured_catalog_file,
    configured_output_dir,
    read_config,
)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Rebuild the SQLite session catalogue from metadata sidecars."
    )
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_FILE)
    parser.add_argument("--catalog", type=Path)
    args = parser.parse_args(argv)

    config = read_config(args.config)
    output_dir = args.directory or configured_output_dir(config)
    catalog_path = args.catalog or configured_catalog_file(config, output_dir)
    result = rebuild_from_sidecars(output_dir, catalog_path)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
