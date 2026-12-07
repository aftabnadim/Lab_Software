"""Per-user settings, stored outside the shared library."""

import json
import os
import sys

from .storage import write_json

DEFAULTS = {"user_name": "", "user_email": "", "library_path": "", "workspace_path": "", "recent_libraries": []}


def config_dir():
    override = os.environ.get("PROTOSHARE_CONFIG_DIR")
    if override:
        path = override
    elif sys.platform.startswith("win"):
        path = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ProtoShare")
    elif sys.platform == "darwin":
        path = os.path.expanduser("~/Library/Application Support/ProtoShare")
    else:
        path = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                            "protoshare")
    os.makedirs(path, exist_ok=True)
    return path


def _config_path():
    return os.path.join(config_dir(), "config.json")


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(_config_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    write_json(_config_path(), {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS})


def clean_path(path):
    """Accept paths pasted from Finder/Explorer ("Copy as path" adds quotes)."""
    path = (path or "").strip().strip('"').strip("'").strip()
    if path.startswith("file://"):
        from urllib.parse import unquote, urlparse
        path = unquote(urlparse(path).path)
        if sys.platform.startswith("win") and path.startswith("/") and ":" in path[:4]:
            path = path[1:]
    return os.path.abspath(os.path.expanduser(path)) if path else ""
