"""
MES 过站防呆校验与全链路反向追溯服务（确定性 SQL + 业务规则，严禁交给 AI 判断）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.db import get_connection
from app.mes.models import STANDARD_ROUTE, STEP_TO_SEQ, TrackRequest, TrackResponse


def submit_track_event(req: TrackRequest, db_path: Path | None = None) -> TrackResponse:
    """
    提交过站事件并执行强确定性防漏站/跳站校验：
    若批次欲进入第 N 道工序，必须先完成 1..(N-1) 全部前置工序的 TRACK_OUT，否则拦截。
    """
    step_upper = req.step_name.strip().upper()
    if step_upper not in STEP_TO_SEQ:
        return TrackResponse(
            accepted=False,
            message=f"未知工序名称 '{req.step_name}'，合法工艺路线为: {[s for _, s in STANDARD_ROUTE]}",
            lot_id=req.lot_id,
            step_name=step_upper,
        )

    target_seq = STEP_TO_SEQ[step_upper]
    conn = get_connection(db_path)
    try:
        lot_row = conn.execute("SELECT * FROM lots WHERE lot_id = ?", (req.lot_id,)).fetchone()
        if not lot_row:
            return TrackResponse(
                accepted=False,
                message=f"批次 {req.lot_id} 不存在，拦截过站",
                lot_id=req.lot_id,
                step_name=step_upper,
                step_seq=target_seq,
            )

        # 查询该批次已经完成 TRACK_OUT 且结果不为 FAIL 的工序序号
        completed_rows = conn.execute(
            """
            SELECT DISTINCT step_seq FROM track_logs
            WHERE lot_id = ? AND action = 'TRACK_OUT' AND result = 'PASS'
            """,
            (req.lot_id,),
        ).fetchall()
        completed_seqs = {int(r["step_seq"]) for r in completed_rows}

        # 检查 1 .. target_seq - 1 是否有遗漏
        missing_steps = [
            name for seq, name in STANDARD_ROUTE if seq < target_seq and seq not in completed_seqs
        ]
        if missing_steps:
            return TrackResponse(
                accepted=False,
                message=f"防漏站拦截：批次 {req.lot_id} 试图跳站进入 {step_upper}，缺少前置已完成工序 {missing_steps}",
                missing_steps=missing_steps,
                lot_id=req.lot_id,
                step_name=step_upper,
                step_seq=target_seq,
            )

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            """
            INSERT INTO track_logs (lot_id, die_id, eqp_id, step_name, step_seq, action, timestamp, result)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (req.lot_id, req.die_id, req.eqp_id, step_upper, target_seq, req.action, now_str, req.result),
        )
        new_status = "HOLD" if req.result == "HOLD" else ("DONE" if target_seq == 5 and req.action == "TRACK_OUT" else "RUNNING")
        conn.execute(
            "UPDATE lots SET current_step = ?, status = ? WHERE lot_id = ?",
            (step_upper, new_status, req.lot_id),
        )
        conn.commit()
        return TrackResponse(
            accepted=True,
            message=f"过站成功：{req.lot_id} 已完成 {step_upper} ({req.action}, {req.result})",
            lot_id=req.lot_id,
            step_name=step_upper,
            step_seq=target_seq,
        )
    finally:
        conn.close()


def trace_die_lineage(die_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """
    反向全链路追溯：输入单颗芯片号（die_id），反查工单、批次、全部过站记录、
    是否存在历史漏站异常，以及经过机台在同批次加工期间产生的 EAP 告警事件。
    """
    conn = get_connection(db_path)
    try:
        die_row = conn.execute(
            """
            SELECT d.*, l.wo_id, l.current_step, l.status AS lot_status,
                   w.product_code, w.target_qty
            FROM dies d
            JOIN lots l ON d.lot_id = l.lot_id
            JOIN work_orders w ON l.wo_id = w.wo_id
            WHERE d.die_id = ?
            """,
            (die_id,),
        ).fetchone()
        if not die_row:
            return None

        lot_id = die_row["lot_id"]
        tracks = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, lot_id, die_id, eqp_id, step_name, step_seq, action, timestamp, result
                FROM track_logs
                WHERE lot_id = ? AND (die_id IS NULL OR die_id = ?)
                ORDER BY step_seq ASC, timestamp ASC
                """,
                (lot_id, die_id),
            ).fetchall()
        ]

        # 确定性检测历史记录中是否存在跳站/漏站
        seen_seqs = sorted({int(t["step_seq"]) for t in tracks})
        skip_anomalies: list[str] = []
        if seen_seqs:
            max_seq = max(seen_seqs)
            for seq, name in STANDARD_ROUTE:
                if seq < max_seq and seq not in seen_seqs:
                    skip_anomalies.append(f"疑似历史漏站：缺少前置工序 {name} (序号 {seq})")

        eqp_ids = sorted({t["eqp_id"] for t in tracks})
        related_eap_events: list[dict[str, Any]] = []
        if eqp_ids:
            placeholders = ",".join("?" for _ in eqp_ids)
            rows = conn.execute(
                f"""
                SELECT id, eqp_id, stream, function, direction, status, alarm_code, raw_hex, parsed_json, timestamp
                FROM eap_events
                WHERE eqp_id IN ({placeholders})
                ORDER BY timestamp DESC
                LIMIT 20
                """,
                eqp_ids,
            ).fetchall()
            related_eap_events = [dict(r) for r in rows]

        return {
            "die": {
                "die_id": die_row["die_id"],
                "lot_id": lot_id,
                "wo_id": die_row["wo_id"],
                "product_code": die_row["product_code"],
                "wafer_id": die_row["wafer_id"],
                "coord": {"x": die_row["x_coord"], "y": die_row["y_coord"]},
                "grade": die_row["grade"],
                "lot_current_step": die_row["current_step"],
                "lot_status": die_row["lot_status"],
            },
            "track_history": tracks,
            "skip_step_anomalies": skip_anomalies,
            "related_eap_events": related_eap_events,
        }
    finally:
        conn.close()
