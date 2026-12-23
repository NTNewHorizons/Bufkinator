"""Settings kept between runs: the modpack folder and automatic updates."""
import json
import os
from pathlib import Path


def config_file():
    base = os.environ.get("APPDATA") if os.name == "nt" else os.environ.get("XDG_CONFIG_HOME")
    return Path(base or Path.home() / ".config") / "bufkinator" / "config.json"


def load():
    try:
        settings = json.loads(config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def save(**changes):
    text = json.dumps({**load(), **changes}, indent=2) + "\n"
    config_file().parent.mkdir(parents=True, exist_ok=True)
    config_file().write_text(text, encoding="utf-8")
