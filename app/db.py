"""SQLite database initialization and connection helpers (with FTS5 full-text index)."""

import sqlite3
from pathlib import Path
from app.config import settings


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS equipments (
    eqp_id TEXT PRIMARY KEY,
    eqp_type TEXT NOT NULL,
    line_name TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_orders (
    wo_id TEXT PRIMARY KEY,
    product_code TEXT NOT NULL,
    target_qty INTEGER NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lots (
    lot_id TEXT PRIMARY KEY,
    wo_id TEXT NOT NULL,
    current_step TEXT NOT NULL,
    status TEXT NOT NULL,
    FOREIGN KEY (wo_id) REFERENCES work_orders(wo_id)
);

CREATE TABLE IF NOT EXISTS dies (
    die_id TEXT PRIMARY KEY,
    lot_id TEXT NOT NULL,
    wafer_id TEXT NOT NULL,
    x_coord INTEGER NOT NULL,
    y_coord INTEGER NOT NULL,
    grade TEXT NOT NULL,
    FOREIGN KEY (lot_id) REFERENCES lots(lot_id)
);

CREATE TABLE IF NOT EXISTS track_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_id TEXT NOT NULL,
    die_id TEXT,
    eqp_id TEXT NOT NULL,
    step_name TEXT NOT NULL,
    step_seq INTEGER NOT NULL,
    action TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    result TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eap_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    eqp_id TEXT NOT NULL,
    stream INTEGER NOT NULL,
    function INTEGER NOT NULL,
    direction TEXT NOT NULL,
    status TEXT NOT NULL,
    alarm_code TEXT,
    raw_hex TEXT,
    parsed_json TEXT NOT NULL,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fault_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alarm_code TEXT NOT NULL,
    eqp_type TEXT NOT NULL,
    symptom TEXT NOT NULL,
    root_cause TEXT NOT NULL,
    sop_steps TEXT NOT NULL,
    confirmed_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS fault_cases_fts USING fts5(
    alarm_code,
    eqp_type,
    symptom,
    root_cause,
    sop_steps,
    content='fault_cases',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS fault_cases_ai AFTER INSERT ON fault_cases BEGIN
    INSERT INTO fault_cases_fts(rowid, alarm_code, eqp_type, symptom, root_cause, sop_steps)
    VALUES (new.id, new.alarm_code, new.eqp_type, new.symptom, new.root_cause, new.sop_steps);
END;

CREATE TRIGGER IF NOT EXISTS fault_cases_ad AFTER DELETE ON fault_cases BEGIN
    INSERT INTO fault_cases_fts(fault_cases_fts, rowid, alarm_code, eqp_type, symptom, root_cause, sop_steps)
    VALUES ('delete', old.id, old.alarm_code, old.eqp_type, old.symptom, old.root_cause, old.sop_steps);
END;
"""


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or settings.resolved_db_path
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | None = None) -> Path:
    target = db_path or settings.resolved_db_path
    conn = get_connection(target)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return target
