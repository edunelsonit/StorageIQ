import tempfile
from threading import Event
from pathlib import Path
from storageiq.db import init_db, connect
from storageiq.scanner import scan_roots
from storageiq.analyzer import duplicate_groups, folder_duplicate_groups
from storageiq import actions
from storageiq.resources import mounted_drives

def test_mounted_drives_are_unique_and_normalized(tmp_path, monkeypatch):
    class Partition:
        def __init__(self, mountpoint, device="/dev/test", fstype="ext4"):
            self.mountpoint = mountpoint
            self.device = device
            self.fstype = fstype

    first = str(tmp_path)
    second = str(tmp_path / ".")
    requested = []

    def list_partitions(*, all):
        requested.append(all)
        return [Partition(first), Partition(second)]

    monkeypatch.setattr(
        "storageiq.resources.psutil.disk_partitions",
        list_partitions,
    )

    drives = mounted_drives()

    assert requested == [False]
    assert len(drives) == 1

def test_duplicate_detection(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    a = home / "a.txt"; b = home / "b.txt"
    a.write_text("same content"); b.write_text("same content")
    monkeypatch.setattr("storageiq.config.APP_DIR", tmp_path / "app")
    monkeypatch.setattr("storageiq.config.DB_PATH", tmp_path / "app" / "test.db")
    monkeypatch.setattr("storageiq.config.CONFIG_PATH", tmp_path / "app" / "test-config.json")
    # db module imports its own DB_PATH; patch it too.
    monkeypatch.setattr("storageiq.db.APP_DIR", tmp_path / "app")
    monkeypatch.setattr("storageiq.db.DB_PATH", tmp_path / "app" / "test.db")
    init_db()
    stages = []
    result = scan_roots(
        [str(home)],
        cancelled=Event(),
        stage_progress=lambda stage, current, total, detail: stages.append(stage),
    )
    groups = duplicate_groups(result["scan_id"])
    assert len(groups) == 1
    assert len(groups[0]) == 2
    assert "inventory" in stages
    assert "hashing" in stages
    assert stages[-1] == "complete"


def test_folder_duplicate_detection(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    home = tmp_path / "folders"
    first = home / "first"
    second = home / "second"
    (first / "nested").mkdir(parents=True)
    (second / "nested").mkdir(parents=True)
    (first / "nested" / "same.txt").write_text("same")
    (second / "nested" / "same.txt").write_text("same")

    monkeypatch.setattr("storageiq.config.APP_DIR", app_dir)
    monkeypatch.setattr("storageiq.config.DB_PATH", app_dir / "test.db")
    monkeypatch.setattr("storageiq.config.CONFIG_PATH", app_dir / "test-config.json")
    monkeypatch.setattr("storageiq.db.APP_DIR", app_dir)
    monkeypatch.setattr("storageiq.db.DB_PATH", app_dir / "test.db")

    init_db()
    result = scan_roots([str(first), str(second)])
    groups = folder_duplicate_groups(result["scan_id"])
    assert {str(first), str(second)} in [set(group) for group in groups]


def test_quarantine_restore(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    quarantine_dir = tmp_path / "quarantine"
    source = tmp_path / "source.txt"
    source.write_text("restore me")

    monkeypatch.setattr("storageiq.config.APP_DIR", app_dir)
    monkeypatch.setattr("storageiq.config.DB_PATH", app_dir / "test.db")
    monkeypatch.setattr("storageiq.config.CONFIG_PATH", app_dir / "test-config.json")
    monkeypatch.setattr("storageiq.db.APP_DIR", app_dir)
    monkeypatch.setattr("storageiq.db.DB_PATH", app_dir / "test.db")
    monkeypatch.setattr(actions, "QUARANTINE_DIR", quarantine_dir)

    init_db()
    quarantine_path = actions.quarantine_file(source)
    assert not source.exists()
    items = actions.list_quarantine()
    assert len(items) == 1
    actions.restore_item(items[0]["id"])
    assert source.read_text() == "restore me"
    assert not Path(quarantine_path).exists()


def test_cancelled_scan_exits_while_paused(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    root = tmp_path / "scan-root"
    root.mkdir()
    monkeypatch.setattr("storageiq.config.APP_DIR", app_dir)
    monkeypatch.setattr("storageiq.config.DB_PATH", app_dir / "test.db")
    monkeypatch.setattr("storageiq.config.CONFIG_PATH", app_dir / "test-config.json")
    monkeypatch.setattr("storageiq.db.APP_DIR", app_dir)
    monkeypatch.setattr("storageiq.db.DB_PATH", app_dir / "test.db")
    init_db()

    cancelled = Event()
    paused = Event()
    cancelled.set()
    paused.set()
    result = scan_roots([str(root)], cancelled=cancelled, paused=paused)

    assert result["cancelled"]
