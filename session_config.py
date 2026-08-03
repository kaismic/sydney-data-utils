import json
from pathlib import Path


DEFAULT_CONFIG_FILE = Path(__file__).with_name("session-download.json")
DEFAULT_TABLE = "TransportSessions"
DEFAULT_OUTPUT_DIR = "downloaded_sessions"


def read_config(path=DEFAULT_CONFIG_FILE):
    with Path(path).open("r", encoding="utf-8") as f:
        config = json.load(f)
    if not isinstance(config, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return config


def config_value(config, key, default=None):
    underscore_key = key.replace("-", "_")
    if key in config:
        return config[key]
    if underscore_key in config:
        return config[underscore_key]
    return default


def required_config_value(config, key):
    value = config_value(config, key)
    if value is None or value == "":
        raise ValueError(f'Missing required config value "{key}"')
    return value


def config_bool(config, key, default=False):
    value = config_value(config, key, default)
    if isinstance(value, bool):
        return value
    raise ValueError(f'Config value "{key}" must be true or false')


def config_int(config, key):
    value = config_value(config, key)
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise ValueError(f'Config value "{key}" must be an integer')


def configured_output_dir(config):
    return Path(config_value(config, "output-dir", DEFAULT_OUTPUT_DIR))


def configured_catalog_file(config, output_dir=None):
    output_dir = Path(output_dir or configured_output_dir(config))
    return Path(
        config_value(config, "catalog-file", output_dir / ".session_catalog.sqlite3")
    )


def configured_table(config):
    return config_value(config, "table", DEFAULT_TABLE)
