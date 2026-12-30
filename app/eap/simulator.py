"""典型半导体封测现场 SEMI E37/E5 标准 HSMS / SECS-II 报文与异常日志样例。"""

from app.eap.parser import encode_secs_item


def build_hsms_hex(
    stream: int,
    function: int,
    body_bytes: bytes = b"",
    w_bit: bool = True,
    session_id: int = 1,
    system_bytes: int = 0x00001001,
) -> str:
    """按真实 SEMI E37 标准构造 HSMS 十六进制帧（4字节长度 + 10字节头 + SECS-II Body）。"""
    header_b2 = (0x80 if w_bit else 0x00) | (stream & 0x7F)
    header = (
        session_id.to_bytes(2, "big")
        + bytes([header_b2, function & 0xFF, 0x00, 0x00])
        + system_bytes.to_bytes(4, "big")
    )
    payload = header + body_bytes
    frame = len(payload).to_bytes(4, "big") + payload
    return frame.hex(" ").upper()


# 按真实 SEMI E5 构造 S5F1 告警体：<L[3] <B 128> <U4 5004> <A 'ALM_WB_5004 Ultrasonic Bond Force Drift'>>
S5F1_WB01_BODY = encode_secs_item(
    "L",
    [
        encode_secs_item("B", 0x80),  # ALCD=128 (Alarm Set)
        encode_secs_item("U4", 5004),  # ALID=5004
        encode_secs_item("A", "ALM_WB_5004 Ultrasonic Bond Force Drift Over Limit"),
    ],
)

# 按真实 SEMI E5 构造 S6F11 事件体：<L[3] <U4 1> <U4 4010> <L[]>>
S6F11_EVENT_BODY = encode_secs_item(
    "L",
    [
        encode_secs_item("U4", 1),
        encode_secs_item("U4", 4010),  # CEID=4010 (Lot Track-Out Complete)
        encode_secs_item("L", []),
    ],
)


SAMPLE_MESSAGES: list[dict[str, str]] = [
    {
        "id": "s5f1_wb01_alarm_hex",
        "title": "焊线机 WB-01 告警 (标准 SEMI E5 S5F1 二进制帧)",
        "eqp_id": "WB-01",
        "die_id": "DIE-2026-00012",
        "payload": build_hsms_hex(
            stream=5,
            function=1,
            body_bytes=S5F1_WB01_BODY,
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
        "id": "s6f11_event_hex",
        "title": "生产事件上报 (标准 SEMI E5 S6F11 CEID=4010)",
        "eqp_id": "WB-01",
        "die_id": "",
        "payload": build_hsms_hex(
            stream=6,
            function=11,
            body_bytes=S6F11_EVENT_BODY,
            w_bit=True,
            system_bytes=0x0000B002,
        ),
    },
    {
        "id": "s1f1_heartbeat_hex",
        "title": "正常在线心跳探测 (SEMI E37 S1F1)",
        "eqp_id": "WB-01",
        "die_id": "",
        "payload": build_hsms_hex(stream=1, function=1, body_bytes=b"", w_bit=True, system_bytes=0x00000001),
    },
    {
        "id": "truncated_frame_hex",
        "title": "畸形截断报文（触发长度红线拦截）",
        "eqp_id": "MOLD-01",
        "die_id": "",
        "payload": "00 00 00 20 00 01 85 01 00 00 00 00 00 09 01 03",
    },
]
