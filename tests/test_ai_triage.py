"""Unit tests for AI triage pipeline, Chinese bigram retrieval, and live knowledge feedback loop."""

from pathlib import Path
from app.ai.knowledge import NewFaultCaseRequest, add_fault_case, search_fault_cases
from app.ai.triage import run_anomaly_triage
from app.eap.simulator import SAMPLE_MESSAGES
from scripts.seed_data import seed_all


def test_triage_hits_seeded_case_and_keeps_safety_boundary(tmp_path: Path) -> None:
    db = tmp_path / "test_ai.db"
    seed_all(db)

    sample = SAMPLE_MESSAGES[0]
    res = run_anomaly_triage(
        raw_input=sample["payload"],
        eqp_id=sample["eqp_id"],
        die_id=sample["die_id"],
        db_path=db,
    )
    assert res["ai_allowed_to_control_equipment"] is False
    assert res["deterministic_eap"]["alarm_code"] == "ALM_WB_5004"
    assert len(res["matched_cases"]) >= 1
    assert res["matched_cases"][0]["alarm_code"] == "ALM_WB_5004"
    assert "严禁自动" in res["ai_triage"]["safety_boundary"]


def test_chinese_bigram_fallback_hits_without_alarm_code(tmp_path: Path) -> None:
    db = tmp_path / "test_zh.db"
    seed_all(db)

    # 纯中文口语化故障描述（不带任何英文告警码），验证中文 2-gram 混合检索稳定召回
    hits = search_fault_cases(query_text="吸嘴真空负压偏低报警停机", alarm_code=None, top_k=3, db_path=db)
    assert any(c["alarm_code"] == "ALM_DA_2011" for c in hits)


def test_feedback_loop_newly_added_case_immediately_retrieved(tmp_path: Path) -> None:
    db = tmp_path / "test_feedback.db"
    seed_all(db)

    add_fault_case(
        NewFaultCaseRequest(
            alarm_code="ALM_CUSTOM_9999",
            eqp_type="WIRE_BONDER",
            symptom="自定义新客户焊线温控异常",
            root_cause="加热块温控线松动",
            sop_steps="紧固温控端子并红外复核",
            confirmed_by="Antigravity-Test",
        ),
        db_path=db,
    )
    res = run_anomaly_triage(
        raw_input="2026-12-30 16:00:00 EQP=WB-01 E2H S5F1 ALID=ALM_CUSTOM_9999 MSG=Temp drift",
        db_path=db,
    )
    assert any(c["alarm_code"] == "ALM_CUSTOM_9999" for c in res["matched_cases"])
