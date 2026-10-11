"""GAP-161 acceptance test: mycelial health endpoints are authenticated AND
their storage I/O-error figure is a real measurement, not a hardcoded value.

Auth (401 anonymous / 200 with a valid session) is already enforced by the
auth wall; those checks below are regression guards. The behaviour that was
still fake: on Linux/Android nodes get_storage_health always reported
"io_errors": 0 from a placeholder function that reads nothing, so a node
with a failing disk reported "no I/O errors". Now:

- storage I/O errors come from a small, replaceable source interface
  (default: the kernel ring buffer via dmesg)
- when no real source can read errors, the endpoint says so honestly
  (io_errors: null, io_errors_source: "unavailable") instead of inventing 0
- a measured error count still drives the health status (critical > threshold)
"""

from datetime import datetime, timedelta, UTC

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.mycelial_health import get_health_monitor
from app.services.mycelial_health_monitor_service import MycelialHealthMonitorService
from tests.gaps.helpers import seed_app_db

ALICE = "alice"


class FakeIOErrorSource:
    """In-test fake of the IO-error source interface (the only fake used)."""

    name = "fake"

    def __init__(self, value):
        self._value = value

    def read(self):
        return self._value


@pytest.fixture()
def client(tmp_path, monkeypatch):
    auth_db = str(tmp_path / "auth.db")
    tokens = seed_app_db(auth_db, members=(ALICE,))
    monkeypatch.setenv("DB_PATH", auth_db)
    c = TestClient(app)
    c.post("/auth/csrf-token")  # cookie kept in the client jar
    try:
        yield c, tokens
    finally:
        app.dependency_overrides.clear()


def auth_headers(client, tokens) -> dict:
    csrf = {"X-CSRF-Token": client.post("/auth/csrf-token").json()["csrf_token"]}
    return {**csrf, "Authorization": f"Bearer {tokens[ALICE]}"}


def test_anonymous_callers_are_rejected_on_every_endpoint(client):
    """Regression guard: the auth wall holds on this router."""
    c, tokens = client
    csrf = {"X-CSRF-Token": c.post("/auth/csrf-token").json()["csrf_token"]}

    for path in ("/report", "/battery", "/storage", "/temperature", "/network", "/recommendations"):
        r = c.get(f"/api/mycelial-health{path}", headers=csrf)
        assert r.status_code == 401, f"GET {path}: expected 401, got {r.status_code}"

    r = c.post("/api/mycelial-health/detect-outage", json=[], headers=csrf)
    assert r.status_code == 401, f"POST detect-outage: expected 401, got {r.status_code}"


def test_authenticated_full_report(client):
    """Positive control: a logged-in user gets the real local node report."""
    c, tokens = client
    r = c.get("/api/mycelial-health/report", headers=auth_headers(c, tokens))
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    body = r.json()
    for key in ("node_id", "battery", "storage", "temperature", "network", "overall_status"):
        assert key in body, f"missing key {key}"


def test_detect_outage_detects_a_real_cluster(client):
    """Positive control: 3 fresh reports on battery -> outage detected."""
    c, tokens = client
    now = datetime.now(UTC) - timedelta(minutes=1)
    reports = [
        {
            "node_id": f"node_{i}",
            "timestamp": now.isoformat(),
            "battery": {"available": True, "is_charging": False, "percent": 80 - i},
        }
        for i in range(3)
    ]
    r = c.post("/api/mycelial-health/detect-outage", json=reports, headers=auth_headers(c, tokens))
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    assert r.json()["detected"] is True
    assert r.json()["node_count"] == 3


def test_storage_reports_measured_io_errors_not_a_fake_zero(client, monkeypatch):
    """When a real source measures 12 I/O errors, the endpoint must say 12
    (today the Linux path hardcoded 0 no matter what)."""
    c, tokens = client
    monkeypatch.setitem(
        app.dependency_overrides,
        get_health_monitor,
        lambda: MycelialHealthMonitorService(io_error_source=FakeIOErrorSource(12)),
    )
    r = c.get("/api/mycelial-health/storage", headers=auth_headers(c, tokens))
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    body = r.json()
    assert body["io_errors"] == 12, f"expected measured io_errors=12, got {body['io_errors']}"
    assert body["health_status"] == "critical", body


def test_storage_says_unavailable_instead_of_inventing_zero(client, monkeypatch):
    """When no real source can read I/O errors, report that honestly."""
    c, tokens = client
    monkeypatch.setitem(
        app.dependency_overrides,
        get_health_monitor,
        lambda: MycelialHealthMonitorService(io_error_source=FakeIOErrorSource(None)),
    )
    r = c.get("/api/mycelial-health/storage", headers=auth_headers(c, tokens))
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    body = r.json()
    assert body["io_errors"] is None, f"expected honest null, got {body['io_errors']}"
    assert body["io_errors_source"] == "unavailable", body
    # Unknown I/O state must not by itself make storage "critical"
    assert body["health_status"] != "critical", body


def test_default_source_is_honest_on_this_host(client):
    """With the real default source (no fake), a host that cannot read the
    kernel log must report unavailability, never a fabricated 0."""
    c, tokens = client
    service = MycelialHealthMonitorService()
    health = service.get_storage_health()
    if health.get("io_errors") is not None:
        # dmesg was readable: the value must be a non-negative real count
        assert isinstance(health["io_errors"], int) and health["io_errors"] >= 0
        assert health["io_errors_source"] == "dmesg"
    else:
        assert health["io_errors_source"] == "unavailable"
