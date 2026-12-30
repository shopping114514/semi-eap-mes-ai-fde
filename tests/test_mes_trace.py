"""Milestone 3：MES 过站防呆与全链路反向追溯确定性单测。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import db_session, init_db
from app.mes.models import EQP_BY_STEP, ROUTE_STEPS, STEP_TO_SEQ, TrackRequest
from app.mes.service import get_route, submit_track, trace_die, trace_lot, validate_track_step
from scripts.seed_data import seed


@pytest.fixture
def conn(tmp_path: Path):
    """每个测试使用独立 SQLite 数据库，避免污染主库。"""
    db_path = tmp_path / "mes_test.db"
    init_db(db_path)
    with db_session(db_path) as connection:
        seed(connection)
        yield connection


def test_route_order_and_metadata():
    """标准工艺路线顺序固定为 5 步。"""
    assert ROUTE_STEPS == ["DIE_ATTACH", "WIRE_BOND", "MOLDING", "ATE_TEST", "PACKING"]
    route = get_route()
    assert [item["seq"] for item in route] == [1, 2, 3, 4, 5]
    assert route[1]["default_eqp"] == "WB-01"


def test_skip_step_is_blocked_with_missing_steps(conn: sqlite3.Connection):
    """未过 WIRE_BOND 直接提交 MOLDING 必须拦截并返回缺失工序。"""
    result = validate_track_step(
        conn,
        lot_id="LOT-2026-005",
        die_id="DIE-2026-00042",  # 内置漏站夹具：缺 WIRE_BOND
        eqp_id="MD-01",
        step_name="MOLDING",
        commit=False,
    )
    assert result["allowed"] is False
    assert result["error_code"] == "SKIP_STEP"
    assert "WIRE_BOND" in result["missing_steps"]


@pytest.mark.parametrize(
    "completed_steps,target_step,expected_missing",
    [
        (["DIE_ATTACH"], "MOLDING", ["WIRE_BOND"]),
        (["DIE_ATTACH"], "ATE_TEST", ["WIRE_BOND", "MOLDING"]),
        (["DIE_ATTACH"], "PACKING", ["WIRE_BOND", "MOLDING", "ATE_TEST"]),
        (["DIE_ATTACH", "WIRE_BOND"], "ATE_TEST", ["MOLDING"]),
        (["DIE_ATTACH", "WIRE_BOND", "MOLDING"], "PACKING", ["ATE_TEST"]),
    ],
)
def test_skip_step_interception_accuracy(
    completed_steps: list[str],
    target_step: str,
    expected_missing: list[str],
    tmp_path: Path,
):
    """全覆盖典型跳站组合，漏站拦截准确率 100%（独立临时库）。"""
    db_path = tmp_path / "skip_fixture.db"
    init_db(db_path)
    with db_session(db_path) as c:
        c.executemany(
            "INSERT INTO equipments VALUES (?, ?, ?, ?)",
            [
                ("DA-02", "DIE_ATTACH", "A", "RUNNING"),
                ("WB-01", "WIRE_BOND", "A", "RUNNING"),
                ("MD-01", "MOLDING", "A", "RUNNING"),
                ("ATE-03", "ATE_TEST", "A", "RUNNING"),
                ("PK-01", "PACKING", "A", "RUNNING"),
            ],
        )
        c.execute("INSERT INTO lots VALUES ('LOT-T', 'WO-T', ?, 'IN_PROGRESS')", (completed_steps[-1],))
        for step in completed_steps:
            c.execute(
                "INSERT INTO track_logs (lot_id, die_id, eqp_id, step_name, step_seq, action, timestamp, result)"
                " VALUES ('LOT-T', 'DIE-T', ?, ?, ?, 'TRACK_OUT', '2026-12-30 08:00:00', 'PASS')",
                (EQP_BY_STEP[step], step, STEP_TO_SEQ[step]),
            )
        result = validate_track_step(
            c,
            lot_id="LOT-T",
            die_id=None,
            eqp_id=EQP_BY_STEP[target_step],
            step_name=target_step,
            commit=False,
        )
        assert result["allowed"] is False
        assert result["error_code"] == "SKIP_STEP"
        assert result["missing_steps"] == expected_missing


def test_valid_step_and_equipment_interlocks(conn: sqlite3.Connection):
    """补齐漏站后放行并写库；非法工序/机台不匹配/锁机必须拦截。"""
    ok = submit_track(
        conn,
        TrackRequest(
            lot_id="LOT-2026-005",
            die_id="DIE-2026-00042",
            eqp_id="WB-01",
            step_name="WIRE_BOND",
            timestamp="2026-12-30 11:00:00",
        ),
    )
    assert ok["allowed"] is True
    assert ok["record"]["step_seq"] == 2
    assert conn.execute(
        "SELECT COUNT(*) FROM track_logs WHERE die_id='DIE-2026-00042' AND step_name='WIRE_BOND'"
    ).fetchone()[0] == 1

    invalid = submit_track(
        conn, TrackRequest(lot_id="LOT-2026-005", die_id="DIE-2026-00042", eqp_id="WB-01", step_name="WAVE_SOLDER")
    )
    assert invalid["allowed"] is False
    assert invalid["error_code"] == "INVALID_STEP"

    mismatch = submit_track(
        conn, TrackRequest(lot_id="LOT-2026-005", die_id="DIE-2026-00042", eqp_id="DA-02", step_name="MOLDING")
    )
    assert mismatch["allowed"] is False
    assert mismatch["error_code"] == "EQP_STEP_MISMATCH"

    conn.execute("UPDATE equipments SET status='DOWN' WHERE eqp_id='MD-01'")
    locked = submit_track(
        conn, TrackRequest(lot_id="LOT-2026-005", die_id="DIE-2026-00042", eqp_id="MD-01", step_name="MOLDING")
    )
    assert locked["allowed"] is False
    assert locked["error_code"] == "EQP_LOCKED"


def test_trace_die_full_chain_with_skip_and_alarm(conn: sqlite3.Connection):
    """DIE-2026-00042：工单/晶圆/漏站/ATE 告警完整反向追溯。"""
    result = trace_die(conn, "DIE-2026-00042")
    assert result["wo_id"] == "WO-2026-002"
    assert result["product_code"] == "DRAM-D4"
    assert result["lot_id"] == "LOT-2026-005"
    assert result["wafer_id"].startswith("WAF-26-A")
    assert 1 <= result["x_coord"] <= 5 and 1 <= result["y_coord"] <= 5
    assert result["missing_steps"] == ["WIRE_BOND"]
    assert result["skip_step_detected"] is True
    assert len(result["timeline"]) == 4
    assert any(item["step"] == "WIRE_BOND" and item["missing"] for item in result["route_timeline"])
    alarm_codes = {event["alarm_code"] for event in result["eap_events"]}
    assert "ATE-ALM-203" in alarm_codes
    assert result["summary"]["verdict"] == "HOLD"


def test_trace_other_alarm_fixtures(conn: sqlite3.Connection):
    """另外 2 条告警关联异常也可被追溯捕获。"""
    die17 = trace_die(conn, "DIE-2026-00017")
    assert die17["missing_steps"] == ["MOLDING"]
    assert "WB-ALM-101" in {e["alarm_code"] for e in die17["eap_events"]}

    die31 = trace_die(conn, "DIE-2026-00031")
    assert die31["missing_steps"] == []
    assert "DA-ALM-105" in {e["alarm_code"] for e in die31["eap_events"]}


def test_trace_lot_and_missing_entity(conn: sqlite3.Connection):
    """批次追溯汇总 + 不存在实体抛 LookupError。"""
    lot = trace_lot(conn, "LOT-2026-005")
    assert lot["die_count"] == 9
    assert "DIE-2026-00042" in lot["skip_step_dies"]
    assert len(lot["die_summaries"]) == 9

    with pytest.raises(LookupError):
        trace_die(conn, "DIE-NOT-EXIST")
    with pytest.raises(LookupError):
        trace_lot(conn, "LOT-NOT-EXIST")
