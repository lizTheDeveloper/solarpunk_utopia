"""GAP-185: bridge detection must handle chain topologies.

The inter-cell vouch graph is a chain A--B--C (each adjacent pair linked by
exactly one cross-cell vouch, so both links are bridges) and cell D has no
cross-cell vouches at all.
"""
from app.services.resilience_metrics_service import ResilienceMetricsService

from .resilience_db_helpers import make_main_db, make_vouch_db


async def test_chain_topology_both_links_are_bridges(tmp_path):
    main_db = make_main_db(
        tmp_path / "cells.db",
        cells=["A", "B", "C", "D"],
        memberships=[
            ("A", "a1", "member", True),
            ("B", "b1", "member", True),
            ("C", "c1", "member", True),
            ("D", "d1", "member", True),
        ],
    )
    vouch_db = make_vouch_db(
        tmp_path / "vouches.db",
        vouches=[
            ("a1", "b1", 0),  # A--B, the only link between A and B
            ("b1", "c1", 0),  # B--C, the only link between B and C
            # no vouches involving d1 (cell D)
        ],
    )

    service = ResilienceMetricsService(main_db, vouch_db_path=vouch_db)
    report = await service.compute_vulnerability_report()

    edge_pairs = {
        frozenset((edge["from_cell"], edge["to_cell"]))
        for edge in report.critical_edges
    }
    assert frozenset(("A", "B")) in edge_pairs, (
        f"removing A-B disconnects the chain; must be a bridge, got {edge_pairs}"
    )
    assert frozenset(("B", "C")) in edge_pairs, (
        f"removing B-C disconnects the chain; must be a bridge, got {edge_pairs}"
    )
    assert "D" in report.isolated_cells, (
        f"cell D has no cross-cell vouches and must be reported isolated, got {report.isolated_cells}"
    )
