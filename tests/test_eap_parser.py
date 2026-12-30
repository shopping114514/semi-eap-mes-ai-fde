"""Milestone 2：EAP HSMS / SECS-II 解析器与模拟器确定性单测。"""

from __future__ import annotations

import pytest

from app.eap.parser import (
    RULE_ENGINE_VERSION,
    decode_secs_item,
    encode_hsms_frame,
    encode_secs_item,
    parse_eap_log,
    parse_hsms_hex,
    parse_message,
)
from app.eap.simulator import (
    SAMPLE_MESSAGES,
    S5F1_ALARM,
    S6F11_EVENT,
    T3_TIMEOUT_LOG,
    TRUNCATED_FRAME,
    build_text_alarm_log,
    get_sample_by_id,
)


def test_hsms_header_fields_and_heartbeat():
    """S1F1 心跳帧：10 字节报文头逐字段解析正确。"""
    raw = encode_hsms_frame(1, 1, session_id=0x0012, system_bytes=0x00001001, w_bit=1)
    result = parse_hsms_hex(raw)
    assert result["is_valid"] is True
    assert result["format"] == "HSMS_HEX"
    assert result["session_id"] == 0x0012
    assert result["ptype"] == 0
    assert result["stype"] == 1
    assert result["stream"] == 1
    assert result["function"] == 1
    assert result["sf_code"] == "S1F1"
    assert result["w_bit"] == 1
    assert result["system_bytes"] == "0x00001001"
    assert "Are You There" in result["meaning"]
    assert "HEARTBEAT_REQUEST" in result["rule_tags"]
    assert result["rule_engine_version"] == RULE_ENGINE_VERSION


def test_secs2_item_roundtrip_and_s5f1_alarm():
    """S5F1 告警：真实 SECS-II 体编解码往返 + ALCD/ALID/告警码确定性提取。"""
    result = parse_hsms_hex(S5F1_ALARM, eqp_id="ATE-03")
    assert result["is_valid"] is True
    assert result["sf_code"] == "S5F1"
    assert result["status"] == "ALARM"
    assert result["alcd"] == 81
    assert result["alid"] == 203
    assert result["al_text"] == "Probe Card Contact Fail"
    assert result["alarm_code"] == "ATE-ALM-203"
    assert result["body"] == [81, 203, "Probe Card Contact Fail"]
    assert "S5F1_ALARM_SET" in result["rule_tags"]
    assert "ALARM_CODE_IDENTIFIED" in result["rule_tags"]

    item = encode_secs_item(0x00, [encode_secs_item(0x06, 501), encode_secs_item(0x03, "LOT_START")])
    decoded, end = decode_secs_item(item)
    assert end == len(item)
    assert decoded == {"secs_type": "L", "value": [
        {"secs_type": "U2", "value": 501}, {"secs_type": "A", "value": "LOT_START"}
    ]}


def test_s6f11_event_report():
    """S6F11 事件上报：CEID 与事件名解析正确。"""
    result = parse_hsms_hex(S6F11_EVENT, eqp_id="WB-01")
    assert result["sf_code"] == "S6F11"
    assert result["status"] == "OK"
    assert result["body"] == [501, "LOT_START", "LOT-2026-001"]
    assert "EVENT_REPORT" in result["rule_tags"]


@pytest.mark.parametrize(
    "timeout_type,expected_tag",
    [("T3", "T3_TIMEOUT"), ("T6", "T6_TIMEOUT")],
)
def test_timeout_deterministic_rules(timeout_type: str, expected_tag: str):
    """T3 / T6 超时判定完全由确定性规则完成。"""
    log = f"2026-12-30 09:30:12 [WB-01] {timeout_type} Timeout waiting for reply (S1F1)"
    result = parse_eap_log(log)
    assert result["is_timeout"] is True
    assert result["timeout_type"] == timeout_type
    assert result["status"] == f"{timeout_type}_TIMEOUT"
    assert result["is_valid"] is False
    assert expected_tag in result["rule_tags"]
    assert result["alarm_code"] == f"COMM-{timeout_type}-TIMEOUT"


def test_text_log_alarm_parsing():
    """文本格式 EAP 日志：时间戳、机台、S/F、ALCD/ALID 与告警码提取。"""
    log = build_text_alarm_log("DA-02", alid=105, al_text="Die Attach Vacuum Low")
    result = parse_message(log)
    assert result["format"] == "EAP_TEXT"
    assert result["timestamp"] == "2026-12-30 09:32:08"
    assert result["eqp_id"] == "DA-02"
    assert result["sf_code"] == "S5F1"
    assert result["alcd"] == 81
    assert result["alid"] == 105
    assert result["alarm_code"] == "DA-ALM-105"
    assert result["al_text"] == "Die Attach Vacuum Low"
    assert "S5F1_ALARM_SET" in result["rule_tags"]


def test_truncated_frame_detection():
    """长度不足与长度字段不匹配均被判定为截断异常。"""
    short = parse_hsms_hex("0000001E0001")
    assert short["is_truncated"] is True
    assert short["is_valid"] is False
    assert "TRUNCATED_FRAME" in short["rule_tags"]

    truncated = parse_message(TRUNCATED_FRAME)
    assert truncated["is_truncated"] is True
    assert truncated["status"] == "TRUNCATED"
    assert "TRUNCATED_FRAME" in truncated["rule_tags"]
    assert len(truncated["issues"]) >= 1

    # 长度字段声明与真实字节数不匹配（尾部多出字节）
    extra = S5F1_ALARM + "AABB"
    mismatch = parse_hsms_hex(extra)
    assert mismatch["is_valid"] is False
    assert "LENGTH_MISMATCH" in mismatch["rule_tags"]


def test_secs_body_truncation_detection():
    """HSMS 总长一致但 SECS-II 体被截断时也必须拦截。"""
    body = encode_secs_item(0x00, [encode_secs_item(0x05, 81), encode_secs_item(0x06, 203)])
    frame = encode_hsms_frame(5, 1, body=body[:-2])
    result = parse_hsms_hex(frame)
    assert result["is_truncated"] is True
    assert result["is_valid"] is False


def test_all_five_simulator_samples():
    """5 个典型现场报文样例均可被确定性规则正确解析。"""
    assert len(SAMPLE_MESSAGES) == 5
    assert get_sample_by_id("S5F1_ALARM") is not None
    assert get_sample_by_id("NOT_EXIST") is None
    for sample in SAMPLE_MESSAGES:
        result = parse_message(sample["raw"], eqp_id=sample["eqp_id"])
        for key, expected in sample["expected"].items():
            assert result[key] == expected, f"{sample['id']} 字段 {key} 与预期不符"
    assert "T3_TIMEOUT" in parse_message(T3_TIMEOUT_LOG)["rule_tags"]
