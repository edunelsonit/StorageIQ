from pathlib import Path
import json
import os

APP_DIR = Path.home() / ".storageiq"
DB_PATH = APP_DIR / "storageiq.db"
QUARANTINE_DIR = APP_DIR / "quarantine"
LOG_PATH = APP_DIR / "storageiq.log"
CONFIG_PATH = APP_DIR / "config.json"

DEFAULT_CONFIG = {
    "exclude_paths": [],
    "use_ml": True,
    "hash_algorithm": "sha256",
    "chunk_size": 1024 * 1024,
}

def load_config():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            return {**DEFAULT_CONFIG, **data}
        except Exception:
            pass
    save_config(DEFAULT_CONFIG)
    return DEFAULT_CONFIG.copy()

def save_config(data):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
