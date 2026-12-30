"""SQLite 存储层：建表、FTS5 全文索引与连接管理（零 Docker 依赖）。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.config import settings

SCHEMA_SQL = """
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
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dies (
    die_id TEXT PRIMARY KEY,
    lot_id TEXT NOT NULL,
    wafer_id TEXT NOT NULL,
    x_coord INTEGER NOT NULL,
    y_coord INTEGER NOT NULL,
    grade TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS track_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_id TEXT NOT NULL,
    die_id TEXT NOT NULL,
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
    parsed_json TEXT,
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

-- FTS5 外部内容表：与 fault_cases 通过 rowid 一一对应，触发器保证新增即生效
CREATE VIRTUAL TABLE IF NOT EXISTS fault_cases_fts USING fts5(
    alarm_code,
    eqp_type,
    symptom,
    root_cause,
    sop_steps,
    confirmed_by,
    content='fault_cases',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS fault_cases_ai AFTER INSERT ON fault_cases BEGIN
    INSERT INTO fault_cases_fts(rowid, alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by)
    VALUES (new.id, new.alarm_code, new.eqp_type, new.symptom, new.root_cause, new.sop_steps, new.confirmed_by);
END;

CREATE TRIGGER IF NOT EXISTS fault_cases_ad AFTER DELETE ON fault_cases BEGIN
    INSERT INTO fault_cases_fts(fault_cases_fts, rowid, alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by)
    VALUES ('delete', old.id, old.alarm_code, old.eqp_type, old.symptom, old.root_cause, old.sop_steps, old.confirmed_by);
END;

CREATE TRIGGER IF NOT EXISTS fault_cases_au AFTER UPDATE ON fault_cases BEGIN
    INSERT INTO fault_cases_fts(fault_cases_fts, rowid, alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by)
    VALUES ('delete', old.id, old.alarm_code, old.eqp_type, old.symptom, old.root_cause, old.sop_steps, old.confirmed_by);
    INSERT INTO fault_cases_fts(rowid, alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by)
    VALUES (new.id, new.alarm_code, new.eqp_type, new.symptom, new.root_cause, new.sop_steps, new.confirmed_by);
END;

CREATE INDEX IF NOT EXISTS idx_track_logs_die ON track_logs(die_id);
CREATE INDEX IF NOT EXISTS idx_track_logs_lot ON track_logs(lot_id);
CREATE INDEX IF NOT EXISTS idx_eap_events_eqp_time ON eap_events(eqp_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_fault_cases_alarm ON fault_cases(alarm_code);
"""


def get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    """创建 SQLite 连接，返回 sqlite3.Row 便于按列名读取。"""
    path = settings.resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db_session(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """事务上下文：正常退出自动提交，异常回滚，且保证关闭连接。"""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> Path:
    """幂等初始化所有数据表与 FTS5 索引，返回数据库路径。"""
    path = settings.resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with db_session(path) as conn:
        conn.executescript(SCHEMA_SQL)
    return path
