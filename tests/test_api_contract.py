"""Milestone 5：FastAPI REST 契约与单页 Web 控制台端到端测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.eap.simulator import S5F1_ALARM


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离数据库，避免 API 测试污染演示库。"""
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "api_test.db"))
    with TestClient(app) as test_client:
        yield test_client


def test_edition_branding_and_web_console(client: TestClient):
    """README / FastAPI / Web 三处版本标注中的 FastAPI 与 Web 检查。"""
    health = client.get("/api/health").json()
    assert health["ok"] is True
    assert health["edition"] == "WorkBuddy Edition"
    assert "WorkBuddy Edition" in health["fastapi_title"]
    assert health["llm_mode"] == "mock"
    assert app.title == "Semi-EAP-MES-AI-FDE · WorkBuddy Edition"

    home = client.get("/")
    assert home.status_code == 200
    assert "WorkBuddy Edition" in home.text
    for tab in ("EAP 报文拆包", "MES 芯片反向追溯", "AI 异常初筛与案例沉淀", "历史案例库"):
        assert tab in home.text


def test_eap_parse_and_mes_trace_api(client: TestClient):
    """报文拆包与芯片反向追溯 API 契约。"""
    samples = client.get("/api/eap/samples").json()["samples"]
    assert len(samples) == 5

    parsed = client.post("/api/eap/parse", json={"raw": S5F1_ALARM, "eqp_id": "ATE-03"}).json()
    assert parsed["ok"] is True
    assert parsed["sf_code"] == "S5F1"
    assert parsed["alarm_code"] == "ATE-ALM-203"
    assert parsed["verdict"] == "BLOCK"

    trace = client.get("/api/mes/trace/DIE-2026-00042").json()
    assert trace["ok"] is True
    assert trace["missing_steps"] == ["WIRE_BOND"]
    assert any(e["alarm_code"] == "ATE-ALM-203" for e in trace["eap_events"])

    assert client.get("/api/mes/trace/NOT-EXIST").status_code == 404


def test_track_interception_and_knowledge_loop_api(client: TestClient):
    """过站漏站 409 拦截 + 案例沉淀 API 后立即命中下一次初筛。"""
    rejected = client.post(
        "/api/mes/track",
        json={
            "lot_id": "LOT-2026-005",
            "die_id": "DIE-2026-00042",
            "eqp_id": "MD-01",
            "step_name": "MOLDING",
        },
    )
    assert rejected.status_code == 409
    body = rejected.json()
    assert body["ok"] is False
    assert body["error_code"] == "SKIP_STEP"
    assert body["detail"]["missing_steps"] == ["WIRE_BOND"]

    allowed = client.post(
        "/api/mes/track",
        json={
            "lot_id": "LOT-2026-005",
            "die_id": "DIE-2026-00042",
            "eqp_id": "WB-01",
            "step_name": "WIRE_BOND",
        },
    )
    assert allowed.status_code == 200
    assert allowed.json()["allowed"] is True

    added = client.post(
        "/api/knowledge/cases",
        json={
            "alarm_code": "ATE-ALM-888",
            "eqp_type": "ATE_TEST",
            "symptom": "S5F1 ALID=888 Tester Power Rail Drop",
            "root_cause": "API 闭环验证根因：测试机电源轨电压跌落",
            "sop_steps": "1. 检查电源模块；2. 复测电压曲线",
            "confirmed_by": "API 测试工程师",
        },
    )
    assert added.status_code == 201
    assert added.json()["case"]["alarm_code"] == "ATE-ALM-888"

    log = '2026-12-30 10:00:00 [ATE-03] S5F1 ALCD=81 ALID=888 ALARM_CODE=ATE-ALM-888 ALTX="Tester Power Rail Drop"'
    triaged = client.post("/api/ai/triage", json={"raw_log": log}).json()
    assert triaged["ok"] is True
    assert triaged["matched_cases"][0]["alarm_code"] == "ATE-ALM-888"
    assert "API 闭环验证根因" in triaged["ai_suggestion"]["top3_causes"][0]["cause"]
    assert "严禁自动控机" in triaged["control_policy"]
