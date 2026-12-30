"""
确定性 SEMI E37 (HSMS) / SEMI E5 (SECS-II) 报文与 EAP 现场日志解析器（绝不依赖大模型做协议校验）。

标准 SEMI E37 HSMS 帧结构：
  4 字节大端长度头 + 10 字节 HSMS Header + N 字节 SECS-II Body
  - Header Byte 0-1 : Session ID (uint16, big-endian)
  - Header Byte 2   : Bit 7 = W-Bit (1=需回复), Bits 6..0 = Stream
  - Header Byte 3   : Function (uint8)
  - Header Byte 4   : PType (0x00 = SECS-II)
  - Header Byte 5   : SType (0=Data.msg, 1=Select.req, 2=Select.rsp, 5=Linktest.req, 6=Linktest.rsp, 9=Separate.req)
  - Header Byte 6-9 : System Bytes (uint32)

标准 SEMI E5 SECS-II Item 格式字节 = (6-bit FormatCode << 2) | LengthBytesCount(1..3)：
  - 0x00 (oct 00): L (List，长度为子元素个数)
  - 0x08 (oct 10): B (Binary)
  - 0x09 (oct 11): BOOLEAN
  - 0x10 (oct 20): A (ASCII)
  - 0x19/0x1A/0x1C (oct 31/32/34): I1 / I2 / I4
  - 0x29/0x2A/0x2C (oct 51/52/54): U1 / U2 / U4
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
    3: "Deselect.req",
    4: "Deselect.rsp",
    5: "Linktest.req",
    6: "Linktest.rsp",
    9: "Separate.req",
}

# 严格遵循 SEMI E5 6-bit 格式码
SECS_FORMAT_CODES: dict[int, str] = {
    0x00: "L",
    0x08: "B",
    0x09: "BOOLEAN",
    0x10: "A",
    0x19: "I1",
    0x1A: "I2",
    0x1C: "I4",
    0x29: "U1",
    0x2A: "U2",
    0x2C: "U4",
}
SECS_CODE_BY_NAME: dict[str, int] = {v: k for k, v in SECS_FORMAT_CODES.items()}


class SecsDecodeError(ValueError):
    """SECS-II 消息体解码异常（字节越界或格式字节非法）。"""


def encode_secs_item(fmt_name: str, value: Any) -> bytes:
    """按 SEMI E5 标准编码单个 SECS-II Item。"""
    fmt_code = SECS_CODE_BY_NAME[fmt_name]
    if fmt_name == "L":
        items = list(value)
        count = len(items)
        len_bytes = count.to_bytes(1 if count < 256 else 2, "big")
        header = bytes([(fmt_code << 2) | len(len_bytes)]) + len_bytes
        return header + b"".join(items)

    if fmt_name == "B":
        payload = bytes(value) if isinstance(value, (bytes, bytearray, list, tuple)) else bytes([int(value)])
    elif fmt_name == "BOOLEAN":
        payload = bytes([1 if value else 0])
    elif fmt_name == "A":
        payload = str(value).encode("ascii", errors="replace")
    elif fmt_name == "U1":
        payload = int(value).to_bytes(1, "big", signed=False)
    elif fmt_name == "U2":
        payload = int(value).to_bytes(2, "big", signed=False)
    elif fmt_name == "U4":
        payload = int(value).to_bytes(4, "big", signed=False)
    elif fmt_name == "I1":
        payload = int(value).to_bytes(1, "big", signed=True)
    elif fmt_name == "I2":
        payload = int(value).to_bytes(2, "big", signed=True)
    elif fmt_name == "I4":
        payload = int(value).to_bytes(4, "big", signed=True)
    else:
        raise ValueError(f"不支持的 SECS-II 类型: {fmt_name}")

    n = len(payload)
    len_size = 1 if n < 256 else (2 if n < 65536 else 3)
    header = bytes([(fmt_code << 2) | len_size]) + n.to_bytes(len_size, "big")
    return header + payload


def decode_secs_item(buf: bytes, offset: int = 0) -> tuple[dict[str, Any], int]:
    """按 SEMI E5 标准递归解码单个 SECS-II Item，返回 (结构化字典, 新偏移)。"""
    if offset >= len(buf):
        raise SecsDecodeError("SECS-II 字节流意外结束")
    fmt_byte = buf[offset]
    fmt_code = (fmt_byte >> 2) & 0x3F
    len_bytes_cnt = fmt_byte & 0x03
    if len_bytes_cnt not in (1, 2, 3):
        raise SecsDecodeError(f"非法 SECS-II 长度字节数: {len_bytes_cnt}")
    if offset + 1 + len_bytes_cnt > len(buf):
        raise SecsDecodeError("SECS-II 长度字段越界（帧截断）")

    fmt_name = SECS_FORMAT_CODES.get(fmt_code)
    if fmt_name is None:
        raise SecsDecodeError(f"未知 SEMI E5 格式码: 0x{fmt_code:02X}")

    length = int.from_bytes(buf[offset + 1 : offset + 1 + len_bytes_cnt], "big")
    cursor = offset + 1 + len_bytes_cnt

    if fmt_name == "L":
        children = []
        for _ in range(length):
            child, cursor = decode_secs_item(buf, cursor)
            children.append(child)
        return {"format": "L", "value": children}, cursor

    if cursor + length > len(buf):
        raise SecsDecodeError(f"SECS-II {fmt_name} 数据区越界：声明 {length} 字节，剩余 {len(buf) - cursor} 字节")
    raw = buf[cursor : cursor + length]
    cursor += length

    if fmt_name == "A":
        val: Any = raw.decode("ascii", errors="replace")
    elif fmt_name == "B":
        val = list(raw) if len(raw) > 1 else (raw[0] if raw else 0)
    elif fmt_name == "BOOLEAN":
        val = bool(raw[0]) if raw else False
    elif fmt_name in {"U1", "U2", "U4"}:
        val = int.from_bytes(raw, "big", signed=False)
    elif fmt_name in {"I1", "I2", "I4"}:
        val = int.from_bytes(raw, "big", signed=True)
    else:
        val = raw.hex().upper()

    return {"format": fmt_name, "value": val}, cursor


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
    ceid: int | None = None
    secs_body: dict[str, Any] | None = None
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
    """严格按 SEMI E37/E5 逐字节解析 HSMS 帧与 SECS-II 消息体。"""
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

    # 真实 SEMI E37 10 字节头偏移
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

    # 优先按真实 SEMI E5 递归解析 SECS-II Body；若非标准二进制体则降级提取可读 ASCII
    if body:
        try:
            decoded, end_pos = decode_secs_item(body, 0)
            result.secs_body = decoded
            if end_pos != len(body):
                result.rule_flags.append("TRAILING_BYTES_IN_BODY")
            # S5F1 标准结构：<L[3] <B ALCD> <U4 ALID> <A ALTX>>
            if sf_code == "S5F1" and decoded.get("format") == "L" and len(decoded["value"]) >= 3:
                alcd = decoded["value"][0]["value"]
                alid = decoded["value"][1]["value"]
                altx = str(decoded["value"][2]["value"])
                result.alarm_text = altx
                m_code = re.search(r"(ALM_[A-Z0-9_]+|ERR_[A-Z0-9_]+)", altx, re.IGNORECASE)
                result.alarm_code = m_code.group(1).upper() if m_code else f"ALID_{alid}"
                if isinstance(alcd, int) and (alcd & 0x80):
                    result.rule_flags.append("ALCD_ALARM_SET_BIT")
            # S6F11 标准结构：<L[3] <U4 DATAID> <U4 CEID> <L Reports>>
            elif sf_code == "S6F11" and decoded.get("format") == "L" and len(decoded["value"]) >= 2:
                ceid_val = decoded["value"][1]["value"]
                if isinstance(ceid_val, int):
                    result.ceid = ceid_val
        except SecsDecodeError as exc:
            # 若长度本身已经截断，标记 SECS 体截断；否则降级做 ASCII 提取兼容自定义测试体
            if not result.is_valid:
                result.errors.append(f"SECS-II Body 解码失败: {exc}")
                result.rule_flags.append("SECS_BODY_TRUNCATED")
            else:
                ascii_text = re.sub(r"\s+", " ", "".join(chr(b) if 32 <= b <= 126 else " " for b in body)).strip()
                if ascii_text:
                    result.alarm_text = ascii_text
                    m_alid = re.search(r"(?:ALID|ERR|ALM)[=:\s-]*([A-Z0-9_-]{3,20})", ascii_text, re.IGNORECASE)
                    if m_alid:
                        result.alarm_code = m_alid.group(1).upper()

    # 确定性业务红线判定
    if sf_code == "S5F1":
        result.direction = "E2H"
        if "EQUIPMENT_ALARM_SET" not in result.rule_flags:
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

    m_ts = re.search(r"(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?)", text)
    if m_ts:
        result.timestamp = m_ts.group(1)

    if not result.eqp_id:
        m_eqp = re.search(r"\b((?:WB|DA|ATE|MOLD|PACK|LITHO|EQP)[-_]?\d{2,3})\b", text, re.IGNORECASE)
        if m_eqp:
            result.eqp_id = m_eqp.group(1).upper()

    m_dir = re.search(r"\b(H2E|E2H|SEND|RECV)\b", text, re.IGNORECASE)
    if m_dir:
        token = m_dir.group(1).upper()
        result.direction = "H2E" if token in {"H2E", "SEND"} else "E2H"

    m_sf = re.search(r"\bS(\d{1,2})F(\d{1,2})\b", text, re.IGNORECASE)
    if m_sf:
        result.stream = int(m_sf.group(1))
        result.function = int(m_sf.group(2))
        result.sf_code = f"S{result.stream}F{result.function}"
        result.sf_description = KNOWN_SF_DESCRIPTIONS.get(
            result.sf_code, f"SECS-II 指令 {result.sf_code}"
        )

    m_alarm = re.search(r"(?:ALID|ALARM_CODE|ERR_CODE|CODE)[=:\s]+([A-Z0-9_-]{3,20})", text, re.IGNORECASE)
    if m_alarm:
        result.alarm_code = m_alarm.group(1).upper()

    m_msg = re.search(r"(?:ALTX|MSG|REASON|DESC)[=:\s]+([^\n;]+)", text, re.IGNORECASE)
    if m_msg:
        result.alarm_text = m_msg.group(1).strip().strip("'\"")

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
