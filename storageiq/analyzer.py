from collections import defaultdict
import os
from pathlib import Path
from .db import connect
from .similarity import (
    DOCUMENT_DISTANCE, IMAGE_DISTANCE, group_similar,
)

def duplicate_groups(scan_id):
    groups = defaultdict(list)
    with connect() as con:
        rows = con.execute("""
            SELECT path,size,mtime,extension,sha256 FROM files
            WHERE scan_id=? AND sha256 IS NOT NULL
            ORDER BY size DESC
        """, (scan_id,)).fetchall()
    for r in rows:
        groups[(r["size"], r["sha256"])].append(dict(r))
    return [g for g in groups.values() if len(g) > 1]

def folder_duplicate_groups(scan_id):
    """Find subtrees with identical relative paths and file hashes."""
    with connect() as con:
        rows = con.execute(
            "SELECT path,sha256 FROM files WHERE scan_id=? AND sha256 IS NOT NULL",
            (scan_id,),
        ).fetchall()
        scan = con.execute("SELECT roots FROM scans WHERE id=?", (scan_id,)).fetchone()

    roots = []
    if scan and scan["roots"]:
        roots = [Path(p) for p in scan["roots"].split(__import__("os").pathsep)]
    manifests = defaultdict(set)
    for row in rows:
        p = Path(row["path"])
        ancestor = p.parent
        while True:
            try:
                relative = p.relative_to(ancestor)
            except ValueError:
                break
            manifests[str(ancestor)].add((relative.as_posix(), row["sha256"]))
            if roots and any(ancestor == root or root in ancestor.parents for root in roots):
                if ancestor in roots:
                    break
            elif ancestor.parent == ancestor:
                break
            parent = ancestor.parent
            if parent == ancestor:
                break
            ancestor = parent

    buckets = defaultdict(list)
    for folder, entries in manifests.items():
        manifest = tuple(sorted(entries))
        if manifest:
            buckets[manifest].append(folder)
    return [v for v in buckets.values() if len(v) > 1]

def storage_summary(scan_id):
    with connect() as con:
        rows = con.execute("SELECT path,size,extension FROM files WHERE scan_id=?", (scan_id,)).fetchall()
    by_ext, by_root = defaultdict(int), defaultdict(int)
    total = 0
    for r in rows:
        by_ext[r["extension"]] += r["size"]
        total += r["size"]
        parts = Path(r["path"]).parts
        path = Path(r["path"])
        root = path.anchor or (parts[0] if parts else "/")
        by_root[root] += r["size"]
    return {"total_bytes": total, "by_extension": dict(by_ext),
            "by_root": dict(by_root), "file_count": len(rows)}

def largest_files(scan_id, limit=100):
    with connect() as con:
        rows = con.execute("SELECT path,size,extension FROM files WHERE scan_id=? ORDER BY size DESC LIMIT ?",
                           (scan_id, limit)).fetchall()
    return [dict(r) for r in rows]

def image_similarity_groups(scan_id, max_distance=IMAGE_DISTANCE):
    with connect() as con:
        rows = con.execute(
            "SELECT path,size,mtime,extension,image_hash FROM files "
            "WHERE scan_id=? AND image_hash IS NOT NULL",
            (scan_id,),
        ).fetchall()
    return group_similar(rows, "image_hash", max_distance)

def document_similarity_groups(scan_id, max_distance=DOCUMENT_DISTANCE):
    with connect() as con:
        rows = con.execute(
            "SELECT path,size,mtime,extension,document_hash FROM files "
            "WHERE scan_id=? AND document_hash IS NOT NULL",
            (scan_id,),
        ).fetchall()
    return group_similar(rows, "document_hash", max_distance)

def media_duplicate_groups(scan_id, media_type=None):
    query = (
        "SELECT path,size,mtime,extension,sha256,media_type FROM files "
        "WHERE scan_id=? AND sha256 IS NOT NULL AND media_type IS NOT NULL"
    )
    params = [scan_id]
    if media_type is not None:
        query += " AND media_type=?"
        params.append(media_type)
    with connect() as con:
        rows = con.execute(query, params).fetchall()

    groups = defaultdict(list)
    for row in rows:
        groups[(row["media_type"], row["size"], row["sha256"])].append(dict(row))
    return [group for group in groups.values() if len(group) > 1]

def storage_tree(scan_id):
    """Build a directory tree sized by indexed file bytes for the treemap view."""
    with connect() as con:
        rows = con.execute(
            "SELECT path,size FROM files WHERE scan_id=?", (scan_id,)
        ).fetchall()
        scan = con.execute("SELECT roots FROM scans WHERE id=?", (scan_id,)).fetchone()
    roots = (
        [Path(root) for root in scan["roots"].split(os.pathsep)]
        if scan and scan["roots"] else []
    )
    tree = {"name": "All selected locations", "path": None, "size": 0, "children": {}}
    for row in rows:
        file_path = Path(row["path"])
        root = next(
            (candidate for candidate in sorted(roots, key=lambda p: len(str(p)), reverse=True)
             if file_path == candidate or candidate in file_path.parents),
            file_path.anchor and Path(file_path.anchor) or file_path.parent,
        )
        root_key = str(root)
        node = tree["children"].setdefault(
            root_key,
            {"name": root.name or root_key, "path": root_key, "size": 0, "children": {}},
        )
        ancestors = [tree, node]
        try:
            relative = file_path.relative_to(root)
        except ValueError:
            relative = Path(file_path.name)
        for part in relative.parts[:-1]:
            next_path = str(Path(node["path"]) / part)
            node = node["children"].setdefault(
                next_path, {"name": part, "path": next_path, "size": 0, "children": {}}
            )
            ancestors.append(node)
        file_node = {
            "name": file_path.name, "path": str(file_path), "size": row["size"],
            "children": {},
        }
        node["children"][str(file_path)] = file_node
        for ancestor in ancestors:
            ancestor["size"] += row["size"]
    return _freeze_tree(tree)

def _freeze_tree(node):
    children = [_freeze_tree(child) for child in node["children"].values()]
    return {**node, "children": sorted(children, key=lambda child: child["size"], reverse=True)}

def ml_review_scores(scan_id):
    """Advisory review ranking. ML detects unusual files, not duplicates."""
    with connect() as con:
        rows = con.execute("SELECT path,size,mtime,extension FROM files WHERE scan_id=?", (scan_id,)).fetchall()
    if not rows:
        return []
    if not __import__("storageiq.config", fromlist=["load_config"]).load_config().get("use_ml", True):
        return []
    import math, time
    now = time.time()
    exts = {r["extension"] for r in rows}
    ext_freq = {e: sum(1 for r in rows if r["extension"] == e) for e in exts}
    features, items = [], []
    for r in rows:
        age_days = max(0, (now - r["mtime"]) / 86400)
        rarity = 1 / max(1, ext_freq[r["extension"]])
        depth = len(Path(r["path"]).parts)
        features.append([math.log1p(r["size"]), math.log1p(age_days), rarity, depth])
        items.append(dict(r))
    anomaly = [
        (math.log1p(item["size"]) * 0.5 +
         max(0, (now - item["mtime"]) / 86400) / 365.0 * 0.25 +
         (1 / max(1, ext_freq[item["extension"]])) * 0.25)
        for item in items
    ]
    try:
        from sklearn.ensemble import IsolationForest
        if len(items) >= 20:
            model = IsolationForest(contamination="auto", random_state=17, n_estimators=100)
            model.fit(features)
            anomaly = [-float(v) for v in model.decision_function(features)]
    except Exception:
        pass
    for item, score in zip(items, anomaly):
        item["review_score"] = score
    return sorted(items, key=lambda x: x["review_score"], reverse=True)[:200]
