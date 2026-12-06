import math
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .analyzer import duplicate_groups
from .config import load_config
from .db import connect


def _features(item):
    extension = item["extension"]
    return {
        "log_size": math.log1p(item["size"]),
        "log_age_days": math.log1p(max(0, (time.time() - item["mtime"]) / 86400)),
        "path_depth": len(Path(item["path"]).parts),
        f"extension:{extension}": 1.0,
    }


def record_feedback(item, decision):
    if decision not in {"keep", "quarantine"}:
        raise ValueError("Decision must be 'keep' or 'quarantine'.")
    with connect() as con:
        con.execute(
            """
            INSERT INTO recommendation_feedback
                (path,size,mtime,extension,decision,created_at)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(path,size,mtime) DO UPDATE SET
                extension=excluded.extension,
                decision=excluded.decision,
                created_at=excluded.created_at
            """,
            (
                item["path"], item["size"], item["mtime"], item["extension"],
                decision, datetime.now(timezone.utc).isoformat(),
            ),
        )


def recommendations(scan_id):
    groups = duplicate_groups(scan_id)
    if not groups:
        return []
    with connect() as con:
        feedback = con.execute(
            "SELECT path,size,mtime,extension,decision FROM recommendation_feedback"
        ).fetchall()
    feedback_counts = Counter(row["decision"] for row in feedback)
    ml_enabled = load_config().get("use_ml", True)
    trained = ml_enabled and min(
        feedback_counts.get(label, 0) for label in ("keep", "quarantine")
    ) >= 2

    model = None
    vectorizer = None
    if trained:
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.feature_extraction import DictVectorizer

        history = [dict(row) for row in feedback]
        feedback_features = [_features(item) for item in history]
        feedback_decisions = [item["decision"] for item in history]
        vectorizer = DictVectorizer()
        matrix = vectorizer.fit_transform(feedback_features)
        model = RandomForestClassifier(
            n_estimators=100, min_samples_leaf=2, class_weight="balanced",
            random_state=17,
        )
        model.fit(matrix, feedback_decisions)

    results = []
    for group in groups:
        features = [_features(item) for item in group]
        if model and vectorizer:
            probabilities = model.predict_proba(vectorizer.transform(features))
            classes = list(model.classes_)
            confidence = [float(max(row)) for row in probabilities]
            keep_index = classes.index("keep")
            keep_probabilities = [float(row[keep_index]) for row in probabilities]
            source = "approved history"
        else:
            ordered = sorted(
                range(len(group)),
                key=lambda index: (
                    group[index]["mtime"], len(group[index]["path"]),
                    group[index]["path"],
                ),
            )
            keeper = ordered[0]
            decisions = [
                "keep" if index == keeper else "quarantine"
                for index in range(len(group))
            ]
            confidence = [0.0] * len(group)
            keep_probabilities = [
                1.0 if index == keeper else 0.0 for index in range(len(group))
            ]
            source = (
                "review history pending" if ml_enabled else "ML disabled · safe default"
            )

        keeper = max(range(len(group)), key=keep_probabilities.__getitem__)
        decisions = [
            "keep" if index == keeper else "quarantine"
            for index in range(len(group))
        ]

        for index, item in enumerate(group):
            results.append({
                **item,
                "recommendation": decisions[index],
                "confidence": confidence[index],
                "model_source": source,
            })
    return results
