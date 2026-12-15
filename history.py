"""SQLite activity history storage for RSA Document Protector Web."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(__file__).resolve().parent / "data" / "history.db"


def get_db_path() -> Path:
    """Return the configured SQLite database path."""
    env_path = os.environ.get("RSA_HISTORY_DB")
    return Path(env_path) if env_path else DEFAULT_DB


def connect() -> sqlite3.Connection:
    """Open a connection to the history database and ensure schema exists."""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS activity("
        "id INTEGER PRIMARY KEY, at TEXT, action TEXT, filename TEXT, status TEXT, details TEXT)"
    )
    cols = {row[1] for row in conn.execute("PRAGMA table_info(activity)").fetchall()}
    if "details" not in cols:
        conn.execute("ALTER TABLE activity ADD COLUMN details TEXT")
    return conn


def add(
    action: str,
    filename: str,
    status: str = "Berhasil",
    details: dict[str, Any] | None = None,
) -> None:
    """Record an activity entry with optional non-sensitive process details."""
    timestamp = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    details_json = json.dumps(details, ensure_ascii=False) if details else None
    with closing(connect()) as conn:
        with conn:
            conn.execute(
                "INSERT INTO activity(at, action, filename, status, details) VALUES(?, ?, ?, ?, ?)",
                (timestamp, action, filename or "-", status, details_json),
            )


def _parse_details(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def get_all(limit: int | None = 100) -> list[dict[str, Any]]:
    """Return the latest activity records (or all records when limit is None)."""
    with closing(connect()) as conn:
        if limit is None:
            rows = conn.execute(
                "SELECT id, at, action, filename, status, details FROM activity ORDER BY id DESC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, at, action, filename, status, details FROM activity ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    return [
        {
            "id": row[0],
            "at": row[1],
            "action": row[2],
            "filename": row[3],
            "status": row[4],
            "details": _parse_details(row[5]),
        }
        for row in rows
    ]


def get_stats() -> dict[str, int]:
    """Return aggregate activity counts across the full history table."""
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT "
            "COUNT(*), "
            "SUM(CASE WHEN action IN ('Enkripsi File', 'Enkripsi PDF') AND status = 'Berhasil' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN action IN ('Dekripsi File', 'Dekripsi PDF') AND status = 'Berhasil' THEN 1 ELSE 0 END) "
            "FROM activity"
        ).fetchone()
    return {
        "total": int(row[0] or 0),
        "encrypt_ok": int(row[1] or 0),
        "decrypt_ok": int(row[2] or 0),
    }


def clear() -> None:
    """Delete all activity records."""
    with closing(connect()) as conn:
        with conn:
            conn.execute("DELETE FROM activity")
