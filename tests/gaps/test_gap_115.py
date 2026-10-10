"""GAP-115: cell health and flow analysis must use real ValueFlows data.

- compute_cell_health must count completed exchanges involving the cell's
  active members (exchanges_completed > 0, flow_rate > 0).
- compute_flow_analysis must return non-empty flows when exchanges exist.
"""
from app.services.resilience_metrics_service import ResilienceMetricsService

from .resilience_db_helpers import make_main_db, make_vf_db


async def test_cell_health_counts_real_exchanges(tmp_path):
    vf_db = make_vf_db(
        tmp_path / "vf.db",
        agents=["u1", "u2", "u3"],
        exchanges=[
            ("u1", "u2", 1, 2.0),
            ("u2", "u3", 5, 1.0),
            ("u3", "u1", 10, 3.0),
        ],
    )
    main_db = make_main_db(
        tmp_path / "cells.db",
        cells=["C1"],
        memberships=[
            ("C1", "u1", "member", True),
            ("C1", "u2", "member", True),
            ("C1", "u3", "member", True),
        ],
    )

    service = ResilienceMetricsService(main_db, vf_db_path=vf_db)

    health = await service.compute_cell_health("C1", period_days=30)

    assert health.exchanges_completed == 3, (
        f"expected the 3 completed exchanges of cell C1 members, got {health.exchanges_completed}"
    )
    assert health.flow_rate > 0, "flow_rate must be > 0 when the cell has completed exchanges"


async def test_flow_analysis_returns_real_flows(tmp_path):
    vf_db = make_vf_db(
        tmp_path / "vf.db",
        agents=["u1", "u2", "u3"],
        exchanges=[
            ("u1", "u2", 1, 2.0),
            ("u2", "u3", 5, 1.0),
            ("u3", "u1", 10, 3.0),
        ],
    )
    main_db = make_main_db(
        tmp_path / "cells.db",
        cells=["C1"],
        memberships=[
            ("C1", "u1", "member", True),
            ("C1", "u2", "member", True),
            ("C1", "u3", "member", True),
        ],
    )

    service = ResilienceMetricsService(main_db, vf_db_path=vf_db)

    analysis = await service.compute_flow_analysis(30)

    assert analysis.flows, "flows must be non-empty when completed exchanges exist"
