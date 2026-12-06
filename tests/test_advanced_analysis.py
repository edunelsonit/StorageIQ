import sqlite3
from pathlib import Path

from PIL import Image
from pypdf import PdfWriter

from storageiq import config, db
from storageiq.analyzer import (
    document_similarity_groups, image_similarity_groups, media_duplicate_groups,
    storage_tree,
)
from storageiq.recommendations import recommendations, record_feedback
from storageiq.scanner import scan_roots


def _init_database(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    monkeypatch.setattr(config, "APP_DIR", app_dir)
    monkeypatch.setattr(config, "DB_PATH", app_dir / "test.db")
    monkeypatch.setattr(config, "CONFIG_PATH", app_dir / "test-config.json")
    monkeypatch.setattr(db, "APP_DIR", app_dir)
    monkeypatch.setattr(db, "DB_PATH", app_dir / "test.db")
    db.init_db()


def test_scan_fingerprints_similar_images_and_documents(tmp_path, monkeypatch):
    _init_database(tmp_path, monkeypatch)
    root = tmp_path / "files"
    root.mkdir()
    image = Image.new("RGB", (32, 32), "white")
    image.save(root / "image.png")
    image.save(root / "image-copy.bmp")
    text = (
        "Storage reports describe local files, directories, sizes, and review "
        "decisions with clear recommendations. " * 20
    )
    (root / "report.txt").write_text(text, encoding="utf-8")
    (root / "report-copy.md").write_text(text + "Additional appendix content.", encoding="utf-8")

    scan_id = scan_roots([str(root)])["scan_id"]

    image_groups = image_similarity_groups(scan_id)
    document_groups = document_similarity_groups(scan_id)
    assert any({Path(item["path"]).name for item in group} == {
        "image.png", "image-copy.bmp"
    } for group in image_groups)
    assert any({Path(item["path"]).name for item in group} == {
        "report.txt", "report-copy.md"
    } for group in document_groups)


def test_audio_video_duplicates_are_separated_by_media_type(tmp_path, monkeypatch):
    _init_database(tmp_path, monkeypatch)
    root = tmp_path / "media"
    root.mkdir()
    for name in ("one.mp3", "two.mp3"):
        (root / name).write_bytes(b"identical audio content")
    for name in ("one.mp4", "two.mp4"):
        (root / name).write_bytes(b"identical video content")

    scan_id = scan_roots([str(root)])["scan_id"]

    groups = media_duplicate_groups(scan_id)
    assert {group[0]["media_type"] for group in groups} == {"audio", "video"}
    assert all(len(group) == 2 for group in groups)

def test_textless_pdf_is_processed_without_failing_the_scan(tmp_path, monkeypatch):
    _init_database(tmp_path, monkeypatch)
    root = tmp_path / "pdf"
    root.mkdir()
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with (root / "blank.pdf").open("wb") as target:
        writer.write(target)

    result = scan_roots([str(root)])

    assert result["errors"] == 0
    assert result["files_seen"] == 1


def test_approved_decisions_train_future_duplicate_recommendations(
    tmp_path, monkeypatch
):
    _init_database(tmp_path, monkeypatch)
    root = tmp_path / "duplicates"
    root.mkdir()
    files = []
    for index in range(4):
        path = root / f"copy-{index}.dat"
        path.write_bytes(b"same duplicate content")
        files.append(path)
    scan_id = scan_roots([str(root)])["scan_id"]

    with db.connect() as con:
        rows = con.execute(
            "SELECT path,size,mtime,extension FROM files WHERE scan_id=?",
            (scan_id,),
        ).fetchall()
    for index, row in enumerate(rows):
        record_feedback(dict(row), "keep" if index < 2 else "quarantine")

    suggestions = recommendations(scan_id)
    assert len(suggestions) == 4
    assert sum(item["recommendation"] == "keep" for item in suggestions) == 1
    assert {item["model_source"] for item in suggestions} == {"approved history"}


def test_treemap_aggregates_folder_and_file_sizes(tmp_path, monkeypatch):
    _init_database(tmp_path, monkeypatch)
    root = tmp_path / "tree"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (root / "top.txt").write_bytes(b"abc")
    (nested / "child.txt").write_bytes(b"12345")
    scan_id = scan_roots([str(root)])["scan_id"]

    tree = storage_tree(scan_id)
    scanned_root = tree["children"][0]
    nested_node = next(node for node in scanned_root["children"] if node["name"] == "nested")
    assert tree["size"] == 8
    assert scanned_root["size"] == 8
    assert nested_node["size"] == 5


def test_existing_database_gets_similarity_columns(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    database_path = app_dir / "legacy.db"
    with sqlite3.connect(database_path) as con:
        con.execute(
            "CREATE TABLE files (id INTEGER PRIMARY KEY, scan_id INTEGER, path TEXT, "
            "size INTEGER, mtime REAL, extension TEXT, sha256 TEXT)"
        )
    monkeypatch.setattr(config, "APP_DIR", app_dir)
    monkeypatch.setattr(db, "APP_DIR", app_dir)
    monkeypatch.setattr(db, "DB_PATH", database_path)

    db.init_db()

    with db.connect() as con:
        columns = {row["name"] for row in con.execute("PRAGMA table_info(files)")}
    assert {"image_hash", "document_hash", "media_type"} <= columns
