"""
Tests for API Endpoint Fixes (GAP-65, GAP-69, GAP-71, GAP-72)

Tests fix-api-endpoints proposal implementation:
- Match accept/reject endpoints
- Commitments CRUD endpoints
- Listing deletion ownership check (documented for future)
- Proposal rejection auth fix
"""

import pytest
from unittest.mock import Mock, patch
from datetime import datetime
from fastapi import HTTPException

from tests.gaps.support import vf_env  # noqa: F401  (fixture)


def _user(uid):
    from valueflows_node.app.auth.models import User
    return User(id=uid, name=uid, created_at=datetime.now())


class TestMatchAcceptReject:
    """Tests for GAP-65: Match accept/reject endpoints"""

    def test_accept_endpoint_exists(self):
        """Verify /matches/{id}/accept endpoint exists"""
        from valueflows_node.app.api.vf.matches import accept_match
        assert accept_match is not None

    def test_reject_endpoint_exists(self):
        """Verify /matches/{id}/reject endpoint exists"""
        from valueflows_node.app.api.vf.matches import reject_match
        assert reject_match is not None

    def test_accept_match_updates_status(self, vf_env):
        """Verify accept changes match status to accepted.

        Real in-process database: the second (two-sided) accept also arranges
        the exchange, so a Mock DB cannot represent this endpoint anymore.
        """
        import sqlite3
        from datetime import datetime

        from fastapi.testclient import TestClient

        from valueflows_node.app.main import app
        from valueflows_node.app.models.vf.match import Match, MatchStatus
        from valueflows_node.app.repositories.vf.match_repo import MatchRepository
        from tests.gaps.support import register_user, seed_agent

        alice, token_alice = register_user("Alice")
        bob, token_bob = register_user("Bob")
        seed_agent(vf_env, alice.id, "Alice")
        seed_agent(vf_env, bob.id, "Bob")

        conn = sqlite3.connect(vf_env["vf_db_path"])
        conn.row_factory = sqlite3.Row
        try:
            match_repo = MatchRepository(conn)
            match_repo.create(Match(
                id="match:test",
                offer_id=None,
                need_id=None,
                provider_id=alice.id,
                receiver_id=bob.id,
                status=MatchStatus.SUGGESTED,
                created_at=datetime.now(),
            ))
        finally:
            conn.close()

        with TestClient(app) as client:
            # Gift-economy consent: one side accepting is not enough
            resp = client.post(
                "/vf/matches/match:test/accept",
                headers={"Authorization": f"Bearer {token_bob}"},
            )
            assert resp.status_code == 200, resp.text
            result = resp.json()
            assert result["status"] == "pending_other_approval"
            assert result["fully_approved"] is False

            resp = client.post(
                "/vf/matches/match:test/accept",
                headers={"Authorization": f"Bearer {token_alice}"},
            )
            assert resp.status_code == 200, resp.text
            result = resp.json()
            assert result["status"] == "accepted"
            assert result["fully_approved"] is True

        conn = sqlite3.connect(vf_env["vf_db_path"])
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT status, provider_approved, receiver_approved FROM matches WHERE id = ?",
                ("match:test",),
            ).fetchone()
        finally:
            conn.close()
        assert row["status"] == "accepted"
        assert row["provider_approved"] == 1
        assert row["receiver_approved"] == 1

    @pytest.mark.asyncio
    async def test_reject_match_updates_status(self):
        """Verify reject changes match status to rejected"""
        from valueflows_node.app.api.vf.matches import reject_match
        from valueflows_node.app.models.vf.match import Match, MatchStatus

        with patch('valueflows_node.app.api.vf.matches.get_database') as mock_db:
            mock_conn = Mock()
            mock_db.return_value.conn = mock_conn

            with patch('valueflows_node.app.api.vf.matches.MatchRepository') as mock_repo_class:
                mock_repo = Mock()
                mock_repo_class.return_value = mock_repo

                test_match = Match(
                    id="match:test",
                    offer_id="offer:1",
                    need_id="need:1",
                    provider_id="agent:1",
                    receiver_id="agent:2",
                    status=MatchStatus.SUGGESTED,
                    created_at=datetime.now()
                )

                mock_repo.find_by_id.return_value = test_match
                mock_repo.update.return_value = test_match

                with patch('valueflows_node.app.api.vf.matches.VFBundlePublisher') as mock_publisher:
                    mock_publisher.return_value.publish_vf_object.return_value = {"bundleId": "bundle:1"}

                    result = await reject_match("match:test", current_user=_user("agent:1"), reason="not interested")

                    assert result["status"] == "rejected"
                    assert result["reason"] == "not interested"


class TestCommitmentsEndpoint:
    """Tests for GAP-69: Commitments endpoint"""

    def test_commitments_router_exists(self):
        """Verify commitments router exists"""
        from valueflows_node.app.api.vf.commitments import router
        assert router is not None
        assert router.prefix == "/vf/commitments"

    def test_get_commitments_endpoint_exists(self):
        """Verify GET /commitments endpoint exists"""
        from valueflows_node.app.api.vf.commitments import get_commitments
        assert get_commitments is not None

    def test_create_commitment_endpoint_exists(self):
        """Verify POST /commitments endpoint exists"""
        from valueflows_node.app.api.vf.commitments import create_commitment
        assert create_commitment is not None

    def test_get_commitment_by_id_endpoint_exists(self):
        """Verify GET /commitments/{id} endpoint exists"""
        from valueflows_node.app.api.vf.commitments import get_commitment
        assert get_commitment is not None

    def test_update_commitment_endpoint_exists(self):
        """Verify PATCH /commitments/{id} endpoint exists"""
        from valueflows_node.app.api.vf.commitments import update_commitment
        assert update_commitment is not None

    def test_delete_commitment_endpoint_exists(self):
        """Verify DELETE /commitments/{id} endpoint exists"""
        from valueflows_node.app.api.vf.commitments import delete_commitment
        assert delete_commitment is not None

    @pytest.mark.asyncio
    async def test_get_commitments_returns_list(self):
        """Verify GET /commitments returns commitments list"""
        from valueflows_node.app.api.vf.commitments import get_commitments
        from valueflows_node.app.models.vf.commitment import Commitment, CommitmentStatus

        with patch('valueflows_node.app.api.vf.commitments.get_database') as mock_db:
            mock_conn = Mock()
            mock_db.return_value.conn = mock_conn

            with patch('valueflows_node.app.api.vf.commitments.CommitmentRepository') as mock_repo_class:
                mock_repo = Mock()
                mock_repo_class.return_value = mock_repo

                test_commitments = [
                    Commitment(
                        id="commitment:1",
                        agent_id="agent:1",
                        action="deliver",
                        status=CommitmentStatus.ACCEPTED
                    ),
                    Commitment(
                        id="commitment:2",
                        agent_id="agent:1",
                        action="work",
                        status=CommitmentStatus.PROPOSED
                    )
                ]

                mock_repo.find_by_agent.return_value = test_commitments

                result = await get_commitments(agent_id="agent:1")

                assert "commitments" in result
                assert result["count"] == 2


class TestListingDeletion:
    """Tests for GAP-71: Listing deletion ownership verification"""

    @pytest.mark.asyncio
    async def test_listing_delete_works(self):
        """Verify delete endpoint exists and executes"""
        from valueflows_node.app.api.vf.listings import delete_listing

        with patch('valueflows_node.app.api.vf.listings.get_database') as mock_db:
            mock_conn = Mock()
            mock_db.return_value.conn = mock_conn

            with patch('valueflows_node.app.api.vf.listings.ListingRepository') as mock_repo_class:
                mock_repo = Mock()
                mock_repo_class.return_value = mock_repo

                from valueflows_node.app.models.vf.listing import Listing, ListingType
                test_listing = Listing(
                    id="listing:1",
                    agent_id="agent:1",
                    listing_type=ListingType.OFFER,
                    resource_spec_id="spec:1"
                )

                mock_repo.find_by_id.return_value = test_listing
                mock_repo.delete.return_value = True

                result = await delete_listing("listing:1", current_user=_user("agent:1"))

                assert result is None  # 204 No Content
                assert mock_repo.delete.called


class TestAuthorizationIsEnforced:
    """Non-participants / non-owners must be refused (GAP-65, GAP-71)."""

    def _match(self):
        from valueflows_node.app.models.vf.match import Match, MatchStatus
        return Match(id="match:test", offer_id="offer:1", need_id="need:1",
                     provider_id="agent:1", receiver_id="agent:2",
                     status=MatchStatus.SUGGESTED, created_at=datetime.now())

    @pytest.mark.asyncio
    @pytest.mark.parametrize("endpoint", ["accept_match", "reject_match"])
    async def test_stranger_cannot_act_on_match(self, endpoint):
        from valueflows_node.app.api.vf import matches
        with patch.object(matches, "get_database"), \
             patch.object(matches, "MatchRepository") as repo_cls:
            repo_cls.return_value.find_by_id.return_value = self._match()
            with pytest.raises(HTTPException) as exc:
                await getattr(matches, endpoint)("match:test", current_user=_user("agent:stranger"))
            assert exc.value.status_code == 403
            assert not repo_cls.return_value.update.called

    @pytest.mark.asyncio
    async def test_non_owner_non_steward_cannot_delete_listing(self):
        from valueflows_node.app.api.vf import listings
        from valueflows_node.app.models.vf.listing import Listing, ListingType
        listing = Listing(id="listing:1", agent_id="agent:1",
                          listing_type=ListingType.OFFER, resource_spec_id="spec:1")
        low_trust = Mock(computed_trust=0.1)
        with patch.object(listings, "get_database"), \
             patch.object(listings, "ListingRepository") as repo_cls, \
             patch("valueflows_node.app.services.web_of_trust_service.WebOfTrustService.compute_trust_score",
                   return_value=low_trust):
            repo_cls.return_value.find_by_id.return_value = listing
            with pytest.raises(HTTPException) as exc:
                await listings.delete_listing("listing:1", current_user=_user("agent:stranger"))
            assert exc.value.status_code == 403
            assert not repo_cls.return_value.delete.called

    def test_auth_dependency_has_no_default_user(self):
        """current_user must come from require_auth, never default to None (auth bypass)."""
        import inspect
        from valueflows_node.app.api.vf import matches, listings
        for fn in (matches.accept_match, matches.reject_match, listings.delete_listing):
            param = inspect.signature(fn).parameters["current_user"]
            assert param.default is not None and param.default is not inspect.Parameter.empty
            assert getattr(param.default, "dependency", None) is not None, f"{fn.__name__} must depend on require_auth"


class TestProposalRejection:
    """Tests for GAP-72: Proposal rejection endpoint user_id fix"""

    def test_reject_proposal_has_auth_dependency(self):
        """Verify reject endpoint uses auth dependency"""
        from app.api.agents import reject_proposal
        import inspect

        signature = inspect.signature(reject_proposal)
        params = signature.parameters

        assert "current_user" in params, "Reject endpoint should have current_user parameter"

    def test_reject_proposal_uses_current_user_id(self):
        """Verify reject endpoint uses current_user.id not request.user_id"""
        from app.api.agents import reject_proposal
        import inspect

        source = inspect.getsource(reject_proposal)
        assert "current_user.id" in source, "Should use current_user.id"
        assert "request.user_id" not in source, "Should NOT use request.user_id"
        assert "GAP-72" in source, "Should document GAP-72 fix"


def test_commitments_router_registered():
    """Verify commitments router is registered in main app"""
    from valueflows_node.app.main import app

    # Check router is included
    route_paths = [route.path for route in app.routes]
    commitment_routes = [p for p in route_paths if "/vf/commitments" in p]

    assert len(commitment_routes) > 0, "Commitments router should be registered"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
