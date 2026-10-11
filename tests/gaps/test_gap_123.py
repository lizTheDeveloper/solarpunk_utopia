"""GAP-123 acceptance test: /onboarding/analytics returns a real trust
level distribution computed by the trust service, not an empty dict.

The endpoint's TODO left trust_level_distribution hardcoded to {} in the
repository. Now it buckets every user known to the web of trust (genesis
nodes, vouch participants, previously scored users) into the
TRUST_THRESHOLDS tiers: steward >= 0.9, established >= 0.7, member >= 0.5,
event/other < 0.5, and the buckets sum to the total user count.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.database.vouch_repository import VouchRepository
from app.services.web_of_trust_service import WebOfTrustService
from tests.gaps.helpers import seed_app_db

STEWARD = "u1"   # genesis node -> trust 1.0
ONE_HOP = "u2"   # vouched by the steward -> trust 0.8
TWO_HOPS = "u3"  # vouched by u2 -> trust 0.64
ISOLATED = "u4"  # vouches but has no path to genesis -> trust 0.0


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Real app: temp auth DB (session tokens) + temp trust/onboarding DB."""
    auth_db = str(tmp_path / "auth.db")
    tokens = seed_app_db(
        auth_db, members=(STEWARD, ONE_HOP, TWO_HOPS, ISOLATED)
    )
    monkeypatch.setenv("DB_PATH", auth_db)

    mesh_db = str(tmp_path / "mesh.db")
    monkeypatch.setenv("DATABASE_PATH", mesh_db)

    repo = VouchRepository(mesh_db)
    repo.add_genesis_node(STEWARD)
    repo.create_vouch(STEWARD, ONE_HOP, "met_in_person")
    repo.create_vouch(ONE_HOP, TWO_HOPS, "met_in_person")
    # ISOLATED vouches for ONE_HOP, so u4 is known to the trust web, but
    # has no path to any genesis node -> trust 0.0 (the "event" tier).
    repo.create_vouch(ISOLATED, ONE_HOP, "batch_invite")

    # Prove the real trust service computes the scores the test relies on.
    trust = WebOfTrustService(VouchRepository(mesh_db))
    assert trust.compute_trust_score(STEWARD).computed_trust >= 0.9
    assert 0.7 <= trust.compute_trust_score(ONE_HOP).computed_trust < 0.9
    assert 0.5 <= trust.compute_trust_score(TWO_HOPS).computed_trust < 0.7
    assert trust.compute_trust_score(ISOLATED).computed_trust < 0.5

    c = TestClient(app)
    try:
        yield c, tokens
    finally:
        app.dependency_overrides.clear()


def auth_headers(client, tokens, user) -> dict:
    return {"Authorization": f"Bearer {tokens[user]}"}


def test_analytics_trust_distribution_buckets_all_users(client):
    """A steward sees the trust distribution of the whole web of trust."""
    c, tokens = client
    r = c.get("/onboarding/analytics", headers=auth_headers(c, tokens, STEWARD))
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    body = r.json()

    dist = body["trust_level_distribution"]
    assert dist, "trust_level_distribution is empty (the GAP-123 TODO)"
    assert dist == {"steward": 1, "established": 1, "member": 1, "event": 1}, dist
    assert sum(dist.values()) == 4  # every user known to the trust web


def test_analytics_requires_steward_trust(client):
    """Regression guard: a non-steward (trust 0.8) still gets 403."""
    c, tokens = client
    r = c.get("/onboarding/analytics", headers=auth_headers(c, tokens, ONE_HOP))
    assert r.status_code == 403, f"expected 403, got {r.status_code}: {r.text}"
