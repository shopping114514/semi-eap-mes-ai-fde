"""
确定性 HSMS / SECS-II 报文与 EAP 现场日志解析器（绝不依赖大模型做协议校验）。

支持两类真实产线输入：
1. HSMS 十六进制帧：4字节长度头 + 10字节标准报文头（SessionID, SxFy, W-Bit, PType, SType, SystemBytes）+ 可选消息体
2. 文本格式 EAP 日志：包含时间戳、机台号、SxFy、ALCD/ALID 告警码、T3/T6 超时关键字
"""

from __future__ import annotations

import re
from typing import Any
from pydantic import BaseModel, Field


KNOWN_SF_DESCRIPTIONS: dict[str, str] = {
    "S1F1": "Are You There Request（主机在线心跳探测）",
    "S1F2": "On Line Data（机台在线应答）",
    "S1F13": "Establish Communications Request（建立通信请求）",
    "S1F14": "Establish Communications Ack（建立通信确认）",
    "S2F41": "Host Command Send（主机远程指令下发）",
    "S5F1": "Alarm Report Send（机台主动上报设备告警）",
    "S5F2": "Alarm Report Ack（主机确认设备告警）",
    "S6F11": "Event Report Send（机台生产事件上报 CEID）",
    "S6F12": "Event Report Ack（主机确认生产事件）",
    "S9F9": "Transaction Timer Timeout（T3 事务超时通知）",
}

STYPE_MAP: dict[int, str] = {
    0: "Data.msg",
    1: "Select.req",
    2: "Select.rsp",
    5: "Linktest.req",
    6: "Linktest.rsp",
    9: "Separate.req",
}


class ParsedEapMessage(BaseModel):
    input_mode: str = Field(..., description="hsms_hex 或 text_log")
    eqp_id: str | None = None
    stream: int | None = None
    function: int | None = None
    sf_code: str | None = None
    sf_description: str = "未知 SECS-II 指令"
    w_bit: bool | None = None
    session_id: int | None = None
    stype: str | None = None
    system_bytes: str | None = None
    alarm_code: str | None = None
    alarm_text: str | None = None
    direction: str = "UNKNOWN"
    timestamp: str | None = None
    # 确定性红线判定（不交给 AI）
    rule_flags: list[str] = Field(default_factory=list)
    severity: str = "INFO"  # INFO | WARNING | CRITICAL
    is_valid: bool = True
    errors: list[str] = Field(default_factory=list)
    raw_input: str = ""


def _looks_like_hex(text: str) -> bool:
    cleaned = re.sub(r"[\s:-]+", "", text.strip())
    return len(cleaned) >= 8 and len(cleaned) % 2 == 0 and bool(re.fullmatch(r"[0-9a-fA-F]+", cleaned))


def parse_hsms_hex(raw_hex: str, eqp_id: str | None = None) -> ParsedEapMessage:
    """逐字节解析 HSMS 帧（4 字节长度头 + 10 字节 HSMS Header + Body）。"""
    cleaned = re.sub(r"[\s:-]+", "", raw_hex.strip())
    result = ParsedEapMessage(input_mode="hsms_hex", eqp_id=eqp_id, raw_input=raw_hex.strip())

    try:
        data = bytes.fromhex(cleaned)
    except ValueError:
        result.is_valid = False
        result.severity = "CRITICAL"
        result.errors.append("十六进制格式非法，无法解码为字节流")
        result.rule_flags.append("MALFORMED_HEX")
        return result

    if len(data) < 14:
        result.is_valid = False
        result.severity = "CRITICAL"
        result.errors.append(f"HSMS 帧截断：实际仅 {len(data)} 字节，标准最小长度为 14 字节（4字节长度+10字节头）")
        result.rule_flags.append("FRAME_TRUNCATED")
        return result

    declared_len = int.from_bytes(data[0:4], "big")
    actual_payload_len = len(data) - 4
    if declared_len != actual_payload_len:
        result.is_valid = False
        result.severity = "CRITICAL"
        result.errors.append(
            f"长度校验不匹配：4字节长度头声明 {declared_len} 字节，实际载荷为 {actual_payload_len} 字节"
        )
        result.rule_flags.append("LENGTH_MISMATCH")

    header = data[4:14]
    body = data[14:]

    session_id = int.from_bytes(header[0:2], "big")
    w_bit = bool(header[2] & 0x80)
    stream = header[2] & 0x7F
    function = header[3]
    ptype = header[4]
    stype = header[5]
    system_bytes = header[6:10].hex().upper()

    sf_code = f"S{stream}F{function}" if stype == 0 else None
    result.session_id = session_id
    result.w_bit = w_bit
    result.stream = stream
    result.function = function
    result.sf_code = sf_code
    result.stype = STYPE_MAP.get(stype, f"Unknown({stype})")
    result.system_bytes = system_bytes

    if ptype != 0:
        result.rule_flags.append(f"NON_STANDARD_PTYPE_{ptype}")
        result.severity = "WARNING"

    if sf_code:
        result.sf_description = KNOWN_SF_DESCRIPTIONS.get(sf_code, f"SECS-II 自定义指令 {sf_code}")
    else:
        result.sf_description = f"HSMS 控制帧 ({result.stype})"

    # 尝试从 Body 中提取可读 ASCII 文本与告警码（如 ALID=5004）
    if body:
        ascii_text = "".join(chr(b) if 32 <= b <= 126 else " " for b in body).strip()
        ascii_text = re.sub(r"\s+", " ", ascii_text)
        if ascii_text:
            result.alarm_text = ascii_text
            m_alid = re.search(r"(?:ALID|ERR|ALM)[=:\s-]*([A-Z0-9_-]{3,16})", ascii_text, re.IGNORECASE)
            if m_alid:
                result.alarm_code = m_alid.group(1).upper()

    # 确定性业务红线判定
    if sf_code == "S5F1":
        result.direction = "E2H"
        result.rule_flags.append("EQUIPMENT_ALARM_SET")
        result.severity = "CRITICAL"
    elif sf_code == "S9F9":
        result.direction = "E2H"
        result.rule_flags.append("T3_TIMEOUT_DETECTED")
        result.severity = "CRITICAL"
    elif sf_code == "S6F11":
        result.direction = "E2H"
        result.rule_flags.append("PRODUCTION_EVENT_REPORT")

    return result


def parse_eap_text_log(raw_log: str, eqp_id: str | None = None) -> ParsedEapMessage:
    """解析常见封测/晶圆厂文本格式 EAP 日志。"""
    text = raw_log.strip()
    result = ParsedEapMessage(input_mode="text_log", eqp_id=eqp_id, raw_input=text)

    # 提取时间戳
    m_ts = re.search(r"(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?)", text)
    if m_ts:
        result.timestamp = m_ts.group(1)

    # 提取机台号（如 WB-01, DA-02, ATE-03）
    if not result.eqp_id:
        m_eqp = re.search(r"\b((?:WB|DA|ATE|MOLD|PACK|LITHO|EQP)[-_]?\d{2,3})\b", text, re.IGNORECASE)
        if m_eqp:
            result.eqp_id = m_eqp.group(1).upper()

    # 提取方向 H2E / E2H
    m_dir = re.search(r"\b(H2E|E2H|SEND|RECV)\b", text, re.IGNORECASE)
    if m_dir:
        token = m_dir.group(1).upper()
        result.direction = "H2E" if token in {"H2E", "SEND"} else "E2H"

    # 提取 SxFy
    m_sf = re.search(r"\bS(\d{1,2})F(\d{1,2})\b", text, re.IGNORECASE)
    if m_sf:
        result.stream = int(m_sf.group(1))
        result.function = int(m_sf.group(2))
        result.sf_code = f"S{result.stream}F{result.function}"
        result.sf_description = KNOWN_SF_DESCRIPTIONS.get(
            result.sf_code, f"SECS-II 指令 {result.sf_code}"
        )

    # 提取告警码 ALID / ERR
    m_alarm = re.search(r"(?:ALID|ALARM_CODE|ERR_CODE|CODE)[=:\s]+([A-Z0-9_-]{3,20})", text, re.IGNORECASE)
    if m_alarm:
        result.alarm_code = m_alarm.group(1).upper()

    # 提取告警描述文本
    m_msg = re.search(r"(?:ALTX|MSG|REASON|DESC)[=:\s]+([^\n;]+)", text, re.IGNORECASE)
    if m_msg:
        result.alarm_text = m_msg.group(1).strip().strip("'\"")

    # 确定性红线规则判定（超时、告警、联锁、校验失败）
    upper_text = text.upper()
    if "T3 TIMEOUT" in upper_text or "T3_TIMEOUT" in upper_text or result.sf_code == "S9F9":
        result.rule_flags.append("T3_TIMEOUT_DETECTED")
        result.severity = "CRITICAL"
    if "T6 TIMEOUT" in upper_text or "T6_TIMEOUT" in upper_text:
        result.rule_flags.append("T6_CONTROL_TIMEOUT")
        result.severity = "CRITICAL"
    if result.sf_code == "S5F1" or "ALARM" in upper_text or "ALCD=128" in upper_text:
        result.rule_flags.append("EQUIPMENT_ALARM_SET")
        result.severity = "CRITICAL"
    if "INTERLOCK" in upper_text or "HOLD" in upper_text or "STOP" in upper_text:
        result.rule_flags.append("SAFETY_INTERLOCK_TRIGGERED")
        result.severity = "CRITICAL"
    if "TRUNCATED" in upper_text or "CHECKSUM" in upper_text:
        result.rule_flags.append("FRAME_INTEGRITY_ERROR")
        result.is_valid = False
        result.severity = "CRITICAL"

    if not result.sf_code and not result.rule_flags:
        result.severity = "WARNING"
        result.errors.append("未识别到标准 SxFy 报文号或已知告警特征，请确认日志格式")

    return result


def parse_eap_input(raw_input: str, eqp_id: str | None = None) -> ParsedEapMessage:
    """自动路由：判断输入是 HSMS 十六进制帧还是文本 EAP 日志。"""
    if _looks_like_hex(raw_input):
        return parse_hsms_hex(raw_input, eqp_id=eqp_id)
    return parse_eap_text_log(raw_input, eqp_id=eqp_id)
