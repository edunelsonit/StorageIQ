import os, shutil, uuid
from datetime import datetime, timezone
from pathlib import Path
from .config import QUARANTINE_DIR
from .db import connect

def _audit(action, details):
    with connect() as con:
        con.execute("INSERT INTO audit(at,action,details) VALUES (?,?,?)",
                    (datetime.now(timezone.utc).isoformat(), action, details))

def quarantine_file(path):
    source = Path(path).resolve(strict=True)
    if not source.is_file() or source.is_symlink():
        raise ValueError("Only regular files can be quarantined.")
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    target = QUARANTINE_DIR / f"{uuid.uuid4().hex}_{source.name}"
    # Refuse cross-device moves; never silently copy/delete.
    if os.stat(source).st_dev != os.stat(QUARANTINE_DIR).st_dev:
        raise OSError("Quarantine is on another filesystem. Configure it on the same volume.")
    size = source.stat().st_size
    os.replace(source, target)
    with connect() as con:
        con.execute("INSERT INTO quarantine(original_path,quarantine_path,size,moved_at,status) VALUES (?,?,?,?,?)",
                    (str(source), str(target), size, datetime.now(timezone.utc).isoformat(), "quarantined"))
    _audit("quarantine", f"{source} -> {target}")
    return str(target)

def list_quarantine():
    with connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM quarantine WHERE status='quarantined' ORDER BY id DESC").fetchall()]

def restore_item(item_id):
    with connect() as con:
        row = con.execute("SELECT * FROM quarantine WHERE id=? AND status='quarantined'", (item_id,)).fetchone()
    if not row:
        raise ValueError("Quarantine item not found.")
    src, dest = Path(row["quarantine_path"]), Path(row["original_path"])
    if not src.exists():
        raise FileNotFoundError(src)
    if dest.exists():
        raise FileExistsError(f"Restore destination already exists: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dest)
    with connect() as con:
        con.execute("UPDATE quarantine SET status='restored' WHERE id=?", (item_id,))
    _audit("restore", f"{src} -> {dest}")

def permanently_delete(item_id):
    with connect() as con:
        row = con.execute("SELECT * FROM quarantine WHERE id=? AND status='quarantined'", (item_id,)).fetchone()
    if not row:
        raise ValueError("Quarantine item not found.")
    path = Path(row["quarantine_path"])
    if path.exists():
        path.unlink()
    with connect() as con:
        con.execute("UPDATE quarantine SET status='deleted' WHERE id=?", (item_id,))
    _audit("permanent_delete", str(path))
