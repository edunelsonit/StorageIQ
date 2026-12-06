import sqlite3
from pathlib import Path
from .config import APP_DIR, DB_PATH

def connect():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS scans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            roots TEXT NOT NULL,
            files_seen INTEGER DEFAULT 0,
            bytes_seen INTEGER DEFAULT 0,
            errors INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_id INTEGER NOT NULL,
            path TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime REAL NOT NULL,
            extension TEXT NOT NULL,
            sha256 TEXT,
            image_hash TEXT,
            document_hash TEXT,
            media_type TEXT,
            FOREIGN KEY(scan_id) REFERENCES scans(id)
        );
        CREATE INDEX IF NOT EXISTS idx_files_scan_size ON files(scan_id, size);
        CREATE INDEX IF NOT EXISTS idx_files_scan_hash ON files(scan_id, sha256);
        CREATE TABLE IF NOT EXISTS quarantine (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_path TEXT NOT NULL,
            quarantine_path TEXT NOT NULL,
            size INTEGER NOT NULL,
            moved_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'quarantined'
        );
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS recommendation_feedback (
            path TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime REAL NOT NULL,
            extension TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('keep', 'quarantine')),
            created_at TEXT NOT NULL,
            PRIMARY KEY(path, size, mtime)
        );
        """)
        columns = {
            row["name"] for row in con.execute("PRAGMA table_info(files)").fetchall()
        }
        for column in ("image_hash", "document_hash", "media_type"):
            if column not in columns:
                con.execute(f"ALTER TABLE files ADD COLUMN {column} TEXT")
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_scan_image_hash "
            "ON files(scan_id, image_hash)"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_scan_document_hash "
            "ON files(scan_id, document_hash)"
        )
