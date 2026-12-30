"""Semi-EAP-MES-AI-FDE · WorkBuddy Edition — FastAPI 入口。

FastAPI 标题：Semi-EAP-MES-AI-FDE · WorkBuddy Edition
（与 main 分支 Antigravity Edition 做版本区分）

所有 REST API 统一封装成功/失败响应；确定性规则校验失败返回 409/422/404，
绝不由 AI 放行任何硬红线。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from fastapi.exceptions import RequestValidationError

from app import EDITION
from app.ai.knowledge import add_case, list_cases
from app.ai.triage import triage
from app.config import settings
from app.db import db_session, init_db
from app.eap.parser import parse_message
from app.eap.simulator import get_sample_messages
from app.mes.models import CaseCreate, TrackRequest
from app.mes.service import get_route, submit_track, trace_die, trace_lot
from scripts.seed_data import seed_if_empty

STATIC_DIR = Path(__file__).resolve().parent / "static"


class AppError(Exception):
    """业务异常统一封装（确定性规则拦截、资源不存在等）。"""

    def __init__(
        self,
        error_code: str,
        message: str,
        status_code: int = 400,
        detail: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.status_code = status_code
        self.detail = detail or {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """启动时幂等初始化 SQLite 与仿真数据，保证零 Docker 开箱即跑。"""
    init_db()
    seed_if_empty()
    yield


app = FastAPI(
    title="Semi-EAP-MES-AI-FDE · WorkBuddy Edition",
    description=(
        "半导体 EAP / MES 智能报文解析、过站追溯与 AI 异常初筛平台（WorkBuddy Edition）。"
        "确定性规则负责报文/超时/漏站/联锁红线，AI 仅输出初筛建议，严禁自动控机。"
    ),
    version="0.1.0-workbuddy",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _error_response(
    error_code: str,
    message: str,
    status_code: int,
    detail: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "ok": False,
            "error_code": error_code,
            "message": message,
            "detail": detail or {},
        },
    )


@app.exception_handler(AppError)
async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
    return _error_response(exc.error_code, exc.message, exc.status_code, exc.detail)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return _error_response("VALIDATION_ERROR", "请求参数校验失败", 422, {"errors": exc.errors()})


class ParseRequest(BaseModel):
    """EAP 报文拆包请求。"""

    raw: str = Field(..., description="HSMS 十六进制报文或 EAP 文本日志")
    eqp_id: str | None = Field(default=None, description="可选机台号，用于生成告警码")


class TriageRequest(BaseModel):
    """AI 异常初筛请求。"""

    raw_log: str = Field(..., description="原始告警日志或 HSMS 十六进制报文")
    die_id: str | None = Field(default=None, description="可选芯片号，用于关联 MES 追溯")
    eqp_id: str | None = Field(default=None, description="可选机台号")
    use_mock: bool | None = Field(default=None, description="可选强制离线 Mock 模式")


@app.get("/", include_in_schema=False)
async def web_console() -> FileResponse:
    """单页 Web 交付控制台（WorkBuddy Edition）。"""
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    """健康检查与版本/离线模式信息。"""
    with db_session() as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("equipments", "work_orders", "lots", "dies", "track_logs", "eap_events", "fault_cases")
        }
    return {
        "ok": True,
        "edition": EDITION,
        "fastapi_title": "Semi-EAP-MES-AI-FDE · WorkBuddy Edition",
        "llm_mode": "mock" if settings.effective_mock_llm else "online",
        "llm_model": "deterministic-mock" if settings.effective_mock_llm else settings.llm_model,
        "database_path": str(settings.resolve_db_path()),
        "counts": counts,
    }


@app.get("/api/eap/samples")
async def eap_samples() -> dict[str, Any]:
    """返回 5 个典型现场报文样例，供前端一键加载。"""
    return {"ok": True, "samples": get_sample_messages()}


@app.post("/api/eap/parse")
async def eap_parse(req: ParseRequest) -> dict[str, Any]:
    """确定性解析 HSMS/SECS-II 报文或文本 EAP 日志。"""
    parsed = parse_message(req.raw, eqp_id=req.eqp_id)
    verdict = "BLOCK" if (parsed["is_truncated"] or parsed["is_timeout"] or parsed["status"] == "ALARM") else "PASS"
    return {"ok": True, "verdict": verdict, **parsed}


@app.get("/api/mes/route")
async def mes_route() -> dict[str, Any]:
    """返回标准工艺路线。"""
    return {"ok": True, "route": get_route()}


@app.post("/api/mes/track")
async def mes_track(req: TrackRequest) -> dict[str, Any]:
    """过站提交：防漏站/跳站与设备安全联锁强拦截。"""
    with db_session() as conn:
        result = submit_track(conn, req)
    if not result["allowed"]:
        raise AppError(
            error_code=result["error_code"] or "TRACK_REJECTED",
            message=result["message"],
            status_code=409,
            detail={
                "missing_steps": result["missing_steps"],
                "route": result["route"],
                "completed_steps": result["completed_steps"],
                "warnings": result["warnings"],
            },
        )
    return {"ok": True, **result}


@app.get("/api/mes/trace/lot/{lot_id}")
async def mes_trace_lot(lot_id: str) -> dict[str, Any]:
    """按批次汇总反向追溯。"""
    try:
        with db_session() as conn:
            result = trace_lot(conn, lot_id)
    except LookupError as exc:
        raise AppError("LOT_NOT_FOUND", str(exc), 404) from exc
    return {"ok": True, **result}


@app.get("/api/mes/trace/{die_id}")
async def mes_trace_die(die_id: str) -> dict[str, Any]:
    """按芯片号一键反向追溯完整链路与关联 EAP 告警。"""
    try:
        with db_session() as conn:
            result = trace_die(conn, die_id)
    except LookupError as exc:
        raise AppError("DIE_NOT_FOUND", str(exc), 404) from exc
    return {"ok": True, **result}


@app.post("/api/ai/triage")
async def ai_triage(req: TriageRequest) -> dict[str, Any]:
    """异常初筛：确定性红线 + MES 上下文 + RAG 案例 + AI 建议（严禁自动控机）。"""
    with db_session() as conn:
        result = triage(
            conn,
            req.raw_log,
            die_id=req.die_id,
            eqp_id=req.eqp_id,
            use_mock=req.use_mock,
        )
    return {"ok": True, **result}


@app.get("/api/knowledge/cases")
async def knowledge_cases(limit: int = 100) -> dict[str, Any]:
    """查看历史故障案例库。"""
    with db_session() as conn:
        cases = list_cases(conn, limit=max(1, min(limit, 500)))
    return {"ok": True, "cases": cases, "total": len(cases)}


@app.post("/api/knowledge/cases", status_code=201)
async def knowledge_add_case(req: CaseCreate) -> dict[str, Any]:
    """工程师人工确认后一键沉淀案例，立即生效供后续检索。"""
    if not req.alarm_code.strip() or not req.root_cause.strip():
        raise AppError("INVALID_CASE", "告警码与根因描述不能为空", 422)
    with db_session() as conn:
        created = add_case(
            conn,
            alarm_code=req.alarm_code,
            eqp_type=req.eqp_type,
            symptom=req.symptom,
            root_cause=req.root_cause,
            sop_steps=req.sop_steps,
            confirmed_by=req.confirmed_by,
        )
    return {"ok": True, "case": created}
