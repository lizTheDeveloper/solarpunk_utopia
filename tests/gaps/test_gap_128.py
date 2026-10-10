"""GAP-128: Bulk GET /agents/settings returns hardcoded defaults, not DB.

The bulk endpoint still carried the original TODO ('Load from
database/config file') and instantiated a fresh agent class per name, so
settings saved via PUT /agents/settings/{name} were silently ignored by
GET /agents/settings (the per-agent endpoint did honour them).

Acceptance (from triage): PUT /agents/settings/commons-router with
{"enabled": false, "check_interval_seconds": 999} -> 200; then
GET /agents/settings returns the saved values merged over class defaults
for that agent, and agents with no saved row keep their class defaults.
"""
from .agent_api_helpers import STEWARD, agent_api, auth_header, steward_trust


def test_bulk_settings_reflect_saved_values(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]

    put = client.put(
        "/agents/settings/commons-router",
        json={"enabled": False, "check_interval_seconds": 999},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    got = client.get("/agents/settings", headers=auth_header(STEWARD[1]))
    assert got.status_code == 200, got.text
    cfg = got.json()["commons-router"]["config"]
    assert cfg["enabled"] is False
    assert cfg["check_interval_seconds"] == 999
    # fields not included in the PUT keep the class defaults
    assert cfg["proposal_ttl_hours"] == 72
    assert cfg["auto_approve"] is False


def test_bulk_settings_defaults_for_untouched_agents(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]

    got = client.get("/agents/settings", headers=auth_header(STEWARD[1]))
    assert got.status_code == 200, got.text

    cfg = got.json()["mutual-aid-matchmaker"]["config"]
    assert cfg["enabled"] is True
    assert cfg["check_interval_seconds"] == 300
    assert cfg["proposal_ttl_hours"] == 72
    assert cfg["auto_approve"] is False

    # inventory-agent is opt-in: its class default is enabled=False
    inv = got.json()["inventory-agent"]["config"]
    assert inv["enabled"] is False


def test_bulk_settings_requires_authentication(agent_api):
    assert agent_api["client"].get("/agents/settings").status_code == 401
