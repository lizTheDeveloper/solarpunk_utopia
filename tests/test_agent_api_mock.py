#!/usr/bin/env python3
"""
Mock test for Agent API endpoints using FastAPI TestClient.

Tests the API endpoints without starting an actual server.

Client handshakes exercised here (GAP-42 / GAP-56):
- State-changing requests must carry a CSRF token from /auth/csrf-token
  (double-submit cookie pattern).
- Approving a proposal requires an authenticated session token.
Since GAP-55, GET /agents returns full agent objects (id/name/config/stats),
not bare names.
"""

import asyncio
import sys
from fastapi.testclient import TestClient
from tests.conftest import register_user
from app.main import app
from app.agents import Proposal, ProposalType, approval_tracker


def _csrf_headers(client: TestClient) -> dict:
    """Perform the CSRF double-submit handshake required for state-changing requests."""
    response = client.post("/auth/csrf-token")
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"
    token = response.json()["csrf_token"]
    return {"X-CSRF-Token": token}


def _member_headers(client: TestClient, name: str = "agent-api-member") -> dict:
    import uuid
    # unique per run: this module uses the app's real data DB
    token = register_user(client, f"{name}-{uuid.uuid4().hex[:8]}")
    return {"Authorization": f"Bearer {token}"}


def _as_steward():
    """Run a block as a steward (trust >= 0.9) without building a vouch chain."""
    from app.auth.middleware import require_steward
    from app.auth.models import User
    from datetime import datetime
    app.dependency_overrides[require_steward] = lambda: User(id="steward-1", name="steward", created_at=datetime.now())


def test_list_agents():
    """Test GET /agents endpoint"""
    print("\n=== Test 1: GET /agents ===")
    client = TestClient(app)

    assert client.get("/agents").status_code == 401
    response = client.get("/agents", headers=_member_headers(client))
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"

    data = response.json()
    assert "agents" in data, "Response should contain 'agents' field"
    agent_ids = [agent["id"] for agent in data["agents"]]
    assert "mutual-aid-matchmaker" in agent_ids, "Should include mutual-aid-matchmaker"

    print(f"✓ Found {len(data['agents'])} agents")
    print(f"✓ Agents: {', '.join(agent_ids)}")
    return True


def test_run_agent():
    """Test POST /agents/{agent_name}/run endpoint"""
    print("\n=== Test 2: POST /agents/mutual-aid-matchmaker/run ===")
    client = TestClient(app)

    # Running an agent is a steward action
    member = client.post("/agents/mutual-aid-matchmaker/run", json={},
                         headers={**_csrf_headers(client), **_member_headers(client)})
    assert member.status_code == 403
    _as_steward()
    try:
        response = client.post(
            "/agents/mutual-aid-matchmaker/run",
            json={},
            headers=_csrf_headers(client),
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"

    data = response.json()
    assert "agent_name" in data, "Response should contain 'agent_name'"
    assert "proposals" in data, "Response should contain 'proposals'"
    assert data["agent_name"] == "mutual-aid-matchmaker"

    print(f"✓ Agent executed: {data['agent_name']}")
    print(f"✓ Generated {len(data['proposals'])} proposals")

    # Verify proposal structure
    if len(data["proposals"]) > 0:
        proposal = data["proposals"][0]
        required_fields = [
            "id", "agent_name", "proposal_type", "title", "explanation",
            "inputs_used", "constraints", "data", "requires_approval",
            "approvals", "approval_reasons", "status", "created_at"
        ]

        for field in required_fields:
            assert field in proposal, f"Proposal should contain '{field}' field"

        print(f"✓ First proposal: {proposal['title']}")
        print(f"✓ Explanation: {proposal['explanation']}")
        print(f"✓ Requires approval from: {proposal['requires_approval']}")
        print(f"✓ Status: {proposal['status']}")

    return True


def test_list_proposals():
    """Test GET /agents/proposals endpoint"""
    print("\n=== Test 3: GET /agents/proposals ===")
    client = TestClient(app)

    # First run an agent to generate proposals (steward action)
    _as_steward()
    try:
        client.post(
            "/agents/mutual-aid-matchmaker/run",
            json={},
            headers=_csrf_headers(client),
        )
    finally:
        app.dependency_overrides.clear()

    # Proposals involve people's needs: anonymous listing is refused...
    assert client.get("/agents/proposals").status_code == 401

    # ...and an authenticated user sees the proposals that involve them
    token = register_user(client, f"proposal-viewer-{__import__('uuid').uuid4().hex[:8]}")
    response = client.get("/agents/proposals", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"

    data = response.json()
    assert "proposals" in data, "Response should contain 'proposals'"
    assert "total" in data, "Response should contain 'total'"

    print(f"✓ Listed {data['total']} proposals")
    return True


def test_get_agent_settings():
    """Test GET /agents/settings/{agent_name} endpoint"""
    print("\n=== Test 4: GET /agents/settings/mutual-aid-matchmaker ===")
    client = TestClient(app)

    assert client.get("/agents/settings/mutual-aid-matchmaker").status_code == 401
    response = client.get("/agents/settings/mutual-aid-matchmaker", headers=_member_headers(client))
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"

    data = response.json()
    assert "agent_name" in data, "Response should contain 'agent_name'"
    assert "config" in data, "Response should contain 'config'"

    print(f"✓ Agent: {data['agent_name']}")
    print(f"✓ Config: {data['config']}")
    return True


def test_approve_proposal():
    """Test POST /agents/proposals/{proposal_id}/approve endpoint"""
    print("\n=== Test 5: POST /agents/proposals/{proposal_id}/approve ===")
    client = TestClient(app)

    # GAP-42: approval requires an authenticated user
    register_response = client.post("/auth/register", json={"name": f"mock-test-approver-{__import__('uuid').uuid4().hex[:8]}", "password": "correct horse battery staple"})
    assert register_response.status_code == 200, f"Expected 200, got {register_response.status_code}"
    session_token = register_response.json()["token"]
    approver_id = register_response.json()["user"]["id"]
    auth_headers = {"Authorization": f"Bearer {session_token}"}

    # Store a real pending proposal through the same persistence layer the API uses
    # (agent-generated proposals depend on live offer/need data, which is not
    # available in this offline test)
    proposal = Proposal(
        agent_name="mutual-aid-matchmaker",
        proposal_type=ProposalType.MATCH,
        title="Mock match proposal",
        explanation="Proposal stored for the approval API test",
        inputs_used=["bundle:mock-offer", "bundle:mock-need"],
        constraints=[],
        data={},
        requires_approval=[approver_id],
    )
    asyncio.run(approval_tracker.store_proposal(proposal))

    # Find the stored proposal through the public API
    list_response = client.get("/agents/proposals", headers=auth_headers)
    assert list_response.status_code == 200, f"Expected 200, got {list_response.status_code}"
    stored = [p for p in list_response.json()["proposals"] if p["proposal_id"] == proposal.proposal_id]
    assert stored, "Stored proposal should be listed by GET /agents/proposals"
    proposal_id = stored[0]["proposal_id"]

    # Approve the proposal (CSRF token + auth token required)
    response = client.post(
        f"/agents/proposals/{proposal_id}/approve",
        json={"user_id": proposal.requires_approval[0], "approved": True, "reason": "Test approval"},
        headers={**_csrf_headers(client), **auth_headers},
    )
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"

    data = response.json()
    print(f"✓ Approved proposal: {proposal_id}")
    print(f"✓ Status: {data['status']}")
    return True


def main():
    """Run all tests"""
    print("=" * 60)
    print("Agent API Mock Tests (using TestClient)")
    print("=" * 60)

    tests = [
        ("List Agents", test_list_agents),
        ("Run Agent", test_run_agent),
        ("List Proposals", test_list_proposals),
        ("Get Agent Settings", test_get_agent_settings),
        ("Approve Proposal", test_approve_proposal),
    ]

    passed = 0
    failed = 0

    for test_name, test_func in tests:
        try:
            if test_func():
                passed += 1
            else:
                failed += 1
                print(f"❌ Test failed: {test_name}")
        except Exception as e:
            failed += 1
            print(f"❌ Test failed: {test_name}")
            print(f"   Error: {e}")
            import traceback
            traceback.print_exc()

    print("\n" + "=" * 60)
    print(f"Results: {passed} passed, {failed} failed")
    if failed == 0:
        print("✅ All tests passed!")
    else:
        print("❌ Some tests failed")
    print("=" * 60)

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
