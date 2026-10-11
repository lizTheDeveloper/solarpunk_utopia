"""
Bluetooth discovery API (GAP-121).

Exposes the Bluetooth discovery software path to the mesh frontend: start a
scan, stop it, and read the real status (adapter enabled state, discovered
peers). The radio itself is platform-provided behind the BluetoothAdapter
interface; on a host without a radio the service reports backend
"unavailable" instead of pretending to scan.

All routes require a logged-in user: the discovered-peers list contains
nearby device identifiers, which must not be enumerable by anonymous
callers (auth wall).
"""

from fastapi import APIRouter, Depends

from app.auth.middleware import require_auth
from app.auth.models import User
from app.services.bluetooth_discovery import (
    BluetoothDiscoveryService,
    get_bluetooth_discovery_service,
)

router = APIRouter(prefix="/api/bluetooth", tags=["bluetooth"])


@router.get("/status")
async def get_bluetooth_status(
    _caller: User = Depends(require_auth),
    service: BluetoothDiscoveryService = Depends(get_bluetooth_discovery_service),
):
    """Bluetooth discovery status: real enabled state, backend, and the
    peers observed during discovery."""
    return service.get_status()


@router.post("/discovery/start")
async def start_bluetooth_discovery(
    _caller: User = Depends(require_auth),
    service: BluetoothDiscoveryService = Depends(get_bluetooth_discovery_service),
):
    """Start a Bluetooth scan. Reports honestly when a scan cannot be
    started (bluetooth_unavailable / bluetooth_disabled / scan_failed)."""
    return service.start_discovery()


@router.post("/discovery/stop")
async def stop_bluetooth_discovery(
    _caller: User = Depends(require_auth),
    service: BluetoothDiscoveryService = Depends(get_bluetooth_discovery_service),
):
    """Cancel the running Bluetooth scan, if any."""
    return service.stop_discovery()
