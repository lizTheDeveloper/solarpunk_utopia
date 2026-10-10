"""GAP-172: Agent bulk settings endpoint uses defaults (duplicate of GAP-128).

Same root cause and evidence as GAP-128: GET /agents/settings carried the
placeholder ('# TODO: Load from database/config file') and returned the
in-code AgentConfig defaults, ignoring AgentSettingsRepository. The fix
landed with the GAP-128 commit (bulk endpoint reads
get_all_settings() merged over class defaults); this test locks in the
GAP-172 acceptance criteria so the duplicate cannot regress separately.
"""
from .agent_api_helpers import STEWARD, agent_api, auth_header, steward_trust


def test_bulk_settings_reflect_saved_disabled_and_interval(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]

    put = client.put(
        "/agents/settings/mutual-aid-matchmaker",
        json={"enabled": False, "check_interval_seconds": 60},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    got = client.get("/agents/settings", headers=auth_header(STEWARD[1]))
    assert got.status_code == 200, got.text
    cfg = got.json()["mutual-aid-matchmaker"]["config"]
    assert cfg["enabled"] is False
    assert cfg["check_interval_seconds"] == 60


def test_agent_without_saved_row_keeps_class_defaults(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]

    got = client.get("/agents/settings", headers=auth_header(STEWARD[1]))
    assert got.status_code == 200, got.text

    # education-pathfinder is never PUT in this test: class defaults only
    cfg = got.json()["education-pathfinder"]["config"]
    assert cfg == {
        "enabled": True,
        "check_interval_seconds": 300,
        "proposal_ttl_hours": 72,
        "auto_approve": False,
    }
