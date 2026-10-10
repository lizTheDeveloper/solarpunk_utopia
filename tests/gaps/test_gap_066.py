"""GAP-066: Agent stats 'enabled' still hardcoded.

GET /agents/stats and GET /agents/stats/{agent_name} reported "enabled" from a
hardcoded expression (``True if name != "inventory-agent" else False``)
instead of the persisted agent settings, so disabling an agent via
PUT /agents/settings/{agent_name} was not reflected in the stats endpoints.

Acceptance (from triage): after
PUT /agents/settings/commons-router {"enabled": false},
GET /agents/stats/commons-router and GET /agents/stats both report
enabled == False.
"""
import pytest

from .agent_api_helpers import STEWARD, agent_api, auth_header, steward_trust


@pytest.fixture
def client(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    return agent_api["client"]


def test_disabled_agent_reported_disabled_in_stats(client):
    put = client.put(
        "/agents/settings/commons-router",
        json={"enabled": False},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    one = client.get(
        "/agents/stats/commons-router", headers=auth_header(STEWARD[1])
    )
    assert one.status_code == 200, one.text
    assert one.json()["stats"]["enabled"] is False

    all_stats = client.get("/agents/stats", headers=auth_header(STEWARD[1]))
    assert all_stats.status_code == 200, all_stats.text
    assert all_stats.json()["commons-router"]["stats"]["enabled"] is False


def test_enabled_agent_still_reported_enabled(client):
    all_stats = client.get("/agents/stats", headers=auth_header(STEWARD[1]))
    assert all_stats.status_code == 200, all_stats.text
    # No settings saved: each agent reports its own class default.
    assert all_stats.json()["mutual-aid-matchmaker"]["stats"]["enabled"] is True
    # inventory-agent is opt-in (class default enabled=False)
    assert all_stats.json()["inventory-agent"]["stats"]["enabled"] is False


def test_stats_require_authentication(client):
    assert client.get("/agents/stats").status_code == 401
    assert client.get("/agents/stats/commons-router").status_code == 401
