"""Unit tests for MES skip-step prevention and backward die lineage tracing."""

from pathlib import Path
from app.mes.models import TrackRequest
from app.mes.service import submit_track_event, trace_die_lineage
from scripts.seed_data import seed_all


def test_skip_step_is_blocked(tmp_path: Path) -> None:
    db = tmp_path / "test_mes.db"
    seed_all(db)

    # LOT-2026-C02 尚未完成 DIE_ATTACH(1) 和 WIRE_BOND(2)，直接试图进 MOLDING(3) 必须被拦截
    res = submit_track_event(
        TrackRequest(lot_id="LOT-2026-C02", eqp_id="MOLD-01", step_name="MOLDING"),
        db_path=db,
    )
    assert res.accepted is False
    assert "DIE_ATTACH" in res.missing_steps
    assert "WIRE_BOND" in res.missing_steps


def test_backward_trace_catches_historical_skip(tmp_path: Path) -> None:
    db = tmp_path / "test_trace.db"
    seed_all(db)

    lineage = trace_die_lineage("DIE-2026-00025", db_path=db)
    assert lineage is not None
    assert lineage["die"]["lot_id"] == "LOT-2026-B02"
    assert len(lineage["skip_step_anomalies"]) == 1
    assert "WIRE_BOND" in lineage["skip_step_anomalies"][0]
