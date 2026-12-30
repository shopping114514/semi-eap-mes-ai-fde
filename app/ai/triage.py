"""异常初筛编排：确定性规则红线 + MES 上下文 + 历史案例 RAG + AI 建议草稿。"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from app.ai.knowledge import search_cases
from app.ai.llm_client import CONTROL_POLICY, LLMClient
from app.eap.parser import RULE_ENGINE_VERSION, parse_message
from app.mes.service import trace_die

RE_DIE_ID = re.compile(r"\bDIE-\d{4}-\d{5}\b", re.IGNORECASE)


def _extract_die_id(raw_log: str, parsed: dict[str, Any]) -> str | None:
    """从原始日志或解析出的 SECS-II 消息体中自动提取芯片号。"""
    candidates = RE_DIE_ID.findall(raw_log or "")
    if candidates:
        return candidates[0].upper()
    body = parsed.get("body")
    if isinstance(body, list):
        for item in body:
            if isinstance(item, str) and RE_DIE_ID.search(item):
                return RE_DIE_ID.search(item).group(0).upper()
    return None


def _resolve_eqp_type(conn: sqlite3.Connection, eqp_id: str | None, mes_context: dict | None) -> str | None:
    """根据机台台账或 MES 过站工序确定设备类型，用于 RAG 精准匹配。"""
    if eqp_id:
        row = conn.execute("SELECT eqp_type FROM equipments WHERE eqp_id = ?", (eqp_id,)).fetchone()
        if row:
            return row["eqp_type"]
    if mes_context and mes_context.get("timeline"):
        return mes_context["timeline"][-1]["step_name"]
    return None


def triage(
    conn: sqlite3.Connection,
    raw_log: str,
    *,
    die_id: str | None = None,
    eqp_id: str | None = None,
    use_mock: bool | None = None,
) -> dict[str, Any]:
    """执行异常初筛全流程；硬红线判定与 AI 建议在输出中严格分层。"""
    # 步骤 1：确定性解析与规则红线（绝不交给 AI）
    parsed = parse_message(raw_log, eqp_id=eqp_id)
    resolved_eqp = eqp_id or parsed.get("eqp_id")
    resolved_die = die_id or _extract_die_id(raw_log, parsed)

    # 步骤 2：关联 MES 过站上下文
    mes_context = None
    if resolved_die:
        try:
            mes_context = trace_die(conn, resolved_die)
        except LookupError:
            mes_context = None

    # 步骤 3：检索历史故障案例库（FTS5 + 告警码/关键词混合）
    eqp_type = _resolve_eqp_type(conn, resolved_eqp, mes_context)
    keyword_parts = [raw_log[:300], parsed.get("al_text") or "", parsed.get("meaning") or ""]
    if mes_context and mes_context.get("missing_steps"):
        keyword_parts.append(" ".join(mes_context["missing_steps"]))
    matched_cases = search_cases(
        conn,
        alarm_code=parsed.get("alarm_code"),
        eqp_type=eqp_type,
        keywords=" ".join(keyword_parts),
        limit=5,
    )

    # 确定性红线汇总（规则引擎直接给出，AI 不可覆盖）
    redlines: list[dict[str, str]] = []
    if parsed.get("is_truncated"):
        redlines.append({"code": "TRUNCATED_FRAME", "message": "HSMS/SECS-II 报文长度截断，帧结构无效"})
    if parsed.get("is_timeout"):
        redlines.append(
            {"code": f"{parsed['timeout_type']}_TIMEOUT", "message": f"HSMS {parsed['timeout_type']} 通信超时"}
        )
    if parsed.get("status") == "ALARM":
        redlines.append(
            {
                "code": "S5F1_ALARM_SET",
                "message": f"设备告警置位：{parsed.get('alarm_code') or parsed.get('al_text') or 'ALID 未知'}",
            }
        )
    if mes_context and mes_context.get("skip_step_detected"):
        redlines.append(
            {
                "code": "MES_SKIP_STEP",
                "message": f"芯片 {mes_context['die_id']} 漏站：{', '.join(mes_context['missing_steps'])}",
            }
        )

    deterministic = {
        "rule_engine_version": RULE_ENGINE_VERSION,
        "verdict": "BLOCK" if redlines else "PASS",
        "redlines": redlines,
        "rule_tags": parsed["rule_tags"],
        "parsed": parsed,
        "ai_allowed_to_control_equipment": False,
    }

    # 步骤 4：调用 OpenAI 兼容 LLM 或离线 Mock 输出建议草稿
    context = {
        "eqp_id": resolved_eqp,
        "die_id": resolved_die,
        "eqp_type": eqp_type,
        "parsed": parsed,
        "mes_context": {
            "die_id": mes_context["die_id"],
            "lot_id": mes_context["lot_id"],
            "wo_id": mes_context["wo_id"],
            "missing_steps": mes_context["missing_steps"],
            "alarm_events": mes_context["eap_events"],
            "summary": mes_context["summary"],
        }
        if mes_context
        else None,
        "matched_cases": matched_cases,
        "deterministic_redlines": redlines,
    }
    ai_suggestion = LLMClient(force_mock=use_mock).explain(context)

    return {
        "resolved_eqp_id": resolved_eqp,
        "resolved_die_id": resolved_die,
        "deterministic": deterministic,
        "mes_context": mes_context,
        "matched_cases": matched_cases,
        "ai_suggestion": ai_suggestion,
        "control_policy": CONTROL_POLICY,
    }
