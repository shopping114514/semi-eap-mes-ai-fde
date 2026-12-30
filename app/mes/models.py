"""Pydantic models for MES production tracking and traceability."""

from pydantic import BaseModel, Field


STANDARD_ROUTE: list[tuple[int, str]] = [
    (1, "DIE_ATTACH"),
    (2, "WIRE_BOND"),
    (3, "MOLDING"),
    (4, "ATE_TEST"),
    (5, "PACKING"),
]

STEP_TO_SEQ: dict[str, int] = {name: seq for seq, name in STANDARD_ROUTE}


class TrackRequest(BaseModel):
    lot_id: str = Field(..., examples=["LOT-2026-A01"])
    die_id: str | None = Field(default=None, examples=["DIE-2026-00012"])
    eqp_id: str = Field(..., examples=["WB-01"])
    step_name: str = Field(..., examples=["WIRE_BOND"])
    action: str = Field(default="TRACK_OUT", pattern="^(TRACK_IN|TRACK_OUT)$")
    result: str = Field(default="PASS", pattern="^(PASS|FAIL|HOLD)$")


class TrackResponse(BaseModel):
    accepted: bool
    message: str
    missing_steps: list[str] = Field(default_factory=list)
    lot_id: str
    step_name: str
    step_seq: int | None = None
