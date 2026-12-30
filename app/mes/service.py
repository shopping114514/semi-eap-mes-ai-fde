"""MES 过站防呆与全链路反向追溯服务（100% 确定性规则，绝不由 AI 放行）。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from app.mes.models import (
    EQP_BY_STEP,
    ROUTE_STEPS,
    STEP_LABELS,
    STEP_TO_SEQ,
    TrackRequest,
)

ALERT_WINDOW_SECONDS = 300  # 过站前后 5 分钟内的同机台 EAP 告警视为关联事件


def get_route() -> list[dict[str, Any]]:
    """返回标准工艺路线（含站号、中文名与默认机台）。"""
    return [
        {
            "seq": STEP_TO_SEQ[step],
            "step": step,
            "label": STEP_LABELS[step],
            "default_eqp": EQP_BY_STEP[step],
        }
        for step in ROUTE_STEPS
    ]


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _time_bounds(timestamp: str, seconds: int = ALERT_WINDOW_SECONDS) -> tuple[str, str]:
    """计算过站时间前后窗口，统一格式化便于与 SQLite 文本时间比较。"""
    current = datetime.fromisoformat(timestamp.replace("T", " "))
    fmt = "%Y-%m-%d %H:%M:%S"
    return (
        (current - timedelta(seconds=seconds)).strftime(fmt),
        (current + timedelta(seconds=seconds)).strftime(fmt),
    )


def _normalize_timestamp(timestamp: str | None) -> str:
    if not timestamp:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return datetime.fromisoformat(timestamp.replace("T", " ")).strftime("%Y-%m-%d %H:%M:%S")


def _collect_history(
    conn: sqlite3.Connection, *, lot_id: str, die_id: str | None
) -> list[sqlite3.Row]:
    """过站历史以单颗芯片为主；未提供 die_id 时按批次聚合。"""
    if die_id:
        return conn.execute(
            "SELECT * FROM track_logs WHERE die_id = ? ORDER BY step_seq, timestamp",
            (die_id,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM track_logs WHERE lot_id = ? ORDER BY timestamp, step_seq",
        (lot_id,),
    ).fetchall()


def validate_track_step(
    conn: sqlite3.Connection,
    *,
    lot_id: str,
    die_id: str | None,
    eqp_id: str,
    step_name: str,
    action: str = "TRACK_OUT",
    timestamp: str | None = None,
    result: str = "PASS",
    commit: bool = True,
) -> dict[str, Any]:
    """确定性过站防呆校验：工序顺序、漏站/跳站、机台类型与设备安全联锁。"""
    step = (step_name or "").strip().upper()
    lot_id = lot_id.strip()
    eqp_id = eqp_id.strip()
    die_id = die_id.strip() if die_id else None
    ts = _normalize_timestamp(timestamp)

    base: dict[str, Any] = {
        "allowed": False,
        "error_code": None,
        "message": "",
        "missing_steps": [],
        "route": ROUTE_STEPS,
        "current_step": None,
        "completed_steps": [],
        "warnings": [],
        "record": None,
    }

    # 规则 1：工序必须在标准工艺路线内
    if step not in STEP_TO_SEQ:
        base["error_code"] = "INVALID_STEP"
        base["message"] = f"非法工序 {step_name}，标准路线仅允许: {' -> '.join(ROUTE_STEPS)}"
        return base

    lot = _row_to_dict(conn.execute("SELECT * FROM lots WHERE lot_id = ?", (lot_id,)).fetchone())
    if lot is None:
        base["error_code"] = "LOT_NOT_FOUND"
        base["message"] = f"批次 {lot_id} 不存在于 MES"
        return base

    if die_id:
        die = _row_to_dict(conn.execute("SELECT * FROM dies WHERE die_id = ?", (die_id,)).fetchone())
        if die is None:
            base["error_code"] = "DIE_NOT_FOUND"
            base["message"] = f"芯片 {die_id} 不存在于 MES"
            return base
        if die["lot_id"] != lot_id:
            base["error_code"] = "LOT_DIE_MISMATCH"
            base["message"] = f"芯片 {die_id} 属于批次 {die['lot_id']}，与提交批次 {lot_id} 不一致"
            return base

    # 规则 2：设备类型与工序匹配 + 设备安全联锁（均为确定性规则）
    eqp = _row_to_dict(conn.execute("SELECT * FROM equipments WHERE eqp_id = ?", (eqp_id,)).fetchone())
    if eqp is None:
        base["error_code"] = "EQUIPMENT_NOT_FOUND"
        base["message"] = f"机台 {eqp_id} 未在 EAP 设备台账登记"
        return base
    if eqp["eqp_type"] != step:
        base["error_code"] = "EQP_STEP_MISMATCH"
        base["message"] = f"机台 {eqp_id} 类型为 {eqp['eqp_type']}，与工序 {step} 不匹配（安全联锁拦截）"
        return base
    if eqp["status"] in ("DOWN", "MAINTENANCE"):
        base["error_code"] = "EQP_LOCKED"
        base["message"] = f"机台 {eqp_id} 当前状态 {eqp['status']}，禁止过站（安全联锁拦截）"
        return base
    if eqp["status"] == "ALARM":
        base["warnings"].append(f"机台 {eqp_id} 处于 ALARM 状态，请人工确认设备告警后再放行")

    history = _collect_history(conn, lot_id=lot_id, die_id=die_id)
    completed_steps = {row["step_name"] for row in history}
    completed_seq = {STEP_TO_SEQ.get(row["step_name"], 0) for row in history}
    base["completed_steps"] = [s for s in ROUTE_STEPS if s in completed_steps]
    base["current_step"] = lot["current_step"]

    target_seq = STEP_TO_SEQ[step]
    # 规则 3：防漏站/跳站——目标工序之前所有必需工序必须全部完成
    missing = [s for s in ROUTE_STEPS if STEP_TO_SEQ[s] < target_seq and s not in completed_steps]
    if missing:
        base["missing_steps"] = missing
        base["error_code"] = "SKIP_STEP"
        base["message"] = (
            f"漏站/跳站拦截：未完成 [{', '.join(missing)}] 就直接提交 {step}"
            f"（{STEP_LABELS[step]}），MES 强拦截"
        )
        return base

    # 规则 4：重复过站记录不视为跳站，但给出提示
    if step in completed_steps:
        base["warnings"].append(f"工序 {step} 已存在过站记录，本次按重复过站处理")

    base["allowed"] = True
    base["message"] = "过站防呆校验通过" if not base["warnings"] else "过站校验通过（存在告警提示）"

    if commit:
        cursor = conn.execute(
            """INSERT INTO track_logs
               (lot_id, die_id, eqp_id, step_name, step_seq, action, timestamp, result)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (lot_id, die_id or "", eqp_id, step, target_seq, action.upper(), ts, result.upper()),
        )
        new_step = max(STEP_TO_SEQ[step], max(completed_seq, default=0))
        new_status = "COMPLETED" if new_step == len(ROUTE_STEPS) else "IN_PROGRESS"
        conn.execute(
            "UPDATE lots SET current_step = ?, status = ? WHERE lot_id = ?",
            (ROUTE_STEPS[new_step - 1], new_status, lot_id),
        )
        base["record"] = {
            "id": cursor.lastrowid,
            "lot_id": lot_id,
            "die_id": die_id or "",
            "eqp_id": eqp_id,
            "step_name": step,
            "step_seq": target_seq,
            "action": action.upper(),
            "timestamp": ts,
            "result": result.upper(),
        }
    return base


def submit_track(conn: sqlite3.Connection, req: TrackRequest) -> dict[str, Any]:
    """提交过站请求并执行确定性防呆校验（校验不通过绝不写库）。"""
    return validate_track_step(
        conn,
        lot_id=req.lot_id,
        die_id=req.die_id,
        eqp_id=req.eqp_id,
        step_name=req.step_name,
        action=req.action,
        timestamp=req.timestamp,
        result=req.result,
        commit=True,
    )


def _associate_eap_events(
    conn: sqlite3.Connection, track_rows: list[sqlite3.Row]
) -> list[dict[str, Any]]:
    """按同机台 + 过站前后 5 分钟时间窗关联 EAP 告警/超时事件。"""
    seen: set[tuple[Any, ...]] = set()
    events: list[dict[str, Any]] = []
    for row in track_rows:
        start, end = _time_bounds(row["timestamp"])
        matched = conn.execute(
            """SELECT * FROM eap_events
               WHERE eqp_id = ? AND timestamp BETWEEN ? AND ?
                 AND (alarm_code IS NOT NULL OR status != 'OK')
               ORDER BY timestamp, id""",
            (row["eqp_id"], start, end),
        ).fetchall()
        for event in matched:
            key = (event["id"], row["die_id"], row["step_name"])
            if key in seen:
                continue
            seen.add(key)
            item = dict(event)
            item["step_name"] = row["step_name"]
            item["step_seq"] = row["step_seq"]
            item["track_timestamp"] = row["timestamp"]
            item["is_alarm"] = True
            events.append(item)
    return events


def trace_die(conn: sqlite3.Connection, die_id: str) -> dict[str, Any]:
    """按芯片号一键反向追溯：工单/批次/晶圆坐标 → 过站链路 → 关联机台告警。"""
    die = _row_to_dict(conn.execute("SELECT * FROM dies WHERE die_id = ?", (die_id,)).fetchone())
    if die is None:
        raise LookupError(f"芯片 {die_id} 不存在")

    lot = _row_to_dict(conn.execute("SELECT * FROM lots WHERE lot_id = ?", (die["lot_id"],)).fetchone())
    work_order = (
        _row_to_dict(conn.execute("SELECT * FROM work_orders WHERE wo_id = ?", (lot["wo_id"],)).fetchone())
        if lot else None
    )
    track_rows = conn.execute(
        "SELECT * FROM track_logs WHERE die_id = ? ORDER BY timestamp, step_seq, id",
        (die_id,),
    ).fetchall()
    timeline = []
    for row in track_rows:
        item = dict(row)
        item["step_label"] = STEP_LABELS.get(row["step_name"], row["step_name"])
        timeline.append(item)

    recorded = {row["step_name"] for row in track_rows}
    missing_steps = [step for step in ROUTE_STEPS if step not in recorded]
    eap_events = _associate_eap_events(conn, track_rows)

    # 按工艺路线生成带缺失占位的时间轴，前端可直接渲染
    timeline_by_step = {row["step_name"]: row for row in timeline}
    route_timeline = []
    for step in ROUTE_STEPS:
        row = timeline_by_step.get(step)
        route_timeline.append(
            {
                "seq": STEP_TO_SEQ[step],
                "step": step,
                "label": STEP_LABELS[step],
                "status": "MISSING" if row is None else row["result"],
                "eqp_id": row["eqp_id"] if row else EQP_BY_STEP[step],
                "timestamp": row["timestamp"] if row else None,
                "missing": row is None,
            }
        )

    return {
        "die_id": die_id,
        "lot_id": die["lot_id"],
        "wo_id": lot["wo_id"] if lot else None,
        "product_code": work_order["product_code"] if work_order else None,
        "wo_status": work_order["status"] if work_order else None,
        "wafer_id": die["wafer_id"],
        "x_coord": die["x_coord"],
        "y_coord": die["y_coord"],
        "grade": die["grade"],
        "route": get_route(),
        "timeline": timeline,
        "route_timeline": route_timeline,
        "eap_events": eap_events,
        "missing_steps": missing_steps,
        "skip_step_detected": bool(missing_steps),
        "summary": {
            "expected_steps": len(ROUTE_STEPS),
            "completed_steps": len(recorded),
            "missing_steps": len(missing_steps),
            "alarm_events": len(eap_events),
            "verdict": "HOLD" if (missing_steps or eap_events) else "PASS",
        },
    }


def trace_lot(conn: sqlite3.Connection, lot_id: str) -> dict[str, Any]:
    """按批次号反向追溯：汇总所有芯片的漏站与关联告警。"""
    lot = _row_to_dict(conn.execute("SELECT * FROM lots WHERE lot_id = ?", (lot_id,)).fetchone())
    if lot is None:
        raise LookupError(f"批次 {lot_id} 不存在")
    work_order = _row_to_dict(
        conn.execute("SELECT * FROM work_orders WHERE wo_id = ?", (lot["wo_id"],)).fetchone()
    )
    dies = conn.execute("SELECT die_id FROM dies WHERE lot_id = ? ORDER BY die_id", (lot_id,)).fetchall()
    die_traces = [trace_die(conn, row["die_id"]) for row in dies]
    skip_step_dies = [t["die_id"] for t in die_traces if t["skip_step_detected"]]
    all_events = sorted(
        { (e["id"], e["timestamp"], e["alarm_code"], e["eqp_id"]): e
          for t in die_traces for e in t["eap_events"] }.values(),
        key=lambda e: (e["timestamp"], e["id"]),
    )
    return {
        "lot_id": lot_id,
        "wo_id": lot["wo_id"],
        "product_code": work_order["product_code"] if work_order else None,
        "current_step": lot["current_step"],
        "status": lot["status"],
        "die_count": len(die_traces),
        "skip_step_dies": skip_step_dies,
        "eap_events": all_events,
        "die_summaries": [
            {
                "die_id": t["die_id"],
                "wafer_id": t["wafer_id"],
                "x_coord": t["x_coord"],
                "y_coord": t["y_coord"],
                "grade": t["grade"],
                "missing_steps": t["missing_steps"],
                "alarm_events": len(t["eap_events"]),
                "verdict": t["summary"]["verdict"],
            }
            for t in die_traces
        ],
    }
