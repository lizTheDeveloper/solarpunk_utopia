"""
Node Configuration API

Handles initial node setup and configuration management.
"""
import hmac
import os
from app.auth.models import User
from app.auth.middleware import require_steward
from app.auth.middleware import require_auth

from fastapi import APIRouter, HTTPException, Depends, Request
from app.models.node_config import NodeConfig, NodeConfigUpdate
from app.services.node_config_service import get_node_config_service
import structlog

logger = structlog.get_logger()

router = APIRouter(prefix="/node", tags=["node"])


@router.get("/config")
async def get_node_config(_caller: User = Depends(require_auth)):
    """
    Get current node configuration.

    Returns:
        NodeConfig if configured, None if not yet configured
    """
    service = get_node_config_service()
    config = service.get_config()

    if not config:
        return None

    return config


@router.get("/config/status")
async def get_config_status():
    """Check if node has been configured (public: the first-run screen needs it before anyone can log in)"""
    service = get_node_config_service()
    return {
        "configured": service.is_configured()
    }


def _first_run_setup_allowed(request: Request) -> None:
    """Gate for the one-time initial configuration (no users exist yet).

    Allowed only from this machine (loopback), or with the NODE_SETUP_TOKEN
    the operator set. Otherwise anyone could configure a freshly deployed,
    internet-reachable node before its owner does.
    """
    token = os.environ.get("NODE_SETUP_TOKEN")
    supplied = request.headers.get("X-Setup-Token")
    if token and supplied and hmac.compare_digest(token, supplied):
        return
    host = request.client.host if request.client else ""
    # A reverse proxy on this machine makes every remote request look like
    # loopback; proxies add X-Forwarded-For, so loopback only counts without it.
    proxied = "x-forwarded-for" in request.headers or "forwarded" in request.headers
    if host in ("127.0.0.1", "::1") and not proxied:
        return
    raise HTTPException(
        status_code=403,
        detail="Initial setup is only allowed from this device or with X-Setup-Token (NODE_SETUP_TOKEN)",
    )


@router.post("/config")
async def create_node_config(config: NodeConfig, request: Request):
    """
    Create initial node configuration.

    This should only be called once during first-run setup, before any user
    exists — so it cannot require a login. It is gated by
    _first_run_setup_allowed and refused once the node is configured.

    Raises:
        400: If node is already configured
        422: If validation fails
    """
    service = get_node_config_service()
    if service.is_configured():
        raise HTTPException(status_code=400, detail="Node is already configured; stewards can update it with PUT")
    _first_run_setup_allowed(request)

    try:
        created_config = service.create_config(config)

        logger.info(
            "node_configured_via_api",
            mesh_name=created_config.mesh_fqdn,
            ai_enabled=created_config.enable_ai_inference,
            bridge_enabled=created_config.enable_bridge_mode,
        )

        return created_config

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("config_creation_failed", error=str(e))
        raise HTTPException(status_code=500, detail="Failed to create configuration")


@router.put("/config")
async def update_node_config(updates: NodeConfigUpdate, _caller: User = Depends(require_steward)):
    """
    Update node configuration.

    Only provided fields will be updated.

    Raises:
        400: If node is not configured yet
        422: If validation fails
    """
    service = get_node_config_service()

    try:
        updated_config = service.update_config(updates)

        logger.info(
            "node_config_updated_via_api",
            mesh_name=updated_config.mesh_fqdn,
        )

        return updated_config

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("config_update_failed", error=str(e))
        raise HTTPException(status_code=500, detail="Failed to update configuration")
