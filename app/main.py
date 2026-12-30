"""FastAPI 主入口：EAP 报文解析、MES 过站与追溯、AI 异常初筛、案例沉淀与 Web 控制台。"""

from __future__ import annotations

from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.ai.knowledge import NewFaultCaseRequest, add_fault_case, list_fault_cases
from app.ai.triage import run_anomaly_triage
from app.config import settings
from app.db import init_db
from app.eap.parser import parse_eap_input
from app.eap.simulator import SAMPLE_MESSAGES
from app.mes.models import TrackRequest
from app.mes.service import submit_track_event, trace_die_lineage


app = FastAPI(
    title="Semi-EAP-MES-AI-FDE (Antigravity Edition)",
    description="半导体 EAP/MES 智能报文解析、过站追溯与 AI 异常初筛平台",
    version="1.0.0-antigravity",
)

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


@app.on_event("startup")
def _startup() -> None:
    init_db()


class EapParseRequest(BaseModel):
    raw_input: str = Field(..., min_length=2)
    eqp_id: str | None = None


class AiTriageRequest(BaseModel):
    raw_input: str = Field(..., min_length=2)
    eqp_id: str | None = None
    die_id: str | None = None


@app.get("/", include_in_schema=False)
def serve_ui() -> FileResponse:
    return FileResponse(STATIC_INDEX)


@app.get("/api/health")
def health_check() -> dict:
    return {
        "status": "ok",
        "edition": settings.edition,
        "use_mock_llm": settings.use_mock_llm or not bool(settings.llm_api_key.strip()),
    }


@app.get("/api/eap/samples")
def get_eap_samples() -> list[dict[str, str]]:
    return SAMPLE_MESSAGES


@app.post("/api/eap/parse")
def api_parse_eap(req: EapParseRequest) -> dict:
    return parse_eap_input(req.raw_input, eqp_id=req.eqp_id).model_dump()


@app.post("/api/mes/track")
def api_mes_track(req: TrackRequest) -> dict:
    res = submit_track_event(req)
    return res.model_dump()


@app.get("/api/mes/trace/{die_id}")
def api_mes_trace(die_id: str) -> dict:
    data = trace_die_lineage(die_id)
    if not data:
        raise HTTPException(status_code=404, detail=f"未找到芯片 {die_id} 的追溯记录")
    return data


@app.post("/api/ai/triage")
def api_ai_triage(req: AiTriageRequest) -> dict:
    return run_anomaly_triage(
        raw_input=req.raw_input,
        eqp_id=req.eqp_id,
        die_id=req.die_id,
    )


@app.get("/api/knowledge/cases")
def api_list_cases() -> list[dict]:
    return list_fault_cases()


@app.post("/api/knowledge/cases")
def api_add_case(req: NewFaultCaseRequest) -> dict:
    return add_fault_case(req)
