"""GAP-156: vulnerability report must detect critical inter-cell edges and isolated cells.

Cells A and B are linked by exactly one cross-cell vouch (a bridge); cell C
has a member but zero vouches to anyone outside the cell.
"""
from app.services.resilience_metrics_service import ResilienceMetricsService

from .resilience_db_helpers import make_main_db, make_vouch_db


async def test_vulnerability_report_finds_bridge_and_isolated_cell(tmp_path):
    main_db = make_main_db(
        tmp_path / "cells.db",
        cells=["A", "B", "C"],
        memberships=[
            ("A", "u1", "member", True),
            ("A", "u2", "member", True),
            ("B", "u3", "member", True),
            ("B", "u4", "member", True),
            ("C", "u5", "member", True),
        ],
    )
    vouch_db = make_vouch_db(
        tmp_path / "vouches.db",
        vouches=[
            ("u1", "u3", 0),  # the only cross-cell connection (A-B bridge)
            ("u2", "u1", 0),  # within A
            ("u3", "u4", 0),  # within B
            ("u4", "u3", 0),  # within B
            # zero vouches involving u5 (cell C)
        ],
    )

    service = ResilienceMetricsService(main_db, vouch_db_path=vouch_db)
    report = await service.compute_vulnerability_report()

    edge_pairs = {
        frozenset((edge["from_cell"], edge["to_cell"]))
        for edge in report.critical_edges
    }
    assert report.critical_edges, "A-B is the only cross-cell link and must be a critical edge"
    assert frozenset(("A", "B")) in edge_pairs, (
        f"the A-B bridge must be reported as critical, got {edge_pairs}"
    )

    assert "C" in report.isolated_cells, (
        f"cell C has no external connections and must be reported isolated, got {report.isolated_cells}"
    )

    # 15 for the critical edge + 20 for the isolated cell (plus any critical nodes)
    assert report.vulnerability_score >= 35, (
        f"score must include the edge and isolated-cell penalties, got {report.vulnerability_score}"
    )
