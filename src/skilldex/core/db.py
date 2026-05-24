"""SQLite schema and a thin connection helper."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    label TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    root TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skills (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    source_label TEXT NOT NULL,
    path TEXT NOT NULL,
    allowed_tools TEXT NOT NULL DEFAULT '[]',
    trigger_text TEXT NOT NULL DEFAULT '',
    body_preview TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (source_label) REFERENCES sources(label)
);

CREATE INDEX IF NOT EXISTS idx_skills_name ON skills(name);

CREATE TABLE IF NOT EXISTS invocations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name TEXT NOT NULL,
    skill_id TEXT,
    session_id TEXT NOT NULL,
    project TEXT NOT NULL,
    ts TEXT NOT NULL,
    args_preview TEXT
);

CREATE INDEX IF NOT EXISTS idx_inv_skill_id ON invocations(skill_id);
CREATE INDEX IF NOT EXISTS idx_inv_ts ON invocations(ts);

CREATE TABLE IF NOT EXISTS scan_log (
    path TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    scanned_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS embeddings (
    skill_id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    vector BLOB NOT NULL,
    model TEXT NOT NULL
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            ("schema_version", str(SCHEMA_VERSION)),
        )
        conn.commit()


@contextmanager
def session(db_path: Path) -> Iterator[sqlite3.Connection]:
    init_db(db_path)
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
