"""GAP-121 acceptance test: Bluetooth discovery must actually drive a radio scan.

Triage evidence (current code): the "Bluetooth fallback" resolved
``started: true`` without ever touching a Bluetooth API, ``bluetoothEnabled``
was hardcoded (false on Android, true in the web mock), and no peer could
ever be discovered via Bluetooth.

This test drives the public interface (the FastAPI ``/api/bluetooth/*``
routes exposing the discovery service) with an in-test fake of the small
BluetoothAdapter interface -- the Python analogue of the triage's "stubbed
BluetoothAdapter/BluetoothManager + Mockito verify":

- POST /api/bluetooth/discovery/start must actually initiate a scan on the
  adapter (the fake records the call, and a nearby device is reported
  found once the scan is running)
- the discovered device must then appear in GET /api/bluetooth/status
  ``discovered_peers``
- POST /api/bluetooth/discovery/stop must actually cancel the scan
- ``bluetooth_enabled`` must reflect the adapter's real enabled state
- with no radio at all (the default adapter), the API must honestly report
  backend "unavailable" and must not invent peers or a successful start
"""

from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.bluetooth import router as bluetooth_router
from app.auth.middleware import get_current_user
from app.auth.models import User
from app.services.bluetooth_discovery import (
    BluetoothDiscoveryService,
    BluetoothPeer,
    get_bluetooth_discovery_service,
)

FIXED_USER = User(
    id="bt-user",
    name="BT Caller",
    created_at=datetime.now(timezone.utc),
)

NEARBY = BluetoothPeer(address="AA:BB:CC:DD:EE:FF", name="neighbor-node", rssi=-55)


class FakeBluetoothAdapter:
    """In-test fake of the BluetoothAdapter interface.

    A radio that is available and, while a scan is running, finds NEARBY.
    start/stop calls are recorded so the tests can verify the service
    actually drove the radio (verify(adapter.startDiscovery()) and
    verify(adapter.stopDiscovery()) from the triage's acceptance criteria).
    """

    backend_name = "fake-radio"

    def __init__(self):
        self.enabled = True
        self.start_calls = 0
        self.stop_calls = 0
        self._callback = None

    def is_available(self) -> bool:
        return True

    def is_enabled(self) -> bool:
        return self.enabled

    def start_discovery(self, on_device_found) -> bool:
        self.start_calls += 1
        self._callback = on_device_found
        on_device_found(NEARBY)  # a nearby device is found once the scan runs
        return True

    def stop_discovery(self) -> None:
        self.stop_calls += 1
        self._callback = None


def make_client(service: BluetoothDiscoveryService) -> TestClient:
    test_app = FastAPI()
    test_app.include_router(bluetooth_router)
    test_app.dependency_overrides[get_current_user] = lambda: FIXED_USER
    test_app.dependency_overrides[get_bluetooth_discovery_service] = lambda: service
    return TestClient(test_app)


def test_start_discovery_actually_starts_a_scan():
    """start must initiate a real scan on the adapter, and status must
    report the adapter's real enabled state (not a hardcoded value)."""
    fake = FakeBluetoothAdapter()
    client = make_client(BluetoothDiscoveryService(adapter=fake))

    resp = client.post("/api/bluetooth/discovery/start")
    assert resp.status_code == 200, resp.text
    assert resp.json()["started"] is True

    assert fake.start_calls == 1, "a scan was never initiated on the radio"

    status = client.get("/api/bluetooth/status").json()
    assert status["bluetooth_enabled"] is True, "must reflect the real adapter state"
    assert status["discovering"] is True
    assert status["backend"] == "fake-radio"


def test_discovered_device_appears_in_discovered_peers():
    """After discovery of a nearby device, it must appear in
    status.discovered_peers (the triage: 'discoveredPeers increments')."""
    fake = FakeBluetoothAdapter()
    client = make_client(BluetoothDiscoveryService(adapter=fake))

    before = client.get("/api/bluetooth/status").json()["discovered_peers"]
    assert before == []

    resp = client.post("/api/bluetooth/discovery/start")
    assert resp.status_code == 200, resp.text

    peers = client.get("/api/bluetooth/status").json()["discovered_peers"]
    assert [p["address"] for p in peers] == [NEARBY.address]
    assert peers[0]["name"] == "neighbor-node"
    assert peers[0]["rssi"] == NEARBY.rssi


def test_stop_discovery_cancels_the_scan():
    """stop must actually cancel the running scan on the adapter."""
    fake = FakeBluetoothAdapter()
    client = make_client(BluetoothDiscoveryService(adapter=fake))
    assert client.post("/api/bluetooth/discovery/start").status_code == 200
    assert fake.start_calls == 1

    resp = client.post("/api/bluetooth/discovery/stop")
    assert resp.status_code == 200, resp.text
    assert fake.stop_calls == 1, "the scan was never cancelled on the radio"

    status = client.get("/api/bluetooth/status").json()
    assert status["discovering"] is False
    # peers that were really observed remain visible
    assert [p["address"] for p in status["discovered_peers"]] == [NEARBY.address]


def test_stop_without_a_running_scan_is_honest():
    fake = FakeBluetoothAdapter()
    client = make_client(BluetoothDiscoveryService(adapter=fake))

    resp = client.post("/api/bluetooth/discovery/stop")
    assert resp.status_code == 200, resp.text
    assert resp.json()["stopped"] is False
    assert fake.stop_calls == 0, "no scan was running, so the radio was never touched"


def test_unavailable_radio_is_reported_honestly():
    """Default adapter (no radio on this host): status must say
    'unavailable', bluetooth_enabled false, and start must not claim
    success or invent peers."""
    client = make_client(BluetoothDiscoveryService())  # no adapter injected

    status = client.get("/api/bluetooth/status").json()
    assert status["backend"] == "unavailable"
    assert status["bluetooth_enabled"] is False
    assert status["discovering"] is False
    assert status["discovered_peers"] == []

    resp = client.post("/api/bluetooth/discovery/start")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["started"] is False
    assert body["reason"] == "bluetooth_unavailable"
    assert body["status"]["discovering"] is False
    assert body["status"]["discovered_peers"] == [], "no phantom peer may be invented"


def test_disabled_radio_is_not_started_and_reported_disabled():
    """A radio that is present but switched off: no scan may be started
    and bluetooth_enabled must report the real (off) state."""
    fake = FakeBluetoothAdapter()
    fake.enabled = False
    client = make_client(BluetoothDiscoveryService(adapter=fake))

    resp = client.post("/api/bluetooth/discovery/start")
    assert resp.status_code == 200, resp.text
    assert resp.json()["started"] is False
    assert resp.json()["reason"] == "bluetooth_disabled"
    assert fake.start_calls == 0, "a scan cannot be started on an off radio"

    status = client.get("/api/bluetooth/status").json()
    assert status["bluetooth_enabled"] is False
    assert status["discovered_peers"] == []
