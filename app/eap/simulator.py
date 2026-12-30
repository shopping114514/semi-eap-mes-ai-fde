"""典型半导体封测现场 HSMS / SECS-II 报文与异常日志样例（供演示与测试）。"""


def build_hsms_hex(
    stream: int,
    function: int,
    body_text: str = "",
    w_bit: bool = True,
    session_id: int = 1,
    system_bytes: int = 0x00001001,
) -> str:
    """构造标准可解码的 HSMS 十六进制帧。"""
    body = body_text.encode("ascii") if body_text else b""
    header_b2 = (0x80 if w_bit else 0x00) | (stream & 0x7F)
    header = (
        session_id.to_bytes(2, "big")
        + bytes([header_b2, function & 0xFF, 0x00, 0x00])
        + system_bytes.to_bytes(4, "big")
    )
    payload = header + body
    frame = len(payload).to_bytes(4, "big") + payload
    return frame.hex(" ").upper()


SAMPLE_MESSAGES: list[dict[str, str]] = [
    {
        "id": "s5f1_wb01_alarm_hex",
        "title": "焊线机 WB-01 告警 (HSMS 十六进制 S5F1)",
        "eqp_id": "WB-01",
        "die_id": "DIE-2026-00012",
        "payload": build_hsms_hex(
            stream=5,
            function=1,
            body_text="ALID=ALM_WB_5004 Ultrasonic Bond Force Drift Over Limit",
            w_bit=True,
            session_id=1,
            system_bytes=0x0000A102,
        ),
    },
    {
        "id": "t3_timeout_ate03_log",
        "title": "ATE-03 测试机 T3 通信超时日志",
        "eqp_id": "ATE-03",
        "die_id": "DIE-2026-00025",
        "payload": (
            "2026-12-30 14:22:18.412 [EAP-GATEWAY] EQP=ATE-03 DIR=H2E S2F41 W "
            "CMD=PP_SELECT -> ERROR: T3 TIMEOUT (45s) waiting for S2F42 reply; "
            "ALID=ERR_T3_4500 MSG=Tester host response timeout during lot start"
        ),
    },
    {
        "id": "s5f1_da02_vacuum_log",
        "title": "固晶机 DA-02 吸嘴真空度不足告警日志",
        "eqp_id": "DA-02",
        "die_id": "DIE-2026-00008",
        "payload": (
            "2026-12-30 10:05:44.105 [SECS-LOG] EQP=DA-02 E2H S5F1 ALCD=128 "
            "ALID=ALM_DA_2011 ALTX='Collet vacuum pressure below -60kPa, INTERLOCK HOLD'"
        ),
    },
    {
        "id": "s1f1_heartbeat_hex",
        "title": "正常在线心跳探测 (HSMS 十六进制 S1F1)",
        "eqp_id": "WB-01",
        "die_id": "",
        "payload": build_hsms_hex(stream=1, function=1, body_text="", w_bit=True, system_bytes=0x00000001),
    },
    {
        "id": "truncated_frame_hex",
        "title": "畸形截断报文（触发长度红线拦截）",
        "eqp_id": "MOLD-01",
        "die_id": "",
        "payload": "00 00 00 20 00 01 85 01 00 00 00 00 00 09 41 4C",
    },
]
