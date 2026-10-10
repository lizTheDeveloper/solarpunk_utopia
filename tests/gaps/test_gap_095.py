"""
GAP-095 acceptance test: the real network-touching code must be exercised.

The triage found that every mesh test bypassed the real code paths:
- NetworkMonitor._get_network_info / _get_ssid / _get_ip_info (subprocess
  detection) were never invoked by any test.
- _monitor_loop was untested.
- ModeDetector's real lsmod/ip/batctl subprocess path was patched out.
- SyncOrchestrator._pull_bundles/_push_bundles (real DTN HTTP) were replaced
  by AsyncMocks, so the /sync/pull and /sync/push endpoints were never hit.

This test drives those real paths:
(a) _get_network_info with ONLY subprocess.run patched at the OS level
    (canned termux-wifi-connectioninfo JSON + `ip addr show` + `ip route show`
    output).
(b) _monitor_loop running end-to-end and detecting a real AP transition.
(c) _pull_bundles/_push_bundles talking to real in-test DTN HTTP servers over
    real sockets (no httpx mocks, no product-code patching).
(d) ModeDetector.check_mode_a with the real lsmod/ip/batctl parsing path.

Only the OS boundary (subprocess.run) and the remote DTN nodes (HTTP servers)
are faked; every line of product code under test executes unmodified.
"""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs

import pytest

from mesh_network.bridge_node.services.network_monitor import (
    NetworkMonitor,
    NetworkInfo,
    NetworkStatus,
)
from mesh_network.bridge_node.services.mode_detector import ModeDetector, MeshMode
from mesh_network.bridge_node.services.sync_orchestrator import (
    SyncOrchestrator,
    SyncStatus,
)

from datetime import datetime, timezone


# ---------------------------------------------------------------------------
# Canned OS output (the only OS-level fake: subprocess.run)
# ---------------------------------------------------------------------------

OS_STATE = {
    "ssid": "SolarpunkGarden",
    "batman_loaded": True,
}


def _reset_os_state():
    OS_STATE["ssid"] = "SolarpunkGarden"
    OS_STATE["batman_loaded"] = True


@pytest.fixture(autouse=True)
def _os_state():
    _reset_os_state()
    yield
    _reset_os_state()


IP_ADDR_SHOW = (
    "1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN group default qlen 1000\n"
    "    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00\n"
    "    inet 127.0.0.1/8 scope host lo\n"
    "       valid_lft forever preferred_lft forever\n"
    "2: wlan0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc mq state UP group default qlen 1000\n"
    "    link/ether 52:54:00:12:34:56 brd ff:ff:ff:ff:ff:ff\n"
    "    inet 10.44.1.42/24 metric 600 brd 10.44.1.255 scope dynamic noprefixroute wlan0\n"
    "    inet6 fe80::5054:ff:fe12:3456/64 scope link noprefixroute\n"
    "       valid_lft forever preferred_lft forever\n"
)

IP_ADDR_SHOW_NO_WIFI = (
    "1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN group default qlen 1000\n"
    "    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00\n"
    "    inet 127.0.0.1/8 scope host lo\n"
    "       valid_lft forever preferred_lft forever\n"
    "2: wlan0: <BROADCAST,MULTICAST> mtu 1500 qdisc mq state DOWN group default qlen 1000\n"
    "    link/ether 52:54:00:12:34:56 brd ff:ff:ff:ff:ff:ff\n"
)

IP_ROUTE_SHOW = (
    "default via 10.44.1.1 dev wlan0 proto static metric 600 \n"
    "    inet 10.44.1.1 \n"
)

LSMOD_WITH_BATMAN = (
    "Module                  Size  Used by\n"
    "nf_conntrack          180224  3 nf_nat,nf_tables\n"
    "batman_adv            65536  0\n"
    "batman-adv dependencies: batman_adv\n"
)

LSMOD_WITHOUT_BATMAN = (
    "Module                  Size  Used by\n"
    "nf_conntrack          180224  3 nf_nat,nf_tables\n"
)

IP_LINK_SHOW_WITH_BAT0 = (
    "1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default \n"
    "    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00\n"
    "2: wlan0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc mq state UP mode DORMANT group default qlen 1000\n"
    "    link/ether 52:54:00:12:34:56 brd ff:ff:ff:ff:ff:ff\n"
    "3: bat0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group default qlen 1000\n"
    "    link/ether aa:bb:cc:dd:ee:00 brd ff:ff:ff:ff:ff:ff\n"
)

IP_LINK_SHOW_BAT0_UP = (
    "3: bat0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group default qlen 1000\n"
    "    link/ether aa:bb:cc:dd:ee:00 brd ff:ff:ff:ff:ff:ff\n"
)

BATCTL_VERSION = "batctl: batman-adv 0.14.2 (compatibility version >= 0.3)\n"

BATCTL_NEIGHBORS = (
    "02:00:00:00:00:01, VISIBILITY: 2147483647, TQ: 200, 1 hops away\n"
    "02:00:00:00:00:02, VISIBILITY: 2147483647, TQ: 100, 2 hops away\n"
)


def fake_subprocess_run(cmd, *args, **kwargs):
    """Canned stand-in for the OS command execution boundary."""
    name = cmd[0] if cmd else ""

    if name == "termux-wifi-connectioninfo":
        if OS_STATE["ssid"]:
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"ssid": OS_STATE["ssid"], "bssid": "00:11:22:33:44:55"}),
                stderr="",
            )
        return SimpleNamespace(returncode=1, stdout="", stderr="not connected")

    if name.endswith("airport"):
        # airport(8) is absent on modern macOS
        raise FileNotFoundError(2, "No such file or directory", "airport")

    if name == "iwgetid":
        return SimpleNamespace(returncode=1, stdout="", stderr="not associated")

    if cmd == ["ip", "addr", "show"]:
        if OS_STATE["ssid"]:
            return SimpleNamespace(returncode=0, stdout=IP_ADDR_SHOW, stderr="")
        return SimpleNamespace(returncode=0, stdout=IP_ADDR_SHOW_NO_WIFI, stderr="")

    if cmd == ["ip", "route", "show"]:
        if OS_STATE["ssid"]:
            return SimpleNamespace(returncode=0, stdout=IP_ROUTE_SHOW, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    if cmd == ["lsmod"]:
        out = LSMOD_WITH_BATMAN if OS_STATE["batman_loaded"] else LSMOD_WITHOUT_BATMAN
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    if cmd == ["ip", "link", "show"]:
        return SimpleNamespace(returncode=0, stdout=IP_LINK_SHOW_WITH_BAT0, stderr="")

    if cmd[:3] == ["ip", "link", "show"]:
        return SimpleNamespace(returncode=0, stdout=IP_LINK_SHOW_BAT0_UP, stderr="")

    if cmd == ["batctl", "-v"]:
        return SimpleNamespace(returncode=0, stdout=BATCTL_VERSION, stderr="")

    if cmd[:2] == ["batctl", "meshif"]:
        return SimpleNamespace(returncode=0, stdout=BATCTL_NEIGHBORS, stderr="")

    # Anything else: behave like a command that is not installed
    raise FileNotFoundError(2, "No such file or directory", name)


# ---------------------------------------------------------------------------
# (a) Real network detection path: only subprocess.run is patched
# ---------------------------------------------------------------------------


class TestRealNetworkDetection:
    """NetworkMonitor._get_network_info must work from OS-level output alone."""

    @pytest.mark.asyncio
    async def test_get_network_info_parses_real_os_output(self):
        monitor = NetworkMonitor(poll_interval=5.0)

        with _patch_subprocess():
            info = await monitor._get_network_info()

        assert info.ssid == "SolarpunkGarden"
        assert info.island_id == "garden"
        assert info.status == NetworkStatus.CONNECTED
        assert info.ip_address == "10.44.1.42"
        assert info.subnet == "/24"
        assert info.gateway == "10.44.1.1"
        assert info.is_solarpunk_network() is True

    @pytest.mark.asyncio
    async def test_get_network_info_reports_disconnect_honestly(self):
        """When no detection command succeeds, the result must be an honest
        disconnected state - never a fabricated network."""
        monitor = NetworkMonitor(poll_interval=5.0)

        with _patch_subprocess(no_wifi=True):
            info = await monitor._get_network_info()

        assert info.ssid is None
        assert info.ip_address is None
        assert info.gateway is None
        assert info.island_id is None
        assert info.status == NetworkStatus.DISCONNECTED

    @pytest.mark.asyncio
    async def test_monitor_loop_detects_real_ap_transition(self):
        """The full _monitor_loop (real detection every poll) must fire the
        AP-transition callback when the SSID really changes."""
        monitor = NetworkMonitor(poll_interval=0.02)
        transitions = []

        def on_transition(old: NetworkInfo, new: NetworkInfo):
            transitions.append((old.ssid, new.ssid))

        monitor.on_ap_transition = on_transition

        with _patch_subprocess():
            await monitor.start()
            try:
                deadline = time.monotonic() + 5
                while (
                    monitor.current_network is None
                    or monitor.current_network.ssid != "SolarpunkGarden"
                ) and time.monotonic() < deadline:
                    await asyncio.sleep(0.01)

                OS_STATE["ssid"] = "SolarpunkKitchen"

                deadline = time.monotonic() + 5
                while not transitions and time.monotonic() < deadline:
                    await asyncio.sleep(0.01)
            finally:
                await monitor.stop()

        assert ("SolarpunkGarden", "SolarpunkKitchen") in transitions
        assert monitor.current_network.island_id == "kitchen"
        assert monitor.get_current_island() == "kitchen"


class _patch_subprocess:
    """Patch subprocess.run (the OS boundary) and nothing else."""

    def __init__(self, no_wifi: bool = False):
        self.no_wifi = no_wifi
        self._prev_ssid = OS_STATE["ssid"]

    def __enter__(self):
        import subprocess as _sp
        import unittest.mock as _mock
        self._mock = _mock.patch.object(_sp, "run", side_effect=fake_subprocess_run)
        self._mock.start()
        if self.no_wifi:
            OS_STATE["ssid"] = ""
        return self

    def __exit__(self, *exc):
        self._mock.stop()
        OS_STATE["ssid"] = self._prev_ssid
        return False


# ---------------------------------------------------------------------------
# (c) Real DTN HTTP: in-test DTN nodes speaking real HTTP over real sockets
# ---------------------------------------------------------------------------

BUNDLE_1 = {
    "bundle_id": "bundle:carrot-seed-order",
    "payload": "carry-for:harbor",
    "priority": 0,
}
BUNDLE_2 = {
    "bundle_id": "bundle:tool-lend",
    "payload": "carry-for:mill",
    "priority": 0,
}


class FakeDTNNode:
    """A real HTTP server implementing the DTN node sync endpoints
    (GET /sync/pull, POST /sync/push) with store-and-forward semantics.

    This stands in for a *remote* DTN node (hardware/network we cannot reach
    in-test). The bridge product code talks to it over real TCP/HTTP.
    """

    def __init__(self, host: str, port: int, queued_bundles=None):
        self.pulls = []  # (path, query) of GET /sync/pull requests
        self.pushes = []  # bodies of POST /sync/push requests
        self.inbox = list(queued_bundles or [])

        node = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send_json(self, obj):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path != "/sync/pull":
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                node.pulls.append((parsed.path, query))
                max_bundles = int(query.get("max_bundles", 100))
                self._send_json({"bundles": node.inbox[:max_bundles]})

            def do_POST(self):
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"[]")
                if parsed.path != "/sync/push":
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                node.pushes.append(body)
                node.inbox.extend(body)
                self._send_json({"accepted": len(body), "bundle_ids": [b.get("bundle_id") for b in body]})

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def island_dtn_node():
    """The new island's DTN node. The product code hardcodes DTN nodes on
    port 8000 (http://<gateway>:8000), so this binds 127.0.0.1:8000."""
    node = FakeDTNNode("127.0.0.1", 8000, queued_bundles=[BUNDLE_1, BUNDLE_2])
    node.start()
    yield node
    node.stop()


@pytest.fixture
def local_dtn_node():
    """Our own DTN node (addressable via dtn_base_url)."""
    node = FakeDTNNode("127.0.0.1", 0)
    node.start()
    yield node
    node.stop()


def _kitchen_network(gateway: str) -> NetworkInfo:
    return NetworkInfo(
        ssid="SolarpunkKitchen",
        bssid="00:11:22:33:44:66",
        ip_address="10.44.2.42",
        gateway=gateway,
        subnet="/24",
        island_id="kitchen",
        status=NetworkStatus.CONNECTED,
        timestamp=datetime.now(timezone.utc),
    )


def _garden_network(gateway: str) -> NetworkInfo:
    return NetworkInfo(
        ssid="SolarpunkGarden",
        bssid="00:11:22:33:44:55",
        ip_address="10.44.1.42",
        gateway=gateway,
        subnet="/24",
        island_id="garden",
        status=NetworkStatus.CONNECTED,
        timestamp=datetime.now(timezone.utc),
    )


class TestRealDtnSync:
    """_pull_bundles/_push_bundles must actually speak HTTP to a DTN node."""

    @pytest.mark.asyncio
    async def test_pull_bundles_over_real_http(self, island_dtn_node, local_dtn_node):
        orch = SyncOrchestrator(
            dtn_base_url=f"http://127.0.0.1:{local_dtn_node.port}",
            sync_timeout=10,
        )
        received = await orch._pull_bundles(_kitchen_network("127.0.0.1"))

        # Bundles were really fetched from the island node's GET /sync/pull
        assert received == 2
        assert len(island_dtn_node.pulls) == 1
        path, query = island_dtn_node.pulls[0]
        assert path == "/sync/pull"
        assert query.get("peer_is_local") == "true"

        # Received bundles were really stored on our own node via POST
        assert local_dtn_node.pushes == [[BUNDLE_1, BUNDLE_2]]

    @pytest.mark.asyncio
    async def test_push_bundles_over_real_http(self, island_dtn_node, local_dtn_node):
        orch = SyncOrchestrator(
            dtn_base_url=f"http://127.0.0.1:{local_dtn_node.port}",
            sync_timeout=10,
        )
        # Seed our local forwarding queue (as _pull_bundles would)
        local_dtn_node.inbox.extend([BUNDLE_1, BUNDLE_2])

        sent = await orch._push_bundles(_kitchen_network("127.0.0.1"))

        # The 'accepted' count from the real HTTP response is what's reported
        assert sent == 2
        # Bundles were really POSTed to the island node
        assert island_dtn_node.pushes == [[BUNDLE_1, BUNDLE_2]]

    @pytest.mark.asyncio
    async def test_sync_on_ap_transition_end_to_end_over_real_http(
        self, island_dtn_node, local_dtn_node
    ):
        orch = SyncOrchestrator(
            dtn_base_url=f"http://127.0.0.1:{local_dtn_node.port}",
            sync_timeout=10,
        )
        sync_op = await orch.sync_on_ap_transition(
            _garden_network("127.0.0.1"), _kitchen_network("127.0.0.1")
        )

        assert sync_op.status == SyncStatus.COMPLETED
        assert sync_op.island_id == "kitchen"
        assert sync_op.bundles_received == 2
        assert sync_op.bundles_sent == 2

        stats = await orch.get_sync_stats()
        assert stats["total_syncs"] == 1
        assert stats["completed_syncs"] == 1
        assert stats["total_bundles_received"] == 2
        assert stats["total_bundles_sent"] == 2


# ---------------------------------------------------------------------------
# (d) Real mode-detection subprocess path
# ---------------------------------------------------------------------------


class TestRealModeDetection:
    """ModeDetector.check_mode_a must work from real lsmod/ip/batctl output."""

    @pytest.mark.asyncio
    async def test_check_mode_a_with_batman_operational(self):
        detector = ModeDetector(check_interval=30.0)

        with _patch_subprocess():
            status = await detector.check_mode_a()

        assert status.mode == MeshMode.MODE_A
        assert status.available is True
        assert status.batman_interface == "bat0"
        assert "0.14.2" in (status.batman_version or "")
        assert status.mesh_peers == 2

    @pytest.mark.asyncio
    async def test_mode_a_fallback_to_c_when_module_disappears(self):
        detector = ModeDetector(check_interval=30.0)

        with _patch_subprocess():
            up_status = await detector.check_mode_a()
        assert up_status.available is True
        await detector._handle_mode_change(up_status)
        assert detector.get_current_mode() == MeshMode.MODE_A
        assert detector.is_mode_a_available() is True

        OS_STATE["batman_loaded"] = False
        with _patch_subprocess():
            down_status = await detector.check_mode_a()
        assert down_status.available is False
        await detector._handle_mode_change(down_status)
        assert detector.get_current_mode() == MeshMode.MODE_C
        assert detector.mode_a_failures == 1
