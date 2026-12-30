"""HSMS / SECS-II 报文与 EAP 文本日志解析器（100% 确定性规则，不含任何 AI 判断）。

HSMS 帧结构：4 字节长度头 + 10 字节报文头 + N 字节 SECS-II 消息体
  - Header Byte 0-1：Session ID
  - Header Byte 2：高 4 位 PType，低 4 位 SType
  - Header Byte 3：高 7 位 Stream，最低 1 位 W（是否需要回复）
  - Header Byte 4-5：Function（大端）
  - Header Byte 6-9：System Bytes（大端）

确定性规则引擎（RULE_ENGINE_VERSION）负责格式校验、字节长度、T3/T6 超时、
S5F1 告警置位与截断帧判定，输出可直接用于 MES 与 AI 初筛的结构化结果。
"""

from __future__ import annotations

import re
from typing import Any

RULE_ENGINE_VERSION = "1.0.0"

# SECS-II 格式码（item header 高 6 位）
SECS_FORMAT_NAMES = {
    0x00: "L",      # List
    0x01: "B",      # Binary
    0x02: "BOOLEAN",
    0x03: "A",      # ASCII
    0x04: "J",      # JIS8
    0x05: "U1",
    0x06: "U2",
    0x07: "U4",
    0x08: "U8",
    0x09: "I1",
    0x0A: "I2",
    0x0B: "I4",
    0x0C: "I8",
    0x0D: "F4",
    0x0E: "F8",
}
FORMAT_CODE_BY_NAME = {name: code for code, name in SECS_FORMAT_NAMES.items()}

PTYPE_NAMES = {
    0x0: "SECS-II",
    0x1: "HSMS Single Session",
    0x2: "HSMS Multiple Session",
}
STYPE_NAMES = {
    0x0: "Select Request",
    0x1: "Data Message",
    0x2: "Select Response",
    0x3: "Deselect Request",
    0x4: "Deselect Response",
    0x5: "Linktest Request",
    0x6: "Linktest Response",
    0x7: "Separate Request",
}

# 常见 S/F 码的确定性语义字典
SF_MEANINGS = {
    "S1F1": "Are You There（在线心跳请求）",
    "S1F2": "On Line Data（在线心跳回复）",
    "S1F3": "Selected Equipment Status Request",
    "S1F4": "Selected Equipment Status Data",
    "S2F13": "Equipment Constant Request",
    "S2F14": "Equipment Constant Data",
    "S2F17": "Date and Time Request",
    "S2F18": "Date and Time Data",
    "S2F33": "Define Report",
    "S2F35": "Link Event Report",
    "S2F37": "Enable / Disable Event Report",
    "S5F1": "Alarm Report Send（设备告警上报）",
    "S5F2": "Alarm Report Acknowledge（告警确认）",
    "S5F3": "Enable / Disable Alarm",
    "S5F4": "Enable / Disable Alarm Acknowledge",
    "S6F11": "Event Report Send（生产事件上报）",
    "S6F12": "Event Report Acknowledge（事件确认）",
    "S7F1": "Process Program Load Inquire",
    "S7F3": "Process Program Send",
    "S7F5": "Process Program Request",
    "S7F6": "Process Program Data",
}

RE_TIMESTAMP = re.compile(r"(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
RE_EQP = re.compile(
    r"(?:\[(?P<bracket>[A-Za-z]{2,4}-\d{2})\])"
    r"|(?:eqp(?:_id)?\s*[=:]\s*(?P<assign>[A-Za-z]{2,4}-\d{2}))"
    r"|(?P<plain>\b(?:DA|WB|MD|ATE|PK)-\d{2}\b)",
    re.IGNORECASE,
)
RE_SF = re.compile(r"\bS(?P<stream>\d{1,3})\s*F(?P<function>\d{1,3})\b", re.IGNORECASE)
RE_ALCD = re.compile(r"\bALCD\s*[=:]\s*(?P<alcd>\d+)", re.IGNORECASE)
RE_ALID = re.compile(r"\bALID\s*[=:]\s*(?P<alid>\d+)", re.IGNORECASE)
RE_ALARM_CODE = re.compile(r"\bALARM_CODE\s*[=:]\s*(?P<code>[A-Za-z0-9_-]+)", re.IGNORECASE)
RE_ALTX = re.compile(r"\bALTX\s*[=:]\s*\"?(?P<text>[^\"\r\n]+)\"?", re.IGNORECASE)
RE_TIMEOUT = re.compile(r"\b(T[36])\s*[-_ ]?\s*Timeout\b", re.IGNORECASE)
RE_TRUNCATED = re.compile(
    r"\b(TRUNCATED|INCOMPLETE\s+FRAME|LENGTH\s+MISMATCH|FRAME\s+TOO\s+SHORT)\b",
    re.IGNORECASE,
)
RE_HEX_CLEAN = re.compile(r"[\s\-_:]|0x")


class SecsDecodeError(ValueError):
    """SECS-II 消息体解码失败（字节越界或长度字段损坏）。"""


def encode_secs_item(fmt_code: int, value: Any) -> bytes:
    """将单个 SECS-II 数据项编码为字节串（List 的子项需预先编码为 bytes）。"""
    if fmt_code == 0x00:  # List
        payload = b"".join(value)
    elif fmt_code == 0x01:  # Binary
        payload = bytes(value)
    elif fmt_code == 0x02:  # Boolean
        payload = bytes([1 if value else 0])
    elif fmt_code in (0x03, 0x04):  # ASCII / JIS8
        payload = str(value).encode("ascii", errors="replace")
    elif fmt_code in (0x05, 0x06, 0x07, 0x08):  # U1 / U2 / U4 / U8
        size = 1 << (fmt_code - 0x05)
        payload = int(value).to_bytes(size, "big")
    elif fmt_code in (0x09, 0x0A, 0x0B, 0x0C):  # I1 / I2 / I4 / I8
        size = 1 << (fmt_code - 0x09)
        payload = int(value).to_bytes(size, "big", signed=True)
    elif fmt_code in (0x0D, 0x0E):  # F4 / F8
        import struct

        payload = struct.pack(">f" if fmt_code == 0x0D else ">d", float(value))
    else:
        raise ValueError(f"不支持的 SECS-II 格式码: {fmt_code}")

    size = len(payload)
    if size <= 0xFF:
        header = bytes([(fmt_code << 2) | 1, size])
    elif size <= 0xFFFF:
        header = bytes([(fmt_code << 2) | 2, (size >> 8) & 0xFF, size & 0xFF])
    else:
        header = bytes([(fmt_code << 2) | 3, (size >> 16) & 0xFF, (size >> 8) & 0xFF, size & 0xFF])
    return header + payload


def decode_secs_item(buf: bytes, offset: int = 0) -> tuple[Any, int]:
    """从 buf[offset:] 解码一个 SECS-II 数据项，返回 (Python 值, 结束偏移)。"""
    if offset + 2 > len(buf):
        raise SecsDecodeError("SECS-II 数据项头部不足 2 字节")
    first = buf[offset]
    fmt_code = first >> 2
    length_bytes = first & 0x03
    if length_bytes not in (1, 2, 3) or fmt_code not in SECS_FORMAT_NAMES:
        raise SecsDecodeError(f"非法 SECS-II 头部字节: 0x{first:02X}")
    head_len = 1 + length_bytes
    if offset + head_len > len(buf):
        raise SecsDecodeError("SECS-II 长度字段被截断")
    data_len = int.from_bytes(buf[offset + 1 : offset + head_len], "big")
    start = offset + head_len
    end = start + data_len
    if end > len(buf):
        raise SecsDecodeError(f"SECS-II 数据项长度 {data_len} 超出剩余字节 {len(buf) - start}")

    payload = buf[start:end]
    if fmt_code == 0x00:  # List：递归解析所有子项
        children: list[Any] = []
        cursor = start
        while cursor < end:
            child, cursor = decode_secs_item(buf, cursor)
            children.append(child)
        return {"secs_type": "L", "value": children}, end
    if fmt_code in (0x03, 0x04):
        return {"secs_type": SECS_FORMAT_NAMES[fmt_code], "value": payload.decode("ascii", errors="replace")}, end
    if fmt_code in (0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C):
        signed = fmt_code >= 0x09
        size = 1 << ((fmt_code - 0x05) % 4)
        if len(payload) != size:
            raise SecsDecodeError(f"整数项 {SECS_FORMAT_NAMES[fmt_code]} 字节长度应为 {size}")
        return {"secs_type": SECS_FORMAT_NAMES[fmt_code], "value": int.from_bytes(payload, "big", signed=signed)}, end
    if fmt_code == 0x02:
        return {"secs_type": "BOOLEAN", "value": bool(payload and payload[0])}, end
    return {"secs_type": SECS_FORMAT_NAMES[fmt_code], "value": payload.hex().upper()}, end


def _secs_value_to_plain(item: Any) -> Any:
    """把 SECS-II 解码结果转为便于 JSON 序列化的普通 Python 值。"""
    if isinstance(item, dict) and "secs_type" in item:
        if item["secs_type"] == "L":
            return [_secs_value_to_plain(child) for child in item["value"]]
        return item["value"]
    return item


def encode_hsms_frame(
    stream: int,
    function: int,
    *,
    session_id: int = 1,
    system_bytes: int = 0x00000001,
    w_bit: int = 1,
    ptype: int = 0x0,
    stype: int = 0x1,
    body: bytes = b"",
) -> str:
    """构造标准 HSMS 数据帧，返回大写十六进制字符串。"""
    length = 10 + len(body)
    header = (
        session_id.to_bytes(2, "big")
        + bytes([((ptype & 0x0F) << 4) | (stype & 0x0F), ((stream & 0x7F) << 1) | (w_bit & 1)])
        + function.to_bytes(2, "big")
        + (system_bytes & 0xFFFFFFFF).to_bytes(4, "big")
    )
    return (length.to_bytes(4, "big") + header + body).hex().upper()


def normalize_hex(raw: str) -> str:
    """清洗十六进制输入中的空白、分隔符与 0x 前缀。"""
    return RE_HEX_CLEAN.sub("", raw).upper()


def looks_like_hex(raw: str) -> bool:
    """判断输入是否为十六进制报文（而非文本日志）。"""
    cleaned = normalize_hex(raw)
    return len(cleaned) >= 8 and len(cleaned) % 2 == 0 and bool(re.fullmatch(r"[0-9A-F]+", cleaned))


def _alarm_code_from(alid: int | None, eqp_id: str | None, explicit: str | None = None) -> str | None:
    """按确定性规则生成告警码：机台前缀-ALM-ALID（如 ATE-ALM-203）。"""
    if explicit:
        return explicit.upper()
    if alid is None:
        return None
    prefix = eqp_id.split("-")[0].upper() if eqp_id and "-" in eqp_id else "EQP"
    return f"{prefix}-ALM-{alid:03d}"


def _empty_result(raw: str) -> dict[str, Any]:
    return {
        "rule_engine_version": RULE_ENGINE_VERSION,
        "format": "UNKNOWN",
        "raw_excerpt": raw[:240],
        "is_valid": False,
        "stream": None,
        "function": None,
        "sf_code": None,
        "meaning": None,
        "direction": None,
        "status": "UNKNOWN",
        "is_timeout": False,
        "timeout_type": None,
        "is_truncated": False,
        "alarm_code": None,
        "alcd": None,
        "alid": None,
        "al_text": None,
        "ceid": None,
        "event_name": None,
        "event_lot_id": None,
        "eqp_id": None,
        "timestamp": None,
        "session_id": None,
        "ptype": None,
        "ptype_name": None,
        "stype": None,
        "stype_name": None,
        "system_bytes": None,
        "w_bit": None,
        "body": None,
        "rule_tags": [],
        "issues": [],
        "lines": [],
    }


def apply_deterministic_rules(parsed: dict[str, Any]) -> dict[str, Any]:
    """执行 5 条确定性规则，补全标签与判定结论（绝不调用 AI）。"""
    tags: list[str] = parsed.get("rule_tags", [])
    issues: list[str] = parsed.get("issues", [])
    sf_code = parsed.get("sf_code")
    stream = parsed.get("stream")
    function = parsed.get("function")

    # R01：HSMS 帧长度与截断校验
    if parsed.get("is_truncated"):
        if "TRUNCATED_FRAME" not in tags:
            tags.append("TRUNCATED_FRAME")
        parsed["status"] = "TRUNCATED"
        parsed["is_valid"] = False

    # R02：S/F 码合法性与指令语义
    if stream is not None and function is not None:
        if not (0 <= stream <= 127 and 0 <= function <= 255):
            tags.append("INVALID_SF_CODE")
            issues.append(f"非法 S/F 码: S{stream}F{function} 超出 HSMS 头字段范围")
            parsed["is_valid"] = False
        else:
            parsed["meaning"] = SF_MEANINGS.get(sf_code or "", f"Stream {stream} Function {function}（未登记指令）")
            tags.append(f"SF_{sf_code}")

    # R03：T3 / T6 超时判定
    if parsed.get("is_timeout"):
        timeout_type = parsed.get("timeout_type") or "T3"
        tag = f"{timeout_type.upper()}_TIMEOUT"
        if tag not in tags:
            tags.append(tag)
        tags.append("HSMS_REPLY_TIMEOUT" if timeout_type.upper() == "T3" else "HSMS_TRANSMIT_TIMEOUT")
        parsed["status"] = tag
        parsed["is_valid"] = False
        issues.append(f"确定性判定：{timeout_type.upper()} 超时，链路未按协议在规定时间内完成应答")

    # R04：S5F1 告警置位判定（超时/截断属于更硬的红线，优先级更高）
    if stream == 5 and function == 1:
        if "S5F1_ALARM_SET" not in tags:
            tags.append("S5F1_ALARM_SET")
        if not parsed.get("is_timeout") and not parsed.get("is_truncated"):
            parsed["status"] = "ALARM"
        if parsed.get("alarm_code"):
            tags.append("ALARM_CODE_IDENTIFIED")
        else:
            issues.append("S5F1 告警报文缺少 ALCD/ALID，无法确定具体告警码")

    # R05：心跳与事件上报标记
    if sf_code == "S1F1":
        tags.append("HEARTBEAT_REQUEST")
    elif sf_code == "S1F2":
        tags.append("HEARTBEAT_REPLY")
    elif sf_code == "S6F11":
        tags.append("EVENT_REPORT")

    parsed["rule_tags"] = list(dict.fromkeys(tags))
    parsed["issues"] = list(dict.fromkeys(issues))
    return parsed


def parse_hsms_hex(raw: str, eqp_id: str | None = None) -> dict[str, Any]:
    """解析 HSMS 十六进制数据帧（4 字节长度 + 10 字节头 + SECS-II 体）。"""
    result = _empty_result(raw)
    result["format"] = "HSMS_HEX"
    result["eqp_id"] = eqp_id
    cleaned = normalize_hex(raw)

    if not re.fullmatch(r"[0-9A-F]*", cleaned) or len(cleaned) % 2 != 0:
        result["issues"].append("十六进制报文包含非法字符或字节数为奇数")
        result["rule_tags"].append("MALFORMED_HEX")
        result["status"] = "MALFORMED"
        return apply_deterministic_rules(result)

    data = bytes.fromhex(cleaned)
    # R01：帧长度至少 14 字节（4 字节长度字段 + 10 字节头）
    if len(data) < 14:
        result["is_truncated"] = True
        result["issues"].append(f"HSMS 报文仅 {len(data)} 字节，不足最小 14 字节头部长度")
        return apply_deterministic_rules(result)

    declared_body_len = int.from_bytes(data[0:4], "big")
    declared_total = 4 + declared_body_len
    if declared_body_len < 10:
        result["is_truncated"] = True
        result["issues"].append(f"长度字段声明 {declared_body_len} 字节，小于 10 字节固定报文头")
        return apply_deterministic_rules(result)
    if declared_total > len(data):
        result["is_truncated"] = True
        result["issues"].append(f"长度字段声明总长 {declared_total} 字节，实际仅收到 {len(data)} 字节（截断帧）")
        return apply_deterministic_rules(result)
    if declared_total < len(data):
        result["is_valid"] = False
        result["rule_tags"].append("LENGTH_MISMATCH")
        result["issues"].append(f"长度字段声明总长 {declared_total} 字节，实际收到 {len(data)} 字节（长度不匹配）")
        return apply_deterministic_rules(result)

    session_id = int.from_bytes(data[4:6], "big")
    ptype = (data[6] >> 4) & 0x0F
    stype = data[6] & 0x0F
    stream = (data[7] >> 1) & 0x7F
    w_bit = data[7] & 0x01
    function = int.from_bytes(data[8:10], "big")
    system_bytes = int.from_bytes(data[10:14], "big")
    body = data[14:]

    result.update(
        {
            "is_valid": True,
            "session_id": session_id,
            "ptype": ptype,
            "ptype_name": PTYPE_NAMES.get(ptype, f"PType {ptype}"),
            "stype": stype,
            "stype_name": STYPE_NAMES.get(stype, f"SType {stype}"),
            "stream": stream,
            "function": function,
            "sf_code": f"S{stream}F{function}",
            "w_bit": w_bit,
            "system_bytes": f"0x{system_bytes:08X}",
            "status": "OK",
            "direction": "EQP->EAP" if (stream in (5, 6) and function % 2 == 1) else "EAP->EQP",
            "body": None,
        }
    )

    # R05：SECS-II 消息体解码（真实 SECS-II item header 编解码）
    if body:
        try:
            item, end_offset = decode_secs_item(body)
            if end_offset != len(body):
                result["is_truncated"] = True
                result["issues"].append("SECS-II 消息体存在未解析的尾部字节")
            result["body"] = _secs_value_to_plain(item)
        except SecsDecodeError as exc:
            result["is_truncated"] = True
            result["issues"].append(f"SECS-II 消息体截断: {exc}")
            return apply_deterministic_rules(result)

    # 从 S5F1 的标准 L[3]{ALCD(U1), ALID(U2), ALTX(A)} 提取告警信息
    if stream == 5 and function == 1 and isinstance(result["body"], list):
        body_items = result["body"]
        if len(body_items) >= 2:
            result["alcd"] = body_items[0] if isinstance(body_items[0], int) else None
            result["alid"] = body_items[1] if isinstance(body_items[1], int) else None
        if len(body_items) >= 3 and isinstance(body_items[2], str):
            result["al_text"] = body_items[2]
        result["alarm_code"] = _alarm_code_from(result["alid"], eqp_id)

    # 从 S6F11 的 L[3]{CEID(U2), EVENT_NAME(A), LOT_ID(A)} 提取事件信息
    if stream == 6 and function == 11 and isinstance(result["body"], list):
        items = result["body"]
        if len(items) >= 1 and isinstance(items[0], int):
            result["ceid"] = items[0]
        if len(items) >= 2 and isinstance(items[1], str):
            result["event_name"] = items[1]
        if len(items) >= 3 and isinstance(items[2], str):
            result["event_lot_id"] = items[2]

    return apply_deterministic_rules(result)


def _parse_log_line(line: str) -> dict[str, Any]:
    """解析单行 EAP 文本日志，提取时间戳、机台、S/F、ALCD/ALID、超时与截断标记。"""
    result = _empty_result(line)
    result["format"] = "EAP_TEXT"
    result["is_valid"] = True

    ts_match = RE_TIMESTAMP.search(line)
    if ts_match:
        result["timestamp"] = ts_match.group("ts").replace("T", " ")

    eqp_match = RE_EQP.search(line)
    if eqp_match:
        result["eqp_id"] = (eqp_match.group("bracket") or eqp_match.group("assign") or eqp_match.group("plain")).upper()

    sf_match = RE_SF.search(line)
    if sf_match:
        result["stream"] = int(sf_match.group("stream"))
        result["function"] = int(sf_match.group("function"))
        result["sf_code"] = f"S{result['stream']}F{result['function']}"
    else:
        result["sf_code"] = None

    alcd_match = RE_ALCD.search(line)
    alid_match = RE_ALID.search(line)
    code_match = RE_ALARM_CODE.search(line)
    altx_match = RE_ALTX.search(line)
    if alcd_match:
        result["alcd"] = int(alcd_match.group("alcd"))
    if alid_match:
        result["alid"] = int(alid_match.group("alid"))
    if altx_match:
        result["al_text"] = altx_match.group("text").strip()

    timeout_match = RE_TIMEOUT.search(line)
    if timeout_match:
        result["is_timeout"] = True
        result["timeout_type"] = timeout_match.group(1).upper()
        result["status"] = "TIMEOUT"
        result["issues"].append(f"日志命中 {result['timeout_type']} 超时关键字")

    if RE_TRUNCATED.search(line):
        result["is_truncated"] = True
        result["issues"].append("日志显式标记报文长度截断/长度不匹配")

    result["alarm_code"] = _alarm_code_from(
        result["alid"],
        result["eqp_id"],
        code_match.group("code") if code_match else None,
    )
    if not result["alarm_code"] and result["is_timeout"]:
        result["alarm_code"] = f"COMM-{result['timeout_type']}-TIMEOUT"

    if "EQP->EAP" in line.upper():
        result["direction"] = "EQP->EAP"
    elif "EAP->EQP" in line.upper():
        result["direction"] = "EAP->EQP"
    elif result["stream"] in (5, 6):
        result["direction"] = "EQP->EAP"
    elif result["stream"] == 1 and result["function"] == 1:
        result["direction"] = "EAP->EQP"

    result["status"] = result["status"] if result["status"] != "UNKNOWN" else "OK"
    return apply_deterministic_rules(result)


def parse_eap_log(raw: str) -> dict[str, Any]:
    """解析 EAP 文本日志（支持多行），聚合确定性规则标签与超时/告警结论。"""
    lines = [_parse_log_line(line) for line in raw.splitlines() if line.strip()]
    if not lines:
        result = _empty_result(raw)
        result["format"] = "EAP_TEXT"
        result["issues"].append("输入日志为空")
        return result

    # 主结果取第一条含 S/F、告警或超时信息的日志行
    primary = next(
        (line for line in lines if line["sf_code"] or line["is_timeout"] or line["alarm_code"]),
        lines[0],
    )
    aggregated = dict(primary)
    aggregated["lines"] = lines
    aggregated["rule_tags"] = list(dict.fromkeys(tag for line in lines for tag in line["rule_tags"]))
    aggregated["issues"] = list(dict.fromkeys(issue for line in lines for issue in line["issues"]))
    aggregated["is_timeout"] = any(line["is_timeout"] for line in lines)
    aggregated["is_truncated"] = any(line["is_truncated"] for line in lines)
    aggregated["alarm_codes"] = list(dict.fromkeys(line["alarm_code"] for line in lines if line["alarm_code"]))
    if aggregated["is_timeout"] and not aggregated["timeout_type"]:
        aggregated["timeout_type"] = next((line["timeout_type"] for line in lines if line["is_timeout"]), None)
    if aggregated["is_truncated"]:
        aggregated["status"] = "TRUNCATED"
        aggregated["is_valid"] = False
    elif aggregated["is_timeout"]:
        aggregated["status"] = f"{aggregated['timeout_type']}_TIMEOUT"
        aggregated["is_valid"] = False
    return apply_deterministic_rules(aggregated)


def parse_message(raw: str, eqp_id: str | None = None) -> dict[str, Any]:
    """统一入口：自动识别 HSMS 十六进制报文或 EAP 文本日志并执行确定性规则。"""
    if not raw or not raw.strip():
        result = _empty_result(raw or "")
        result["issues"].append("输入为空，请提供 HSMS 十六进制报文或 EAP 文本日志")
        return result
    if looks_like_hex(raw):
        result = parse_hsms_hex(raw, eqp_id=eqp_id)
        # 兼容十六进制串中夹带 T3 Timeout 说明的情况
        if re.search(r"T[36]\s*Timeout", raw, re.IGNORECASE):
            result["is_timeout"] = True
            result["timeout_type"] = "T3" if re.search(r"T3\s*Timeout", raw, re.IGNORECASE) else "T6"
        return apply_deterministic_rules(result)
    return parse_eap_log(raw)
