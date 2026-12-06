import os, hashlib, time
from pathlib import Path
from datetime import datetime, timezone
import zipfile
from xml.etree import ElementTree
import psutil
from PIL import Image

from .db import connect
from .config import load_config
from .similarity import (
    AUDIO_EXTENSIONS, DOCUMENT_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS,
    fingerprint_file,
)

def _is_excluded(path, excludes):
    p = os.path.normcase(os.path.abspath(str(path)))
    for item in excludes:
        e = os.path.normcase(os.path.abspath(os.path.expanduser(item)))
        if p == e or p.startswith(e + os.sep):
            return True
    return False

def _checkpoint(cancelled, paused, progress, phase, resources):
    while paused and paused.is_set():
        if cancelled and cancelled():
            return False
        if progress:
            progress(phase, 0, 0, "Paused")
        time.sleep(0.1)
    if cancelled and cancelled():
        return False
    now = time.monotonic()
    if now - resources["checked_at"] >= 0.5:
        resources["checked_at"] = now
        cpu = psutil.cpu_percent(interval=None)
        memory = psutil.virtual_memory()
        pressure = max(
            max(0.0, (cpu - 75.0) / 25.0),
            max(0.0, (15.0 - memory.percent) / 15.0),
            max(0.0, (512 * 1024**2 - memory.available) / (512 * 1024**2)),
        )
        delay = min(0.2, pressure * 0.2)
        if delay:
            time.sleep(delay)
    return not (cancelled and cancelled())


def sha256_file(path, chunk_size=1024*1024, checkpoint=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if checkpoint and not checkpoint():
                return None
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()

def scan_roots(roots, progress=None, cancelled=None, paused=None, stage_progress=None):
    """Scan files without following symlinks. Returns scan_id, counters, errors."""
    cfg = load_config()
    excludes = cfg.get("exclude_paths", [])
    pause_event = paused if hasattr(paused, "is_set") else None
    is_cancelled = getattr(cancelled, "is_set", cancelled)
    resources = {"checked_at": 0.0}
    checkpoint = lambda phase: _checkpoint(
        is_cancelled, pause_event, stage_progress, phase, resources
    )
    if stage_progress:
        stage_progress("inventory", 0, 0, "Preparing inventory")
    roots = [str(Path(r).expanduser().resolve()) for r in roots]
    started = datetime.now(timezone.utc).isoformat()
    with connect() as con:
        cur = con.execute("INSERT INTO scans(started_at, roots) VALUES (?,?)",
                          (started, os.pathsep.join(roots)))
        scan_id = cur.lastrowid

    seen = total_bytes = errors = 0
    batch = []
    for root in roots:
        if is_cancelled and is_cancelled():
            break
        if not os.path.exists(root):
            errors += 1
            continue
        walk = os.walk(root, topdown=True, followlinks=False)
        for dirpath, dirnames, filenames in walk:
            if not checkpoint("inventory"):
                break
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(os.path.join(dirpath, d))
                           and not _is_excluded(os.path.join(dirpath, d), excludes)]
            if _is_excluded(dirpath, excludes):
                dirnames[:] = []
                continue
            for name in filenames:
                if not checkpoint("inventory"):
                    break
                path = os.path.join(dirpath, name)
                try:
                    if os.path.islink(path):
                        continue
                    st = os.stat(path, follow_symlinks=False)
                    if not os.path.isfile(path):
                        continue
                    ext = Path(name).suffix.lower() or "[no extension]"
                    batch.append((scan_id, path, st.st_size, st.st_mtime, ext, None))
                    seen += 1
                    total_bytes += st.st_size
                    if len(batch) >= 500:
                        with connect() as con:
                            con.executemany("INSERT INTO files(scan_id,path,size,mtime,extension,sha256) VALUES (?,?,?,?,?,?)", batch)
                        batch.clear()
                    if progress:
                        progress(seen, total_bytes, path)
                    if stage_progress and seen % 25 == 0:
                        stage_progress("inventory", seen, 0, path)
                except (PermissionError, OSError):
                    errors += 1
    if batch:
        with connect() as con:
            con.executemany("INSERT INTO files(scan_id,path,size,mtime,extension,sha256) VALUES (?,?,?,?,?,?)", batch)

    # Hash only files whose sizes occur more than once in this scan.
    with connect() as con:
        candidates = con.execute("""
            SELECT id,path,size FROM files
            WHERE scan_id=? AND size IN (
                SELECT size FROM files WHERE scan_id=? GROUP BY size HAVING COUNT(*) > 1
            )
        """, (scan_id, scan_id)).fetchall()

    if stage_progress:
        stage_progress("hashing", 0, len(candidates), "Hashing same-size candidates")
    hashed_count = 0
    hashed_updates = []
    for idx, row in enumerate(candidates):
        if not checkpoint("hashing"):
            break
        try:
            digest = sha256_file(
                row["path"],
                cfg["chunk_size"],
                checkpoint=lambda: checkpoint("hashing"),
            )
            if digest is not None:
                hashed_updates.append((digest, row["id"]))
                hashed_count += 1
            if len(hashed_updates) >= 500:
                with connect() as con:
                    con.executemany("UPDATE files SET sha256=? WHERE id=?", hashed_updates)
                hashed_updates.clear()
        except (PermissionError, OSError):
            errors += 1
        if stage_progress and (idx % 10 == 0 or idx + 1 == len(candidates)):
            stage_progress("hashing", idx + 1, len(candidates), row["path"])
    if hashed_updates:
        with connect() as con:
            con.executemany("UPDATE files SET sha256=? WHERE id=?", hashed_updates)

    fingerprint_extensions = (
        IMAGE_EXTENSIONS | DOCUMENT_EXTENSIONS | AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
    )
    placeholders = ",".join("?" for _ in fingerprint_extensions)
    with connect() as con:
        fingerprint_candidates = con.execute(
            f"SELECT id,path,extension FROM files WHERE scan_id=? "
            f"AND extension IN ({placeholders})",
            (scan_id, *sorted(fingerprint_extensions)),
        ).fetchall()
    if stage_progress:
        stage_progress(
            "similarity", 0, len(fingerprint_candidates),
            "Creating image and document fingerprints",
        )
    fingerprint_updates = []
    for idx, row in enumerate(fingerprint_candidates):
        if not checkpoint("similarity"):
            break
        try:
            fingerprints = fingerprint_file(row["path"])
            fingerprint_updates.append((
                fingerprints["image_hash"],
                fingerprints["document_hash"],
                fingerprints["media_type"],
                row["id"],
            ))
            if len(fingerprint_updates) >= 500:
                with connect() as con:
                    con.executemany(
                        "UPDATE files SET image_hash=?,document_hash=?,media_type=? "
                        "WHERE id=?",
                        fingerprint_updates,
                    )
                fingerprint_updates.clear()
        except (
            OSError, ValueError, zipfile.BadZipFile, ElementTree.ParseError,
            Image.DecompressionBombError, Image.DecompressionBombWarning, KeyError,
        ):
            errors += 1
        if stage_progress and (idx % 10 == 0 or idx + 1 == len(fingerprint_candidates)):
            stage_progress(
                "similarity", idx + 1, len(fingerprint_candidates), row["path"]
            )
    if fingerprint_updates:
        with connect() as con:
            con.executemany(
                "UPDATE files SET image_hash=?,document_hash=?,media_type=? WHERE id=?",
                fingerprint_updates,
            )

    finished = datetime.now(timezone.utc).isoformat()
    with connect() as con:
        con.execute("UPDATE scans SET finished_at=?, files_seen=?, bytes_seen=?, errors=? WHERE id=?",
                    (finished, seen, total_bytes, errors, scan_id))
    scan_cancelled = bool(is_cancelled and is_cancelled())
    if stage_progress:
        stage_progress("cancelled" if scan_cancelled else "complete", 1, 1, "")
    return {"scan_id": scan_id, "files_seen": seen, "bytes_seen": total_bytes,
            "errors": errors, "hashed_candidates": hashed_count, "cancelled": scan_cancelled}
