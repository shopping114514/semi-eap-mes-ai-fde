"""FastAPI end-to-end HTTP contract & Web Console branding tests."""

from fastapi.testclient import TestClient
from app.main import app


def test_health_and_web_console_branding() -> None:
    with TestClient(app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        body = r_health.json()
        assert body["status"] == "ok"
        assert "Antigravity" in body["edition"]
        assert "SEMI E37" in body["protocol_standard"]

        r_ui = client.get("/")
        assert r_ui.status_code == 200
        assert "Antigravity Edition v1.1" in r_ui.text


def test_eap_parse_and_mes_trace_contract() -> None:
    with TestClient(app) as client:
        samples = client.get("/api/eap/samples").json()
        assert len(samples) >= 5

        r_parse = client.post("/api/eap/parse", json={"raw_input": samples[0]["payload"]})
        assert r_parse.status_code == 200
        assert r_parse.json()["sf_code"] == "S5F1"

        r_trace = client.get("/api/mes/trace/DIE-2026-00025")
        assert r_trace.status_code == 200
        assert len(r_trace.json()["skip_step_anomalies"]) == 1

        r_404 = client.get("/api/mes/trace/DIE-NOT-EXIST")
        assert r_404.status_code == 404
        err = r_404.json()
        assert err["ok"] is False
        assert err["error_code"] == "DIE_NOT_FOUND"


def test_skip_step_and_triage_contract() -> None:
    with TestClient(app) as client:
        r_track = client.post(
            "/api/mes/track",
            json={"lot_id": "LOT-2026-C02", "eqp_id": "MOLD-01", "step_name": "MOLDING"},
        )
        assert r_track.status_code == 200
        assert r_track.json()["accepted"] is False
        assert "WIRE_BOND" in r_track.json()["missing_steps"]

        samples = client.get("/api/eap/samples").json()
        r_triage = client.post(
            "/api/ai/triage",
            json={"raw_input": samples[0]["payload"], "eqp_id": "WB-01", "die_id": "DIE-2026-00012"},
        )
        assert r_triage.status_code == 200
        t = r_triage.json()
        assert t["ai_allowed_to_control_equipment"] is False
        assert len(t["matched_cases"]) >= 1
