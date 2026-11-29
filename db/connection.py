"""SQLite connection and schema bootstrap.

Every connection turns on foreign keys. WAL mode is set on the file by the schema.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agent.config import settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def get_conn(path: str | None = None) -> sqlite3.Connection:
    """Open a connection. `path` defaults to settings.db_path."""
    db_path = Path(path or settings.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _remove_db_files(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(f"{db_path}{suffix}") if suffix else db_path
        if candidate.exists():
            candidate.unlink()


def init_db(reset: bool = False) -> None:
    """Create the schema. When reset is true, delete the existing database first."""
    db_path = Path(settings.db_path)
    if reset:
        _remove_db_files(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = get_conn(str(db_path))
    try:
        existing = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'issuers'"
        ).fetchone()
        if existing is None:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()
