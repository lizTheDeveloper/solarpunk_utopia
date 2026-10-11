"""
Bluetooth discovery backend for mesh peer discovery (GAP-121).

The Android app's MeshNetworkPlugin claims a "Bluetooth fallback" for mesh
discovery. A scan cannot run without a radio, and this Python process on a
server has none, so the discovery *software path* lives here behind a small
adapter interface:

- BluetoothAdapter: the radio. Honest by contract -- is_enabled() reflects
  the real radio state, start_discovery() only returns True if a scan was
  actually begun, stop_discovery() actually cancels it.
- UnavailableBluetoothAdapter: the honest default for hosts with no radio.
  It never fakes an enabled state, a started scan, or a discovered device.
- BluetoothDiscoveryService: the public behaviour the API exposes -- start
  the scan, record nearby devices as discovered peers, cancel the scan, and
  report the adapter's real enabled state.

A platform that has a radio (e.g. the Android bridge) supplies a real
adapter; the service does not care which one it is.
"""

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Protocol

import structlog

logger = structlog.get_logger()


@dataclass
class BluetoothPeer:
    """A device observed during a Bluetooth scan."""

    address: str
    name: Optional[str] = None
    rssi: Optional[int] = None
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "address": self.address,
            "name": self.name,
            "rssi": self.rssi,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
        }


class BluetoothAdapter(Protocol):
    """Small interface to the Bluetooth radio.

    Implementations must be honest: is_available()/is_enabled() reflect the
    real radio state, start_discovery() returns True only if a scan was
    actually begun, and stop_discovery() actually cancels the running scan.
    """

    backend_name: str

    def is_available(self) -> bool:
        """True if this host has a working Bluetooth radio backend."""
        ...

    def is_enabled(self) -> bool:
        """True if the radio is switched on."""
        ...

    def start_discovery(self, on_device_found: Callable[[BluetoothPeer], None]) -> bool:
        """Begin a scan. on_device_found is called (possibly from another
        thread) for each device observed. Returns True only if the scan was
        actually started."""
        ...

    def stop_discovery(self) -> None:
        """Cancel the running scan."""
        ...


class UnavailableBluetoothAdapter:
    """Honest adapter for hosts with no Bluetooth radio (servers, CI).

    It never fakes an enabled state or a discovered device: status reports
    backend "unavailable" and the peer list stays empty.
    """

    backend_name = "unavailable"

    def is_available(self) -> bool:
        return False

    def is_enabled(self) -> bool:
        return False

    def start_discovery(self, on_device_found: Callable[[BluetoothPeer], None]) -> bool:
        logger.info("bluetooth_start_refused", reason="no bluetooth radio on this host")
        return False

    def stop_discovery(self) -> None:
        return None


class BluetoothDiscoveryService:
    """Runs Bluetooth discovery on top of a BluetoothAdapter and tracks
    the discovered peers."""

    MAX_DISCOVERED_PEERS = 128

    def __init__(self, adapter: Optional[BluetoothAdapter] = None):
        self._adapter = adapter if adapter is not None else UnavailableBluetoothAdapter()
        self._discovering = False
        self._peers: Dict[str, BluetoothPeer] = {}
        self._lock = threading.Lock()

    @property
    def adapter(self) -> BluetoothAdapter:
        return self._adapter

    def start_discovery(self) -> dict:
        """Start a scan on the radio, honestly reporting why it cannot be
        started (no radio / radio off / scan failed)."""
        with self._lock:
            already_running = self._discovering
        if already_running:
            return {"started": True, "reason": "already_running", "status": self.get_status()}

        if not self._adapter.is_available():
            reason = "bluetooth_unavailable"
        elif not self._adapter.is_enabled():
            reason = "bluetooth_disabled"
        else:
            reason = None

        if reason is not None:
            logger.info("bluetooth_start_refused", reason=reason)
            return {"started": False, "reason": reason, "status": self.get_status()}

        started = self._adapter.start_discovery(self._on_device_found)
        with self._lock:
            self._discovering = started
        if not started:
            logger.warning(
                "bluetooth_start_refused", reason="scan_failed", backend=self._adapter.backend_name
            )
            return {"started": False, "reason": "scan_failed", "status": self.get_status()}

        logger.info("bluetooth_discovery_started", backend=self._adapter.backend_name)
        return {"started": True, "reason": None, "status": self.get_status()}

    def stop_discovery(self) -> dict:
        """Cancel the scan on the radio, if one is running."""
        with self._lock:
            was_running = self._discovering
        if was_running:
            self._adapter.stop_discovery()
            with self._lock:
                self._discovering = False
            logger.info("bluetooth_discovery_stopped", backend=self._adapter.backend_name)
        return {"stopped": was_running, "status": self.get_status()}

    def get_status(self) -> dict:
        """Current discovery state. bluetooth_enabled is read live from the
        adapter -- never a hardcoded value."""
        with self._lock:
            discovering = self._discovering
            peers: List[dict] = [p.to_dict() for p in self._peers.values()]
        return {
            "bluetooth_enabled": self._adapter.is_enabled(),
            "backend": self._adapter.backend_name,
            "discovering": discovering,
            "discovered_peers": peers,
        }

    def _on_device_found(self, peer: BluetoothPeer) -> None:
        with self._lock:
            existing = self._peers.get(peer.address)
            if existing is not None:
                existing.last_seen = peer.last_seen
                if peer.name:
                    existing.name = peer.name
                if peer.rssi is not None:
                    existing.rssi = peer.rssi
                return
            if len(self._peers) >= self.MAX_DISCOVERED_PEERS:
                oldest = min(self._peers, key=lambda a: self._peers[a].last_seen)
                del self._peers[oldest]
            self._peers[peer.address] = peer


_bluetooth_discovery_service: Optional[BluetoothDiscoveryService] = None


def get_bluetooth_discovery_service() -> BluetoothDiscoveryService:
    """Get the Bluetooth discovery service singleton.

    The default adapter is the honest "unavailable" one: a Python process
    on a server has no Bluetooth radio. A platform with a radio injects a
    real adapter at startup.
    """
    global _bluetooth_discovery_service
    if _bluetooth_discovery_service is None:
        _bluetooth_discovery_service = BluetoothDiscoveryService()
    return _bluetooth_discovery_service
