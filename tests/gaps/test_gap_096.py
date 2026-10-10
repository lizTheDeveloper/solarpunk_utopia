"""
GAP-096 acceptance test: a hard failure of the bridge's local DTN node must
be reported as a FAILED sync, not a successful one with 0 bundles.

Root cause under test: `_get_local_forwarding_bundles` swallowed the
exception from its local DTN query (`except ...: return []`). The caller
`_push_bundles` then treated the empty list as a normal state
("No bundles to forward" -> return 0), so `sync_on_ap_transition` recorded
the sync as COMPLETED with bundles_sent=0 - a false success that kept
sync stats (success_rate) misleadingly high.

This test uses real HTTP, no httpx mocks:
- the new island's DTN node is a real server on 127.0.0.1:8000 (the port
  the product code hardcodes for gateway nodes) whose GET /sync/pull
  returns an empty bundle list, so the pull step passes;
- the local DTN node (dtn_base_url) points at a port with nothing
  listening, so the local forwarding query in
  `_get_local_forwarding_bundles` raises httpx.ConnectError - for real.

Expected: sync_op.status is SyncStatus.FAILED and error_message is
non-empty. Before the fix the exception was swallowed and the sync
completed as COMPLETED with bundles_sent=0.
"""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest

from datetime import datetime, timezone

from mesh_network.bridge_node.services.network_monitor import NetworkInfo, NetworkStatus
from mesh_network.bridge_node.services.sync_orchestrator import SyncOrchestrator, SyncStatus


def _closed_port() -> int:
    """A localhost port with nothing listening (connection refused)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _assert_port_is_closed(port: int):
    """Sanity: the 'local DTN node' must genuinely be unreachable."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pytest.fail(f"port {port} unexpectedly accepting connections; test is invalid")
    except (ConnectionRefusedError, OSError):
        pass


class _IslandDTNHandler(BaseHTTPRequestHandler):
    """Real-HTTP stand-in for the new island's DTN node.

    GET /sync/pull always returns an empty bundle list: the pull step of
    the sync succeeds with nothing to receive, so the only HTTP failure in
    the sync is the local forwarding query (exactly the scenario under test).
    """

    pull_requests = 0

    def log_message(self, *args):
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path != "/sync/pull":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        _IslandDTNHandler.pull_requests += 1
        body = json.dumps({"bundles": []}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _kitchen_network() -> NetworkInfo:
    return NetworkInfo(
        ssid="SolarpunkKitchen",
        bssid="00:11:22:33:44:66",
        ip_address="10.44.2.42",
        gateway="127.0.0.1",
        subnet="/24",
        island_id="kitchen",
        status=NetworkStatus.CONNECTED,
        timestamp=datetime.now(timezone.utc),
    )


def _garden_network() -> NetworkInfo:
    return NetworkInfo(
        ssid="SolarpunkGarden",
        bssid="00:11:22:33:44:55",
        ip_address="10.44.1.42",
        gateway="127.0.0.1",
        subnet="/24",
        island_id="garden",
        status=NetworkStatus.CONNECTED,
        timestamp=datetime.now(timezone.utc),
    )


@pytest.mark.asyncio
async def test_local_dtn_outage_reports_failed_sync():
    """Local DTN node down (connect error on the local forwarding query)
    while the island pull succeeds -> the sync must be FAILED with a
    non-empty error message, not COMPLETED with bundles_sent=0."""
    _IslandDTNHandler.pull_requests = 0
    island_server = ThreadingHTTPServer(("127.0.0.1", 8000), _IslandDTNHandler)
    island_thread = threading.Thread(target=island_server.serve_forever, daemon=True)
    island_thread.start()

    local_dtn_port = _closed_port()
    _assert_port_is_closed(local_dtn_port)

    orchestrator = SyncOrchestrator(
        dtn_base_url=f"http://127.0.0.1:{local_dtn_port}",
        sync_timeout=10,
    )

    try:
        sync_op = await orchestrator.sync_on_ap_transition(
            _garden_network(), _kitchen_network()
        )
    finally:
        island_server.shutdown()
        island_server.server_close()

    # The island pull step really happened and succeeded (empty island)
    assert _IslandDTNHandler.pull_requests == 1
    assert sync_op.bundles_received == 0

    # The swallowed local-DTN failure must surface as a failed sync
    assert sync_op.status is SyncStatus.FAILED
    assert sync_op.error_message
    assert (
        "refused" in sync_op.error_message.lower()
        or "connect" in sync_op.error_message.lower()
    ), f"error message should describe the connection failure, got: {sync_op.error_message!r}"

    # And the misleading success-rate must reflect the failure
    stats = await orchestrator.get_sync_stats()
    assert stats["failed_syncs"] == 1
    assert stats["success_rate"] == 0.0
