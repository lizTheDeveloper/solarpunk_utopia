"""GAP-162: Agent bulk settings endpoint not persisted / inconsistent.

A setting saved through PUT /agents/settings/{name} is honoured by the
per-agent GET but the bulk GET /agents/settings must return the same
effective config for that agent, and agents with no saved row must still
appear with their AgentConfig defaults.

Acceptance (from triage): PUT /agents/settings/mutual-aid-matchmaker with
{"enabled": false} -> 200; GET /agents/settings reports enabled == False
for that agent; the bulk config equals the individual config for the same
agent; an agent never PUT'd appears with its class-default config.
"""
from .agent_api_helpers import STEWARD, agent_api, auth_header, steward_trust


def test_bulk_reports_saved_disabled_flag(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]

    put = client.put(
        "/agents/settings/mutual-aid-matchmaker",
        json={"enabled": False},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    got = client.get("/agents/settings", headers=auth_header(STEWARD[1]))
    assert got.status_code == 200, got.text
    assert (
        got.json()["mutual-aid-matchmaker"]["config"]["enabled"] is False
    )


def test_bulk_config_matches_individual_config(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]

    put = client.put(
        "/agents/settings/mutual-aid-matchmaker",
        json={"enabled": False, "check_interval_seconds": 120},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    bulk = client.get("/agents/settings", headers=auth_header(STEWARD[1]))
    assert bulk.status_code == 200, bulk.text
    individual = client.get(
        "/agents/settings/mutual-aid-matchmaker", headers=auth_header(STEWARD[1])
    )
    assert individual.status_code == 200, individual.text

    bulk_cfg = bulk.json()["mutual-aid-matchmaker"]["config"]
    individual_cfg = individual.json()["config"]
    assert bulk_cfg == individual_cfg, (
        f"bulk and individual endpoints disagree: {bulk_cfg} != {individual_cfg}"
    )


def test_untouched_agent_shows_class_defaults(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]

    got = client.get("/agents/settings", headers=auth_header(STEWARD[1]))
    assert got.status_code == 200, got.text

    cfg = got.json()["perishables-dispatcher"]["config"]
    assert cfg == {
        "enabled": True,
        "check_interval_seconds": 300,
        "proposal_ttl_hours": 72,
        "auto_approve": False,
    }
