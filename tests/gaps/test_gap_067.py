"""GAP-067: Agent settings not loaded/used; PUT unauthenticated.

The run endpoints instantiated a fresh agent with class defaults and never
loaded the persisted settings, so an agent disabled via
PUT /agents/settings/{name} still ran and recorded an agent_runs row.

Acceptance (from triage):
- After PUT {enabled: false}, GET /agents/settings/{name} reflects it.
- POST /agents/run/commons-router creates 0 proposals or 4xx and leaves no
  agent_runs row.
- Unauthenticated PUT -> 401.
"""
import sqlite3

from .agent_api_helpers import (
    MEMBER,
    STEWARD,
    agent_api,
    auth_header,
    make_agent_api_db,
    steward_trust,
)


def test_unauthenticated_put_settings_refused(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]
    r = client.put(
        "/agents/settings/commons-router", json={"enabled": False}
    )
    assert r.status_code == 401


def test_settings_round_trip_reflected_in_individual_get(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]
    put = client.put(
        "/agents/settings/commons-router",
        json={"enabled": False},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    got = client.get(
        "/agents/settings/commons-router", headers=auth_header(STEWARD[1])
    )
    assert got.status_code == 200, got.text
    assert got.json()["config"]["enabled"] is False


def test_disabled_agent_run_refused_and_not_recorded(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]
    put = client.put(
        "/agents/settings/commons-router",
        json={"enabled": False},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    r = client.post("/agents/run/commons-router", headers=auth_header(STEWARD[1]))
    assert r.status_code == 409, r.text

    conn = sqlite3.connect(agent_api["db_path"])
    try:
        assert conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0
    finally:
        conn.close()


def test_disabled_agent_refused_on_alt_run_endpoint(agent_api, monkeypatch):
    steward_trust(monkeypatch)
    client = agent_api["client"]
    put = client.put(
        "/agents/settings/mutual-aid-matchmaker",
        json={"enabled": False},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    r = client.post(
        "/agents/mutual-aid-matchmaker/run", headers=auth_header(STEWARD[1])
    )
    assert r.status_code == 409, r.text


def test_enabled_agent_still_runs(agent_api, monkeypatch):
    """Disabling one agent must not disable the others."""
    steward_trust(monkeypatch)
    client = agent_api["client"]
    put = client.put(
        "/agents/settings/commons-router",
        json={"enabled": False},
        headers=auth_header(STEWARD[1]),
    )
    assert put.status_code == 200, put.text

    r = client.post(
        "/agents/run/mutual-aid-matchmaker", headers=auth_header(STEWARD[1])
    )
    assert r.status_code == 200, r.text
    assert r.json()["agent_name"] == "mutual-aid-matchmaker"


def test_low_trust_member_cannot_run_agent(agent_api):
    client = agent_api["client"]
    r = client.post("/agents/run/commons-router", headers=auth_header(MEMBER[1]))
    assert r.status_code == 403
