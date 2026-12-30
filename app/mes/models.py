"""MES 领域 Pydantic v2 模型与标准工艺路线常量。"""

from __future__ import annotations

from pydantic import BaseModel, Field

# 标准封测工艺路线（顺序即站号，严禁跳站/漏站）
ROUTE_STEPS: list[str] = ["DIE_ATTACH", "WIRE_BOND", "MOLDING", "ATE_TEST", "PACKING"]
STEP_TO_SEQ: dict[str, int] = {step: idx + 1 for idx, step in enumerate(ROUTE_STEPS)}
STEP_LABELS: dict[str, str] = {
    "DIE_ATTACH": "固晶 Die Attach",
    "WIRE_BOND": "焊线 Wire Bond",
    "MOLDING": "塑封 Molding",
    "ATE_TEST": "成品测试 ATE Test",
    "PACKING": "包装 Packing",
}
EQP_BY_STEP: dict[str, str] = {
    "DIE_ATTACH": "DA-02",
    "WIRE_BOND": "WB-01",
    "MOLDING": "MD-01",
    "ATE_TEST": "ATE-03",
    "PACKING": "PK-01",
}


class WorkOrder(BaseModel):
    """工单模型。"""

    wo_id: str
    product_code: str
    target_qty: int
    status: str


class Lot(BaseModel):
    """批次模型。"""

    lot_id: str
    wo_id: str
    current_step: str
    status: str


class Die(BaseModel):
    """芯片模型（含晶圆二维坐标）。"""

    die_id: str
    lot_id: str
    wafer_id: str
    x_coord: int
    y_coord: int
    grade: str


class TrackEvent(BaseModel):
    """MES 过站记录。"""

    id: int | None = None
    lot_id: str
    die_id: str
    eqp_id: str
    step_name: str
    step_seq: int
    action: str
    timestamp: str
    result: str


class EapEvent(BaseModel):
    """EAP 设备事件记录。"""

    id: int | None = None
    eqp_id: str
    stream: int
    function: int
    direction: str
    status: str
    alarm_code: str | None = None
    raw_hex: str | None = None
    parsed_json: str | None = None
    timestamp: str


class TrackRequest(BaseModel):
    """过站提交请求（确定性防呆校验的输入）。"""

    lot_id: str = Field(..., description="批次号")
    die_id: str | None = Field(default=None, description="芯片号；提供时按单颗芯片历史校验")
    eqp_id: str = Field(..., description="过站机台号")
    step_name: str = Field(..., description="工序代号，如 WIRE_BOND")
    action: str = Field(default="TRACK_OUT", description="TRACK_IN / TRACK_OUT")
    timestamp: str | None = Field(default=None, description="过站时间；为空时取当前时间")
    result: str = Field(default="PASS", description="PASS / FAIL / ALARM")


class CaseCreate(BaseModel):
    """工程师人工确认后沉淀新故障案例的请求。"""

    alarm_code: str
    eqp_type: str
    symptom: str
    root_cause: str
    sop_steps: str
    confirmed_by: str = "现场工程师"
