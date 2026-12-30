"""OpenAI 兼容大模型客户端（支持任意厂商 BASE_URL，并在无 Key 时提供确定性离线 Mock 兜底）。"""

from __future__ import annotations

import json
from typing import Any

from openai import OpenAI
from app.config import settings


class LLMClient:
    def __init__(self) -> None:
        self.use_mock = settings.use_mock_llm or not bool(settings.llm_api_key.strip())
        self._client: OpenAI | None = None
        if not self.use_mock:
            self._client = OpenAI(
                api_key=settings.llm_api_key,
                base_url=settings.llm_base_url,
                timeout=30.0,
            )

    def generate_triage_json(
        self,
        parsed_eap: dict[str, Any],
        mes_context: dict[str, Any] | None,
        matched_cases: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """生成结构化异常初筛建议（严格返回 JSON，不含任何自动控机指令）。"""
        if self.use_mock or self._client is None:
            return self._mock_triage(parsed_eap, mes_context, matched_cases)

        system_prompt = (
            "你是一名资深半导体封测厂 FDE（前沿部署工程师）AI 初筛助手。"
            "请严格基于给定的确定性 EAP 解析结果、MES 过站上下文与历史故障案例库输出 JSON。"
            "严禁编造不存在的数据，严禁建议系统自动向设备下发控制指令。"
            "输出 JSON 字段必须包含：summary(字符串)、top_root_causes(列表，每项含 cause/confidence/evidence)、"
            "recommended_checks(字符串列表)、safety_boundary(字符串)。"
        )
        user_payload = {
            "parsed_eap": parsed_eap,
            "mes_context": mes_context,
            "matched_cases": matched_cases,
        }
        try:
            resp = self._client.chat.completions.create(
                model=settings.llm_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
                response_format={"type": "json_object"},
                temperature=0.2,
            )
            content = resp.choices[0].message.content or "{}"
            data = json.loads(content)
            data["mode"] = f"live_api:{settings.llm_model}"
            return data
        except Exception as exc:
            fallback = self._mock_triage(parsed_eap, mes_context, matched_cases)
            fallback["mode"] = f"mock_fallback ({type(exc).__name__})"
            return fallback

    def _mock_triage(
        self,
        parsed_eap: dict[str, Any],
        mes_context: dict[str, Any] | None,
        matched_cases: list[dict[str, Any]],
    ) -> dict[str, Any]:
        eqp = parsed_eap.get("eqp_id") or "未知机台"
        sf = parsed_eap.get("sf_code") or "未知指令"
        alarm_code = parsed_eap.get("alarm_code") or "无明确告警码"
        flags = parsed_eap.get("rule_flags") or []

        causes: list[dict[str, Any]] = []
        checks: list[str] = []

        for idx, case in enumerate(matched_cases[:3]):
            conf = round(max(0.55, 0.92 - idx * 0.14), 2)
            causes.append(
                {
                    "cause": f"[历史案例#{case['id']}] {case['root_cause']}",
                    "confidence": conf,
                    "evidence": f"命中告警码/特征: {case['alarm_code']} ({case['eqp_type']})",
                }
            )
            checks.append(f"参考案例#{case['id']} SOP：{case['sop_steps']}")

        if not causes:
            if "T3_TIMEOUT_DETECTED" in flags:
                causes.append(
                    {
                        "cause": "机台侧 SECS/HSMS 进程阻塞或网络链路抖动导致 T3 回复超时",
                        "confidence": 0.85,
                        "evidence": "确定性规则命中 T3_TIMEOUT_DETECTED",
                    }
                )
                checks.append("检查机台工控机 TCP 端口连接状态、抓包确认 S2F42 是否发出，必要时核查机台处于 Local/Remote 模式")
            elif "FRAME_TRUNCATED" in flags or "LENGTH_MISMATCH" in flags:
                causes.append(
                    {
                        "cause": "HSMS TCP 粘包/半包未正确分帧，或底层驱动报文长度字段异常",
                        "confidence": 0.90,
                        "evidence": f"确定性规则命中 {flags}",
                    }
                )
                checks.append("对照 HSMS 4字节长度头抓包排查 TCP 分帧逻辑，检查 EAP 接收缓冲区设置")
            else:
                causes.append(
                    {
                        "cause": f"机台 {eqp} 上报新类型异常 ({sf} / {alarm_code})，历史库暂无直接匹配案例",
                        "confidence": 0.60,
                        "evidence": "需工程师现场核查设备原始日志并沉淀新案例",
                    }
                )
                checks.append("调取该机台前后 5 分钟原始 SECS 日志与工艺参数曲线，确认根因后点击【沉淀为新案例】")

        if mes_context and mes_context.get("skip_step_anomalies"):
            causes.insert(
                0,
                {
                    "cause": "MES 历史记录存在漏站/跳站异常，可能引发下游机台配方或参数不匹配",
                    "confidence": 0.95,
                    "evidence": "; ".join(mes_context["skip_step_anomalies"]),
                },
            )
            checks.insert(0, "优先在 MES 中核查该批次过站完整性并人工评估是否需要 Hold 隔离同批次芯片")

        return {
            "mode": "offline_mock",
            "summary": (
                f"机台 {eqp} 收到 {sf}（告警码：{alarm_code}），确定性规则标记：{flags or ['NORMAL']}。"
                f"已检索命中 {len(matched_cases)} 条历史故障案例。"
            ),
            "top_root_causes": causes[:3],
            "recommended_checks": checks[:4],
            "safety_boundary": (
                "【人机安全边界】AI 仅提供日志初筛与根因排序参考，严禁自动向机台下发 S2F41 远程控机/复机指令；"
                "设备复位与批次放行必须由现场 FDE/工艺工程师人工核验确认。"
            ),
        }
