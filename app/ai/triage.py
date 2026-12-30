"""异常初筛编排引擎：确定性 EAP 解析 + MES 追溯上下文 + 历史故障 RAG + AI 根因推荐。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.ai.knowledge import search_fault_cases
from app.ai.llm_client import LLMClient
from app.eap.parser import parse_eap_input
from app.mes.service import trace_die_lineage


def run_anomaly_triage(
    raw_input: str,
    eqp_id: str | None = None,
    die_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    # 1. 确定性协议解析与红线判定（绝不交给 AI）
    parsed = parse_eap_input(raw_input=raw_input, eqp_id=eqp_id)
    parsed_dict = parsed.model_dump()

    # 2. 若提供了芯片号，关联 MES 反向追溯上下文
    mes_context = trace_die_lineage(die_id, db_path=db_path) if die_id and die_id.strip() else None

    # 3. 三层混合检索历史故障案例库（告警码精确 + FTS5 + 中文 bigram）
    query_text = " ".join(
        filter(
            None,
            [
                parsed.alarm_code,
                parsed.alarm_text,
                parsed.sf_code,
                parsed.eqp_id,
                raw_input[:200],
            ],
        )
    )
    matched_cases = search_fault_cases(
        query_text=query_text,
        alarm_code=parsed.alarm_code,
        top_k=3,
        db_path=db_path,
    )

    # 4. 调用 LLM（或离线 Mock）输出结构化初筛建议
    client = LLMClient()
    ai_advice = client.generate_triage_json(
        parsed_eap=parsed_dict,
        mes_context=mes_context,
        matched_cases=matched_cases,
    )

    return {
        "ai_allowed_to_control_equipment": False,
        "deterministic_eap": parsed_dict,
        "mes_context": mes_context,
        "matched_cases": matched_cases,
        "ai_triage": ai_advice,
    }
