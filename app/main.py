"""FastAPI 主入口（Antigravity Edition v1.1）：modern lifespan + 统一 AppError 封装 + 4-Tab Web 控制台。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.ai.knowledge import NewFaultCaseRequest, add_fault_case, list_fault_cases
from app.ai.triage import run_anomaly_triage
from app.config import settings
from app.db import init_db
from app.eap.parser import parse_eap_input
from app.eap.simulator import SAMPLE_MESSAGES
from app.mes.models import TrackRequest
from app.mes.service import submit_track_event, trace_die_lineage
from scripts.seed_data import seed_if_empty


class AppError(Exception):
    """统一业务异常封装（确定性拦截、资源未找到等）。"""

    def __init__(self, error_code: str, message: str, status_code: int = 400, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.status_code = status_code
        self.detail = detail or {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_if_empty()
    yield


app = FastAPI(
    title="Semi-EAP-MES-AI-FDE (Antigravity Edition v1.1)",
    description="半导体 EAP/MES 智能报文解析（严格 SEMI E37/E5）、过站追溯与 AI 异常初筛平台",
    version="1.1.0-antigravity",
    lifespan=lifespan,
)

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


@app.exception_handler(AppError)
async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"ok": False, "error_code": exc.error_code, "message": exc.message, "detail": exc.detail},
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"ok": False, "error_code": "VALIDATION_ERROR", "message": "请求参数校验失败", "detail": {"errors": exc.errors()}},
    )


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
        "version": "1.1.0-antigravity",
        "protocol_standard": "SEMI E37 (HSMS) + SEMI E5 (SECS-II)",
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
        raise AppError("DIE_NOT_FOUND", f"未找到芯片 {die_id} 的追溯记录", status_code=404, detail={"die_id": die_id})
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
