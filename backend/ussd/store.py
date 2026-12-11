"""SQLite records for the experiment, handset sessions, and fictional ledger."""

import sqlite3
from pathlib import Path

from .intelligence_schema import SCHEMA as INTELLIGENCE_SCHEMA

SCHEMA = """
CREATE TABLE IF NOT EXISTS invitations (
    token_hash TEXT PRIMARY KEY, subject TEXT NOT NULL, experience TEXT NOT NULL,
    purpose TEXT NOT NULL, language TEXT, config TEXT NOT NULL, seed INTEGER, trace TEXT NOT NULL,
    first_started_at INTEGER, owner TEXT, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS assignments (
    position INTEGER PRIMARY KEY, timeout INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS researchers (
    token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, dial_id TEXT NOT NULL,
    invitation TEXT REFERENCES invitations(token_hash), subject TEXT NOT NULL,
    experience TEXT NOT NULL, purpose TEXT NOT NULL, language TEXT NOT NULL,
    config TEXT NOT NULL, trace TEXT NOT NULL, seed INTEGER,
    started_at INTEGER NOT NULL, recovery_anchor INTEGER NOT NULL,
    overall_at INTEGER, ready_at INTEGER, visible_at INTEGER, deadline INTEGER,
    ended_at INTEGER, phase TEXT NOT NULL, screen TEXT NOT NULL, notice TEXT,
    revision INTEGER NOT NULL DEFAULT 1, op INTEGER NOT NULL DEFAULT -1,
    recipient TEXT, amount INTEGER, pin_attempts INTEGER NOT NULL DEFAULT 0,
    exposure_at INTEGER, outcome TEXT, UNIQUE(owner, dial_id)
);
CREATE INDEX IF NOT EXISTS session_ready ON sessions(ready_at) WHERE ready_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS session_deadline ON sessions(deadline) WHERE deadline IS NOT NULL;
CREATE INDEX IF NOT EXISTS session_cap ON sessions(overall_at) WHERE overall_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS operations (
    session_id TEXT NOT NULL REFERENCES sessions(id), op INTEGER NOT NULL,
    requested_at INTEGER NOT NULL, target_ms REAL NOT NULL, wait_ms REAL NOT NULL,
    fault TEXT, completed_at INTEGER, actual_ms INTEGER, result TEXT,
    PRIMARY KEY(session_id, op)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id),
    at INTEGER NOT NULL, kind TEXT NOT NULL, screen TEXT NOT NULL, revision INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_session ON events(session_id, id);
CREATE TABLE IF NOT EXISTS accounts (
    session_id TEXT NOT NULL REFERENCES sessions(id), account TEXT NOT NULL,
    balance INTEGER NOT NULL CHECK(balance >= 0), PRIMARY KEY(session_id, account)
);
CREATE TABLE IF NOT EXISTS payments (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id), reference TEXT NOT NULL UNIQUE,
    recipient TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0), status TEXT NOT NULL,
    created_at INTEGER NOT NULL, posted_at INTEGER, updated_at INTEGER NOT NULL,
    due_at INTEGER, planned_result TEXT NOT NULL, reversal_ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS payment_due ON payments(due_at) WHERE due_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS ledger (
    session_id TEXT NOT NULL REFERENCES payments(session_id), entry TEXT NOT NULL,
    account TEXT NOT NULL, delta INTEGER NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY(session_id, entry, account),
    FOREIGN KEY(session_id, account) REFERENCES accounts(session_id, account)
);
"""


def connect(path):
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(SCHEMA)
    db.executescript(INTELLIGENCE_SCHEMA)
    return db
