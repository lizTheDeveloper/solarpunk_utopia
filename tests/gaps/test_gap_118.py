"""GAP-118 acceptance test: GET /api/sanctuary/resources/available/{cell}
answers 401 unauth, 403 at trust 0.0, 200 list at trust 1.0 — and never 500.

Root cause under test:
- WebOfTrustService caches computed trust scores in the trust_scores table
  and, on every lookup, compares freshness with
  ``datetime.now(UTC) - cached.last_computed`` (web_of_trust_service.py).
- VouchRepository.get_trust_score parses last_computed with
  ``datetime.fromisoformat``. Rows written by the pre-UTC-aware revisions of
  this codebase (commit ce8e570 replaced datetime.utcnow(); the TrustScore
  model default at app/models/vouch.py was likewise naive) carry a NAIVE
  timestamp, e.g. "2026-10-09T10:00:00.123456" with no offset.
- Subtracting a naive datetime from an aware one raises TypeError, so ANY
  high-trust caller of GET /api/sanctuary/resources/available/{cell} with a
  legacy cached score got a 500 — a life-safety listing endpoint that
  crashes on real production cache state.

The fixture seeds trust_scores rows with naive last_computed values exactly
as the old revision of this codebase wrote them (datetime.utcnow().
isoformat()), then drives the real route.
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.sanctuary import get_sanctuary_service
from app.auth.middleware import get_vouch_repo
from app.database.vouch_repository import VouchRepository
from app.models.sanctuary import SanctuaryResourceType, VerificationMethod
from app.services.sanctuary_service import SanctuaryService
from app.services.web_of_trust_service import WebOfTrustService
from tests.conftest import init_test_db
from tests.gaps.helpers import seed_app_db

STEWARDS = ("steward-a", "steward-b")  # genesis nodes -> computed trust 1.0
LOW_TRUST = "low-trust"                # no vouch chain -> computed trust 0.0

CELL = "cell-avail"

# What datetime.utcnow().isoformat() produced before the UTC-aware revision:
# valid UTC, no offset. This is the legacy production cache state.
LEGACY_NAIVE_TIMESTAMP = "2026-10-09T10:00:00.123456"


def _seed_legacy_naive_trust_cache(trust_db: str) -> None:
    """Insert trust_scores rows with naive last_computed, as written by the
    pre-UTC-aware revision of web_of_trust_service (datetime.utcnow())."""
    conn = sqlite3.connect(trust_db)
    for user_id in STEWARDS:
        conn.execute(
            """
            INSERT OR REPLACE INTO trust_scores
            (user_id, computed_trust, vouch_chains_json, best_chain_distance,
             is_genesis, last_computed, vouch_count, revocation_count)
            VALUES (?, 1.0, ?, 0, 1, ?, 0, 0)
            """,
            (user_id, f'[["{user_id}"]]', LEGACY_NAIVE_TIMESTAMP),
        )
    conn.commit()
    conn.close()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def real_app_client(tmp_path, monkeypatch):
    """Real app with real session auth + real trust computation in temp
    databases, plus a verified sanctuary resource in the cell and legacy
    naive trust-cache rows for the stewards."""
    auth_db = str(tmp_path / "app.db")
    tokens = seed_app_db(auth_db, members=(*STEWARDS, LOW_TRUST), cell_id=CELL)
    monkeypatch.setenv("DB_PATH", auth_db)

    trust_db = str(tmp_path / "trust.db")
    seed_repo = VouchRepository(trust_db)
    for steward in STEWARDS:
        seed_repo.add_genesis_node(steward)
    # LOW_TRUST deliberately gets no vouch chain -> trust 0.0

    # Prove the trust setup the test relies on (fresh computation).
    # NOTE: this caches AWARE timestamps — the legacy naive rows must be
    # seeded AFTER, so the route's cache lookup hits them.
    trust = WebOfTrustService(VouchRepository(trust_db))
    for steward in STEWARDS:
        assert trust.compute_trust_score(steward, force_recompute=True).computed_trust >= 0.9
    assert trust.compute_trust_score(LOW_TRUST, force_recompute=True).computed_trust < 0.9

    _seed_legacy_naive_trust_cache(trust_db)

    sanct_db = str(tmp_path / "sanctuary.db")
    init_test_db(sanct_db)
    service = SanctuaryService(db_path=sanct_db)
    resource = service.offer_resource(
        user_id=STEWARDS[0],
        cell_id=CELL,
        resource_type=SanctuaryResourceType.SAFE_SPACE,
        description="cabin in the pines",
        capacity=2,
        duration_days=7,
    )
    for steward in STEWARDS:
        service.add_verification(
            resource_id=resource.id,
            steward_id=steward,
            verification_method=VerificationMethod.IN_PERSON,
            notes="back door exit checked",
            escape_routes_verified=True,
            capacity_verified=True,
            buddy_protocol_available=True,
        )

    app.dependency_overrides[get_vouch_repo] = lambda: VouchRepository(trust_db)
    app.dependency_overrides[get_sanctuary_service] = (
        lambda: SanctuaryService(db_path=sanct_db)
    )
    try:
        yield TestClient(app), tokens, resource.id
    finally:
        app.dependency_overrides.clear()


def test_unauthenticated_available_is_rejected_401(real_app_client):
    client, _, _ = real_app_client
    resp = client.get(f"/api/sanctuary/resources/available/{CELL}")
    assert resp.status_code == 401, f"expected 401, got {resp.status_code}: {resp.text}"


def test_zero_trust_user_is_rejected_403(real_app_client):
    """A logged-in user with trust 0.0 must not read sanctuary listings."""
    client, tokens, _ = real_app_client
    resp = client.get(
        f"/api/sanctuary/resources/available/{CELL}",
        headers=_auth(tokens[LOW_TRUST]),
    )
    assert resp.status_code == 403, f"expected 403, got {resp.status_code}: {resp.text}"
    assert "trust" in resp.json()["detail"].lower()


def test_high_trust_user_gets_200_list_and_never_500(real_app_client):
    """A steward (trust 1.0) whose cached trust score is a legacy naive
    timestamp must get a 200 list containing the verified resource — not a
    500 from the aware/naive subtraction in the freshness check."""
    client, tokens, resource_id = real_app_client
    resp = client.get(
        f"/api/sanctuary/resources/available/{CELL}",
        headers=_auth(tokens[STEWARDS[0]]),
    )
    assert resp.status_code == 200, (
        f"expected 200, got {resp.status_code}: {resp.text}"
    )
    listed = resp.json()["resources"]
    assert [r["id"] for r in listed] == [resource_id]
    assert listed[0]["verification_status"] == "verified"
