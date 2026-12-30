"""Unit tests for deterministic HSMS / SECS-II parser."""

from app.eap.parser import parse_eap_input
from app.eap.simulator import SAMPLE_MESSAGES


def test_parse_s5f1_hex_alarm() -> None:
    sample = SAMPLE_MESSAGES[0]
    parsed = parse_eap_input(sample["payload"], eqp_id=sample["eqp_id"])
    assert parsed.input_mode == "hsms_hex"
    assert parsed.is_valid is True
    assert parsed.sf_code == "S5F1"
    assert parsed.alarm_code == "ALM_WB_5004"
    assert "EQUIPMENT_ALARM_SET" in parsed.rule_flags
    assert parsed.severity == "CRITICAL"


def test_parse_t3_timeout_text_log() -> None:
    sample = SAMPLE_MESSAGES[1]
    parsed = parse_eap_input(sample["payload"])
    assert parsed.input_mode == "text_log"
    assert parsed.eqp_id == "ATE-03"
    assert parsed.sf_code == "S2F41"
    assert parsed.alarm_code == "ERR_T3_4500"
    assert "T3_TIMEOUT_DETECTED" in parsed.rule_flags


def test_parse_truncated_frame_flagged() -> None:
    sample = SAMPLE_MESSAGES[4]
    parsed = parse_eap_input(sample["payload"])
    assert parsed.is_valid is False
    assert "LENGTH_MISMATCH" in parsed.rule_flags
    assert parsed.severity == "CRITICAL"
