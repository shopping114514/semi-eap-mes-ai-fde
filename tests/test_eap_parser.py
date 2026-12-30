"""Unit tests for deterministic SEMI E37 (HSMS) & SEMI E5 (SECS-II) parser."""

import pytest
from app.eap.parser import decode_secs_item, encode_secs_item, parse_eap_input
from app.eap.simulator import SAMPLE_MESSAGES


def test_semi_e37_exact_header_byte_layout_and_semi_e5_s5f1_decode() -> None:
    sample = SAMPLE_MESSAGES[0]
    raw_bytes = bytes.fromhex(sample["payload"].replace(" ", ""))
    # 验证真实 SEMI E37 10 字节头偏移（4字节长度后）：
    # Byte 2 = 0x85 (W=1, Stream=5), Byte 3 = 0x01 (Function=1), Byte 4 = 0x00 (PType), Byte 5 = 0x00 (SType=Data.msg)
    assert raw_bytes[6] == 0x85
    assert raw_bytes[7] == 0x01
    assert raw_bytes[8] == 0x00
    assert raw_bytes[9] == 0x00

    parsed = parse_eap_input(sample["payload"], eqp_id=sample["eqp_id"])
    assert parsed.input_mode == "hsms_hex"
    assert parsed.is_valid is True
    assert parsed.sf_code == "S5F1"
    assert parsed.w_bit is True
    assert parsed.stype == "Data.msg"
    assert parsed.alarm_code == "ALM_WB_5004"
    assert parsed.secs_body is not None and parsed.secs_body["format"] == "L"
    assert "ALCD_ALARM_SET_BIT" in parsed.rule_flags
    assert "EQUIPMENT_ALARM_SET" in parsed.rule_flags
    assert parsed.severity == "CRITICAL"


def test_semi_e5_s6f11_ceid_decode() -> None:
    sample = next(s for s in SAMPLE_MESSAGES if s["id"] == "s6f11_event_hex")
    parsed = parse_eap_input(sample["payload"])
    assert parsed.is_valid is True
    assert parsed.sf_code == "S6F11"
    assert parsed.ceid == 4010
    assert "PRODUCTION_EVENT_REPORT" in parsed.rule_flags


def test_semi_e5_item_roundtrip() -> None:
    encoded = encode_secs_item(
        "L",
        [
            encode_secs_item("B", 0x80),
            encode_secs_item("U2", 1024),
            encode_secs_item("A", "OK"),
            encode_secs_item("BOOLEAN", True),
        ],
    )
    decoded, end_pos = decode_secs_item(encoded, 0)
    assert end_pos == len(encoded)
    assert decoded["format"] == "L"
    assert [c["value"] for c in decoded["value"]] == [0x80, 1024, "OK", True]


@pytest.mark.parametrize(
    "log_line,expected_flag",
    [
        ("2026-12-30 14:22:18 EQP=ATE-03 H2E S2F41 T3 TIMEOUT waiting reply", "T3_TIMEOUT_DETECTED"),
        ("2026-12-30 14:25:00 EQP=WB-01 H2E Select.req T6 TIMEOUT", "T6_CONTROL_TIMEOUT"),
    ],
)
def test_timeout_text_logs(log_line: str, expected_flag: str) -> None:
    parsed = parse_eap_input(log_line)
    assert expected_flag in parsed.rule_flags
    assert parsed.severity == "CRITICAL"


def test_parse_truncated_frame_flagged() -> None:
    sample = next(s for s in SAMPLE_MESSAGES if s["id"] == "truncated_frame_hex")
    parsed = parse_eap_input(sample["payload"])
    assert parsed.is_valid is False
    assert "LENGTH_MISMATCH" in parsed.rule_flags
    assert parsed.severity == "CRITICAL"
