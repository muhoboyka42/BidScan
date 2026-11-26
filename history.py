"""Persistent analysis history, keyed by user ID.

The database stores the full comparison context: form values, recovered object
parameters, parsed estimates (including raw table rows), the report, notices,
and the original uploaded files. No secrets are stored here.
"""
import json
import sqlite3
from datetime import datetime, timezone

from config import HISTORY_DB


def _connect():
    conn = sqlite3.connect(HISTORY_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    HISTORY_DB.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                payload TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS history_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                filename TEXT NOT NULL,
                size INTEGER NOT NULL,
                content BLOB NOT NULL,
                FOREIGN KEY(entry_id) REFERENCES history(id) ON DELETE CASCADE
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_history_user ON history(user_id, created_at DESC)")


def save_entry(user_id, payload, files=None):
    """Store one analysis. files = {"A": (filename, bytes), ...}."""
    init_db()
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report = payload.get("report") or {}
    title = payload.get("title") or (
        "Estimate comparison" if report.get("summary", {}).get("has_comparison")
        else "Single estimate check"
    )
    summary = {
        "has_comparison": report.get("summary", {}).get("has_comparison", False),
        "counts": report.get("summary", {}).get("counts", {}),
        "confidence": report.get("confidence", {}).get("score"),
        "files": {label: meta.get("filename") for label, meta in (payload.get("files") or {}).items()},
    }
    with _connect() as conn:
        cursor = conn.execute(
            "INSERT INTO history(user_id, created_at, title, summary, payload) VALUES (?, ?, ?, ?, ?)",
            (user_id, created_at, title, json.dumps(summary, ensure_ascii=False),
             json.dumps(payload, ensure_ascii=False, default=str)),
        )
        entry_id = cursor.lastrowid
        for label, item in (files or {}).items():
            filename, content = item
            conn.execute(
                "INSERT INTO history_files(entry_id, label, filename, size, content) "
                "VALUES (?, ?, ?, ?, ?)",
                (entry_id, str(label), str(filename), len(content), sqlite3.Binary(content)),
            )
    return {"id": entry_id, "created_at": created_at}


def list_entries(user_id, limit=100):
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, created_at, title, summary FROM history "
            "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, max(1, min(int(limit), 500))),
        ).fetchall()
    result = []
    for row in rows:
        try:
            summary = json.loads(row["summary"])
        except (TypeError, ValueError):
            summary = {}
        result.append({
            "id": row["id"],
            "created_at": row["created_at"],
            "title": row["title"],
            **summary,
        })
    return result


def get_entry(user_id, entry_id):
    init_db()
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, user_id, created_at, title, payload FROM history "
            "WHERE id = ? AND user_id = ?",
            (entry_id, user_id),
        ).fetchone()
        if row is None:
            return None
        files = conn.execute(
            "SELECT label, filename, size FROM history_files WHERE entry_id = ? ORDER BY label",
            (entry_id,),
        ).fetchall()
    try:
        payload = json.loads(row["payload"])
    except (TypeError, ValueError):
        return None
    payload.update({
        "id": row["id"],
        "user_id": row["user_id"],
        "created_at": row["created_at"],
        "title": row["title"],
        "stored_files": [dict(f) for f in files],
    })
    return payload


def get_file(user_id, entry_id, label):
    init_db()
    with _connect() as conn:
        row = conn.execute(
            "SELECT f.filename, f.content FROM history_files f "
            "JOIN history h ON h.id = f.entry_id "
            "WHERE f.entry_id = ? AND f.label = ? AND h.user_id = ?",
            (entry_id, str(label), user_id),
        ).fetchone()
    if row is None:
        return None
    return row["filename"], bytes(row["content"])


def delete_entry(user_id, entry_id):
    init_db()
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM history WHERE id = ? AND user_id = ?",
                              (entry_id, user_id))
        return cursor.rowcount > 0
