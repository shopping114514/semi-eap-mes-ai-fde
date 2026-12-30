"""OpenAI 兼容大模型客户端 + 离线确定性 Mock 兜底（Provider 无关）。

严格边界：AI 只输出日志摘要、Top-3 根因排序与人工核查建议草稿；
确定性判定（报文格式/长度、T3/T6、漏站、安全联锁）全部在调用本模块之前完成。
"""

from __future__ import annotations

import json
from typing import Any

from app.config import Settings, settings

CONTROL_POLICY = (
    "严禁自动控机：AI 输出仅作工程师初筛参考，不得自动下发任何设备控制指令或工艺参数；"
    "所有处置必须经人工确认后按现场 SOP 执行。"
)

SYSTEM_PROMPT = """你是半导体封测产线的资深 FDE 异常初筛助手。
边界约束（必须遵守）：
1. 报文格式校验、字节长度、HSMS T3/T6 超时、MES 漏站/跳站、设备安全联锁已由确定性 Python 规则完成，你不得推翻这些结论。
2. 你只负责：原始日志摘要、历史故障案例检索结果引用、Top-3 根因排序与置信度、建议人工核查步骤草稿。
3. 严禁输出任何设备控制指令、配方下发、启停机台或自动放行过站的建议。
4. 只输出合法 JSON，结构为：
{"summary": "...", "top3_causes": [{"rank":1,"cause":"...","confidence":0.8,"evidence":"...","sop_hint":"..."}], "human_check_steps": ["..."], "control_policy": "严禁自动控机..."}
"""


class LLMClient:
    """统一封装在线 OpenAI 兼容接口与离线 Mock。"""

    def __init__(self, config: Settings | None = None, *, force_mock: bool | None = None):
        self.config = config or settings
        self.use_mock = (
            self.config.effective_mock_llm if force_mock is None else bool(force_mock)
        )

    def explain(self, context: dict[str, Any]) -> dict[str, Any]:
        """根据已由确定性规则/MES/RAG 整理好的上下文生成结构化初筛建议。"""
        if self.use_mock:
            return self._mock_explain(context)

        try:
            raw = self._call_openai(context)
            parsed = json.loads(raw)
            return self._normalize_response(parsed, source="llm", model=self.config.llm_model)
        except Exception as exc:  # 网络、鉴权或 JSON 解析失败时离线兜底
            fallback = self._mock_explain(context)
            fallback["source"] = "mock_fallback"
            fallback["fallback_reason"] = str(exc)[:200]
            return fallback

    def _call_openai(self, context: dict[str, Any]) -> str:
        """调用任意 OpenAI 兼容 /chat/completions 接口。"""
        from openai import OpenAI

        client = OpenAI(
            base_url=self.config.llm_base_url,
            api_key=self.config.llm_api_key,
            timeout=15.0,
        )
        user_prompt = json.dumps(context, ensure_ascii=False, default=str)[:6000]
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"确定性上下文与历史案例如下：\n{user_prompt}"},
        ]
        try:
            response = client.chat.completions.create(
                model=self.config.llm_model,
                messages=messages,
                temperature=0.2,
                response_format={"type": "json_object"},
            )
        except Exception:
            # 部分兼容 Provider 不支持 response_format，退回普通文本模式
            response = client.chat.completions.create(
                model=self.config.llm_model,
                messages=messages,
                temperature=0.2,
            )
        return response.choices[0].message.content or "{}"

    @staticmethod
    def _normalize_response(
        parsed: dict[str, Any], *, source: str, model: str = "deterministic-mock"
    ) -> dict[str, Any]:
        """规范化 LLM 输出，强制注入禁止自动控机策略。"""
        causes = parsed.get("top3_causes") or []
        normalized_causes = []
        for idx, item in enumerate(causes[:3], start=1):
            normalized_causes.append(
                {
                    "rank": idx,
                    "cause": str(item.get("cause", "待人工确认")),
                    "confidence": float(item.get("confidence", 0.5)),
                    "evidence": str(item.get("evidence", "")),
                    "sop_hint": str(item.get("sop_hint", "")),
                }
            )
        while len(normalized_causes) < 3:
            normalized_causes.append(
                {
                    "rank": len(normalized_causes) + 1,
                    "cause": "历史案例不足以覆盖，需现场工程师人工排查",
                    "confidence": 0.2,
                    "evidence": "无更高置信度候选",
                    "sop_hint": "按设备厂商手册逐项排查并由人工确认",
                }
            )
        steps = parsed.get("human_check_steps") or []
        return {
            "source": source,
            "model": model,
            "summary": str(parsed.get("summary", "已完成确定性初筛，详见规则判定")),
            "top3_causes": normalized_causes,
            "human_check_steps": [str(step) for step in steps] or ["人工复核机台告警与 MES 过站记录"],
            "control_policy": CONTROL_POLICY,
        }

    def _mock_explain(self, context: dict[str, Any]) -> dict[str, Any]:
        """离线确定性 Mock：基于规则标签、MES 上下文与 RAG 命中案例生成建议。"""
        parsed = context.get("parsed") or {}
        mes = context.get("mes_context")
        cases = context.get("matched_cases") or []
        eqp_id = context.get("eqp_id") or parsed.get("eqp_id") or "未知机台"
        sf_code = parsed.get("sf_code") or "未知报文"
        alarm_code = parsed.get("alarm_code")
        tags = parsed.get("rule_tags") or []

        summary_parts = [
            f"{eqp_id} 命中 {sf_code}，确定性规则判定为 {parsed.get('status', 'UNKNOWN')}"
        ]
        if alarm_code:
            summary_parts.append(f"告警码 {alarm_code}")
        if parsed.get("al_text"):
            summary_parts.append(f"告警文本「{parsed['al_text']}」")
        if parsed.get("timeout_type"):
            summary_parts.append(f"{parsed['timeout_type']} 超时红线已触发")
        if parsed.get("is_truncated"):
            summary_parts.append("HSMS/SECS-II 帧长度截断红线已触发")
        if mes and mes.get("skip_step_detected"):
            summary_parts.append(
                f"关联芯片 {mes['die_id']} 存在漏站 {', '.join(mes['missing_steps'])}"
            )
        if cases:
            summary_parts.append(f"历史案例库命中 {len(cases)} 条相似案例（最高分 {cases[0].get('score', 0)}）")
        summary = "；".join(summary_parts) + "。"

        causes: list[dict[str, Any]] = []
        human_steps: list[str] = []
        if cases:
            top = cases[0]
            confidence = min(0.95, round(0.55 + (top.get("score", 0) / 300.0), 2))
            causes.append(
                {
                    "rank": 1,
                    "cause": f"[{top['alarm_code']}] {top['root_cause']}",
                    "confidence": confidence,
                    "evidence": (
                        f"命中历史故障案例 #{top['id']}（匹配方式："
                        f"{'、'.join(top.get('match_reasons', []))}）；症状：{top['symptom'][:120]}"
                    ),
                    "sop_hint": top["sop_steps"],
                }
            )
            import re

            human_steps.extend(
                [s.strip() for s in re.split(r"[;；\n]+", top["sop_steps"]) if s.strip()]
            )
        # 去重并保持顺序
        human_steps = list(dict.fromkeys(human_steps))

        # 兜底候选：由确定性规则标签推导（属于建议草稿，不改写硬判定）
        fallback_candidates = [
            (
                "T3_TIMEOUT" in tags or "T6_TIMEOUT" in tags,
                "HSMS 链路抖动或机台 EAP 进程卡死导致规定时间内未应答",
                0.48,
                "确定性规则已判定 T3/T6 超时；需人工核查会话状态与网络链路",
                "检查机台 EAP 服务、TCP 链路与 HSMS 会话重连记录",
            ),
            (
                "TRUNCATED_FRAME" in tags,
                "TCP 丢包、抓包不完整或设备端组包异常导致帧长度截断",
                0.42,
                "确定性规则已判定长度字段与实际字节数不一致",
                "重新抓包核对 4 字节长度头与 SECS-II 体长度",
            ),
            (
                "S5F1_ALARM_SET" in tags,
                "设备硬件状态异常或工艺参数漂移触发 S5F1 告警置位",
                0.45,
                "确定性规则已识别 S5F1 Alarm Set 与 ALCD/ALID",
                "核对 ALID 对应设备手册告警定义与当班工艺参数",
            ),
            (
                bool(mes and mes.get("skip_step_detected")),
                "MES 过站顺序异常：前置工序未完成即进入后续工序",
                0.5,
                f"追溯链路显示缺失工序 {', '.join(mes['missing_steps']) if mes else ''}",
                "核对机台过站日志与人工补录记录，隔离受影响芯片",
            ),
        ]
        for matched, cause, confidence, evidence, sop in fallback_candidates:
            if len(causes) >= 3:
                break
            if matched or len(causes) == 0:
                causes.append(
                    {
                        "rank": len(causes) + 1,
                        "cause": cause,
                        "confidence": confidence if matched else 0.25,
                        "evidence": evidence,
                        "sop_hint": sop,
                    }
                )

        standard_steps = [
            "人工复核原始 HSMS 十六进制报文或 EAP 日志与告警码 ALID",
            "人工核对 MES 过站记录、批次与芯片受影响范围",
            "由现场工程师按 SOP 确认根因后执行处置，严禁 AI 自动下发控机指令",
        ]
        human_steps = list(dict.fromkeys(human_steps + standard_steps))[:8]

        return self._normalize_response(
            {
                "summary": summary,
                "top3_causes": causes[:3],
                "human_check_steps": human_steps,
                "control_policy": CONTROL_POLICY,
            },
            source="mock",
            model="deterministic-mock",
        )
