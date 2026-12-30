"""典型现场报文模拟器：提供 5 个可一键加载的 EAP / HSMS 报文样例。"""

from __future__ import annotations

from typing import Any

from app.eap.parser import encode_hsms_frame, encode_secs_item

# 1. 正常心跳 S1F1（EAP 询问机台是否在线）
S1F1_HEARTBEAT = encode_hsms_frame(
    1, 1, session_id=1, system_bytes=0x00001001, body=b""
)

# 2. 测试机告警 S5F1：SECS-II 体为标准 L[3]{ALCD(U1), ALID(U2), ALTX(A)}
S5F1_ALARM_BODY = encode_secs_item(
    0x00,
    [
        encode_secs_item(0x05, 81),                       # ALCD = 81（Alarm Set + 需确认）
        encode_secs_item(0x06, 203),                      # ALID = 203（探针卡接触不良）
        encode_secs_item(0x03, "Probe Card Contact Fail"), # ALTX
    ],
)
S5F1_ALARM = encode_hsms_frame(
    5, 1, session_id=1, system_bytes=0x00001002, body=S5F1_ALARM_BODY
)

# 3. 事件上报 S6F11：CEID=501，LOT_START，LOT-2026-001
S6F11_EVENT_BODY = encode_secs_item(
    0x00,
    [
        encode_secs_item(0x06, 501),
        encode_secs_item(0x03, "LOT_START"),
        encode_secs_item(0x03, "LOT-2026-001"),
    ],
)
S6F11_EVENT = encode_hsms_frame(
    6, 11, session_id=1, system_bytes=0x00001003, body=S6F11_EVENT_BODY
)

# 4. 通信超时 T3（文本格式 EAP 日志）
T3_TIMEOUT_LOG = "2026-12-30 09:30:12 [WB-01] S1F1 T3 Timeout waiting for S1F2 reply"

# 5. 畸形截断报文（长度字段声明完整 S5F1 帧，实际只收到前 12 字节）
TRUNCATED_FRAME = S5F1_ALARM[:24]


SAMPLE_MESSAGES: list[dict[str, Any]] = [
    {
        "id": "S1F1_HEARTBEAT",
        "title": "正常心跳 S1F1",
        "category": "HEARTBEAT",
        "eqp_id": "ATE-03",
        "description": "EAP 主机向 ATE-03 发送 Are You There 心跳请求，无消息体，10 字节标准 HSMS 头。",
        "raw": S1F1_HEARTBEAT,
        "expected": {"sf_code": "S1F1", "status": "OK", "is_timeout": False, "is_truncated": False},
    },
    {
        "id": "S5F1_ALARM",
        "title": "测试机告警 S5F1",
        "category": "ALARM",
        "eqp_id": "ATE-03",
        "description": "ATE-03 上报 ALCD=81 / ALID=203 探针卡接触不良，S5F1 消息体采用真实 SECS-II 编码。",
        "raw": S5F1_ALARM,
        "expected": {
            "sf_code": "S5F1", "status": "ALARM", "alcd": 81, "alid": 203,
            "alarm_code": "ATE-ALM-203", "al_text": "Probe Card Contact Fail",
        },
    },
    {
        "id": "S6F11_EVENT",
        "title": "事件上报 S6F11",
        "category": "EVENT",
        "eqp_id": "WB-01",
        "description": "焊线机上报 CEID=501 批次开工事件（LOT-2026-001），用于 MES 过站上下文关联。",
        "raw": S6F11_EVENT,
        "expected": {"sf_code": "S6F11", "status": "OK", "ceid": 501},
    },
    {
        "id": "T3_TIMEOUT",
        "title": "通信超时 T3",
        "category": "TIMEOUT",
        "eqp_id": "WB-01",
        "description": "EAP 文本日志：发出 S1F1 后在 T3 时间内未收到 S1F2 回复，确定性判定为回复超时。",
        "raw": T3_TIMEOUT_LOG,
        "expected": {
            "sf_code": "S1F1", "status": "T3_TIMEOUT", "is_timeout": True,
            "timeout_type": "T3", "alarm_code": "COMM-T3-TIMEOUT",
        },
    },
    {
        "id": "TRUNCATED_FRAME",
        "title": "畸形截断报文",
        "category": "TRUNCATED",
        "eqp_id": "ATE-03",
        "description": "长度字段声明 30 字节完整帧，实际仅捕获 12 字节，确定性规则拦截为截断异常。",
        "raw": TRUNCATED_FRAME,
        "expected": {"status": "TRUNCATED", "is_truncated": True, "is_valid": False},
    },
]


def get_sample_messages() -> list[dict[str, Any]]:
    """返回 5 个典型现场报文样例（供 API 与前端一键加载）。"""
    return list(SAMPLE_MESSAGES)


def get_sample_by_id(sample_id: str) -> dict[str, Any] | None:
    """按样例 ID 获取单个报文样例。"""
    for sample in SAMPLE_MESSAGES:
        if sample["id"] == sample_id:
            return sample
    return None


def build_text_alarm_log(
    eqp_id: str = "ATE-03",
    alid: int = 203,
    al_text: str = "Probe Card Contact Fail",
    alcd: int = 81,
    timestamp: str = "2026-12-30 09:32:08",
) -> str:
    """构造文本格式 S5F1 告警日志，便于演示 AI 初筛与人工案例沉淀。"""
    return (
        f"{timestamp} [{eqp_id}] S5F1 EQP->EAP "
        f"ALCD={alcd} ALID={alid} ALTX=\"{al_text}\""
    )
