"""Milestone 4：AI 异常初筛、历史案例 RAG 与知识反哺闭环单测。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ai.knowledge import add_case, list_cases, search_cases
from app.ai.llm_client import LLMClient
from app.ai.triage import triage
from app.config import Settings
from app.db import db_session, init_db
from app.eap.simulator import S5F1_ALARM, T3_TIMEOUT_LOG, TRUNCATED_FRAME
from scripts.seed_data import seed


@pytest.fixture
def conn(tmp_path: Path):
    """每个测试独立 SQLite 数据库并灌入 10 条历史案例。"""
    db_path = tmp_path / "ai_test.db"
    init_db(db_path)
    with db_session(db_path) as connection:
        seed(connection)
        yield connection


def test_llm_client_mock_switch_and_online_fallback(monkeypatch: pytest.MonkeyPatch):
    """Provider 无关配置 + OpenAI 兼容路径 + 异常离线兜底。"""
    offline = Settings(llm_api_key="", use_mock_llm=False)
    assert LLMClient(offline).use_mock is True  # 无 Key 强制 Mock

    online = Settings(llm_base_url="https://example.com/v1", llm_api_key="sk-test", llm_model="demo", use_mock_llm=False)
    client = LLMClient(online)
    assert client.use_mock is False

    payload = {
        "summary": "模拟在线模型摘要",
        "top3_causes": [{"rank": 1, "cause": "探针污染", "confidence": 0.9, "evidence": "ALID=203", "sop_hint": "清洁探针"}],
        "human_check_steps": ["人工复核"],
    }

    class FakeCompletions:
        def __init__(self, fail: bool):
            self.fail = fail

        def create(self, **kwargs):
            assert kwargs["model"] == "demo"
            if self.fail:
                raise RuntimeError("connection refused")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload, ensure_ascii=False)))]
            )

    import openai

    monkeypatch.setattr(
        openai,
        "OpenAI",
        lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions(fail=False))),
    )
    result = client.explain({"parsed": {"sf_code": "S5F1"}})
    assert result["source"] == "llm"
    assert len(result["top3_causes"]) == 3
    assert result["top3_causes"][0]["cause"] == "探针污染"
    assert "严禁自动控机" in result["control_policy"]

    monkeypatch.setattr(
        openai,
        "OpenAI",
        lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions(fail=True))),
    )
    fallback = client.explain({"parsed": {"sf_code": "S5F1"}})
    assert fallback["source"] == "mock_fallback"
    assert "connection refused" in fallback["fallback_reason"]


def test_knowledge_fts_and_keyword_search(conn: sqlite3.Connection):
    """FTS5 + 告警码 + 中文关键词混合检索。"""
    assert len(list_cases(conn)) == 10
    hits = search_cases(conn, alarm_code="ATE-ALM-203", keywords="探针卡 接触不良")
    assert hits[0]["alarm_code"] == "ATE-ALM-203"
    assert "告警码精确匹配" in hits[0]["match_reasons"]
    assert "FTS5 全文命中" in hits[0]["match_reasons"]

    cn_hits = search_cases(conn, keywords="吸嘴真空")
    assert any(item["alarm_code"] == "DA-ALM-105" for item in cn_hits)


def test_triage_orchestration_with_mes_context(conn: sqlite3.Connection):
    """S5F1 告警 + MES 漏站上下文 + RAG 命中 + Mock 建议分层输出。"""
    result = triage(
        conn,
        S5F1_ALARM,
        die_id="DIE-2026-00042",
        eqp_id="ATE-03",
        use_mock=True,
    )
    assert result["deterministic"]["verdict"] == "BLOCK"
    assert result["deterministic"]["ai_allowed_to_control_equipment"] is False
    codes = {redline["code"] for redline in result["deterministic"]["redlines"]}
    assert "S5F1_ALARM_SET" in codes
    assert "MES_SKIP_STEP" in codes
    assert result["mes_context"]["missing_steps"] == ["WIRE_BOND"]
    assert result["matched_cases"][0]["alarm_code"] == "ATE-ALM-203"
    assert result["ai_suggestion"]["source"] == "mock"
    assert "探针卡" in result["ai_suggestion"]["top3_causes"][0]["cause"]
    assert 0.0 < result["ai_suggestion"]["top3_causes"][0]["confidence"] <= 0.95
    assert len(result["ai_suggestion"]["top3_causes"]) == 3
    assert "严禁自动控机" in result["control_policy"]


def test_new_case_immediately_hits_next_triage(conn: sqlite3.Connection):
    """知识反哺闭环：人工新增一条案例后，下一次同类报文初筛立刻命中该案例。"""
    before_fts = conn.execute("SELECT COUNT(*) FROM fault_cases_fts").fetchone()[0]
    created = add_case(
        conn,
        alarm_code="ATE-ALM-777",
        eqp_type="ATE_TEST",
        symptom="ATE-03 上报 ALID=777，Probe Head Thermal Drift，探针头温度漂移。",
        root_cause="新案例根因：探针头温控模块失效导致热膨胀错位",
        sop_steps="1. 停机冷却；2. 更换温控模块；3. 校准探针头温度曲线",
        confirmed_by="YG 现场工程师",
    )
    assert created["alarm_code"] == "ATE-ALM-777"
    assert conn.execute("SELECT COUNT(*) FROM fault_cases_fts").fetchone()[0] == before_fts + 1

    log = (
        '2026-12-30 10:00:00 [ATE-03] S5F1 EQP->EAP ALCD=81 ALID=777 '
        'ALARM_CODE=ATE-ALM-777 ALTX="Probe Head Thermal Drift"'
    )
    result = triage(conn, log, use_mock=True)
    assert result["matched_cases"][0]["alarm_code"] == "ATE-ALM-777"
    assert "FTS5 全文命中" in result["matched_cases"][0]["match_reasons"]
    assert "新案例根因" in result["ai_suggestion"]["top3_causes"][0]["cause"]


@pytest.mark.parametrize(
    "raw,expected_redline",
    [(T3_TIMEOUT_LOG, "T3_TIMEOUT"), (TRUNCATED_FRAME, "TRUNCATED_FRAME")],
)
def test_triage_deterministic_redlines(conn: sqlite3.Connection, raw: str, expected_redline: str):
    """超时与截断红线由确定性规则给出，不受 AI 影响。"""
    result = triage(conn, raw, use_mock=True)
    assert result["deterministic"]["verdict"] == "BLOCK"
    assert expected_redline in {r["code"] for r in result["deterministic"]["redlines"]}
    assert result["ai_suggestion"]["source"] == "mock"
