"""GAP-136: the flow dimension must read real exchanges from the canonical ValueFlows DB.

The service is constructed exactly as the API constructs it (db_path only,
no vf_db_path override) with the ValueFlows DB at its canonical location
(valueflows_node/app/database/valueflows.db, relative to the working dir).
"""
from pathlib import Path

from app.services.resilience_metrics_service import ResilienceMetricsService

from .resilience_db_helpers import make_main_db, make_vf_db


async def test_network_health_flow_counts_real_exchanges(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    # Main cells DB with 1 active member
    (tmp_path / "data").mkdir()
    make_main_db(
        tmp_path / "data" / "cells.db",
        cells=["C1"],
        memberships=[("C1", "u1", "member", True)],
    )

    # Canonical ValueFlows location with 3 completed exchanges in the last 30 days
    vf_dir = tmp_path / "valueflows_node" / "app" / "database"
    vf_dir.mkdir(parents=True)
    make_vf_db(
        vf_dir / "valueflows.db",
        agents=["u1", "u2", "u3"],
        exchanges=[
            ("u1", "u2", 1, 2.0),
            ("u2", "u3", 5, 1.0),
            ("u3", "u1", 10, 3.0),
        ],
    )

    # Constructed exactly as app/api/resilience_metrics.py does: db_path only
    service = ResilienceMetricsService(db_path="data/cells.db")

    health = await service.compute_network_health(period_days=30)

    assert health.total_exchanges == 3, (
        f"flow dimension must count the 3 real completed exchanges, got {health.total_exchanges}"
    )
    assert health.flow_score > 0, "flow score must be > 0 when exchanges exist"
