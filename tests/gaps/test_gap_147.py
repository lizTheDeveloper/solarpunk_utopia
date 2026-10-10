"""GAP-147: Inter-Community Trust Path Computation Missing.

Acceptance: can_see_resource must NOT grant visibility on the basis of the
viewer's absolute network trust alone; it must require an actual vouch path
between the specific viewer and the specific creator.

Failing setup from the triage: genesis node G; creator C vouched by G;
viewer V2 vouched by G (so V2's absolute trust == 0.8, >= the
TRUSTED_NETWORK threshold of 0.5); and no vouch exists between V2 and C.
With C at VisibilityLevel.TRUSTED_NETWORK, V2 must NOT see C's resources.
"""
import sqlite3

import pytest

from valueflows_node.app.models.sharing_preference import (
    SharingPreferenceCreate,
    VisibilityLevel,
)
from valueflows_node.app.repositories.sharing_preference_repo import (
    SharingPreferenceRepository,
)
from valueflows_node.app.services.inter_community_service import (
    InterCommunityService,
)
from valueflows_node.app.services.web_of_trust_service import WebOfTrustService
from app.database.vouch_repository import VouchRepository


@pytest.fixture()
def service(tmp_path):
    db_path = str(tmp_path / "wot_gap147.db")
    vouch_repo = VouchRepository(db_path)
    pref_repo = SharingPreferenceRepository(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sharing_preferences (
            user_id TEXT PRIMARY KEY,
            visibility TEXT NOT NULL DEFAULT 'trusted_network',
            location_precision TEXT NOT NULL DEFAULT 'neighborhood',
            local_radius_km REAL DEFAULT 25.0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()
    conn.close()
    return InterCommunityService(pref_repo, vouch_repo), vouch_repo, pref_repo


async def test_absolute_network_trust_does_not_grant_trusted_network_visibility(service):
    """V2 has absolute trust 0.8 (vouched by genesis G) but no vouch path
    to creator C, who also is only vouched by G. No path between them."""
    svc, vouch_repo, pref_repo = service

    vouch_repo.add_genesis_node("G")
    vouch_repo.create_vouch("G", "C", "met_in_person")
    vouch_repo.create_vouch("G", "V2", "met_in_person")

    # Sanity: the over-sharing precondition - V2's absolute network trust
    # is at/above the TRUSTED_NETWORK threshold of 0.5.
    wot = WebOfTrustService(vouch_repo)
    assert wot.compute_trust_score("V2").computed_trust >= 0.5

    pref_repo.set_preference(
        "C", SharingPreferenceCreate(visibility=VisibilityLevel.TRUSTED_NETWORK)
    )

    assert await svc.can_see_resource(viewer_id="V2", creator_id="C") is False


async def test_absolute_network_trust_does_not_grant_network_wide_visibility(service):
    """Same fan-out shape, NETWORK_WIDE threshold 0.1: still no visibility
    without a path between the specific viewer and creator."""
    svc, vouch_repo, pref_repo = service

    vouch_repo.add_genesis_node("G")
    vouch_repo.create_vouch("G", "C", "met_in_person")
    vouch_repo.create_vouch("G", "V2", "met_in_person")

    pref_repo.set_preference(
        "C", SharingPreferenceCreate(visibility=VisibilityLevel.NETWORK_WIDE)
    )

    assert await svc.can_see_resource(viewer_id="V2", creator_id="C") is False


async def test_creator_vouching_viewer_grants_visibility(service):
    """Positive control: an actual vouch path (C -> V1) between the
    specific creator and viewer DOES grant visibility."""
    svc, vouch_repo, pref_repo = service

    vouch_repo.add_genesis_node("G")
    vouch_repo.create_vouch("G", "C", "met_in_person")
    vouch_repo.create_vouch("C", "V1", "worked_together")

    pref_repo.set_preference(
        "C", SharingPreferenceCreate(visibility=VisibilityLevel.TRUSTED_NETWORK)
    )

    assert await svc.can_see_resource(viewer_id="V1", creator_id="C") is True


async def test_viewer_vouching_creator_grants_visibility(service):
    """Positive control in the other direction: V3 vouches for C. V3 has
    zero absolute network trust, so this proves the pairwise path (not
    absolute trust) is what grants visibility."""
    svc, vouch_repo, pref_repo = service

    vouch_repo.add_genesis_node("G")
    vouch_repo.create_vouch("G", "C", "met_in_person")
    vouch_repo.create_vouch("V3", "C", "met_in_person")

    wot = WebOfTrustService(vouch_repo)
    assert wot.compute_trust_score("V3").computed_trust < 0.5

    pref_repo.set_preference(
        "C", SharingPreferenceCreate(visibility=VisibilityLevel.TRUSTED_NETWORK)
    )

    assert await svc.can_see_resource(viewer_id="V3", creator_id="C") is True
