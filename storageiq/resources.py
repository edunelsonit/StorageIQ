import os

import psutil

from .config import APP_DIR


def mounted_drives():
    """Return mounted drive partitions with unique, normalized mount points."""
    partitions = psutil.disk_partitions(all=False)
    drives = []
    seen = set()

    for partition in partitions:
        mountpoint = getattr(partition, "mountpoint", "")
        if not mountpoint:
            continue
        normalized = os.path.abspath(os.path.normpath(os.path.expanduser(mountpoint)))
        key = os.path.normcase(normalized)
        if key in seen:
            continue
        seen.add(key)
        drives.append((partition, normalized))

    return drives


def resource_snapshot(paths=()):
    memory = psutil.virtual_memory()
    disks = {}
    for path in [*paths, APP_DIR]:
        try:
            resolved = os.path.abspath(path)
            usage = psutil.disk_usage(resolved)
            disks[(usage.total, usage.free)] = usage
        except (OSError, ValueError):
            continue
    tightest_disk = min(disks.values(), key=lambda usage: usage.free, default=None)
    return {
        "cpu_percent": psutil.cpu_percent(interval=None),
        "memory_total": memory.total,
        "memory_available": memory.available,
        "memory_percent": memory.percent,
        "disk_total": tightest_disk.total if tightest_disk else None,
        "disk_free": tightest_disk.free if tightest_disk else None,
        "disk_percent": tightest_disk.percent if tightest_disk else None,
    }
