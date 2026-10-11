"""Auth API endpoints"""

import re

from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel, field_validator
from typing import Optional
from starlette.responses import Response

from app.auth.models import UserCreate, LoginRequest, LoginResponse, User, SetPasswordRequest
from app.auth.service import get_auth_service, AuthService
from app.auth.middleware import get_current_user, require_auth
from app.config import settings
from app.middleware.csrf import generate_csrf_token


router = APIRouter(prefix="/auth", tags=["auth"])


class PinRequest(BaseModel):
    """PIN payload. PINs are 4-8 digits (FRAUD_ABUSE_SAFETY.md re-auth)."""

    pin: str

    @field_validator("pin")
    @classmethod
    def validate_pin(cls, v: str) -> str:
        if not re.fullmatch(r"\d{4,8}", v):
            raise ValueError("PIN must be 4 to 8 digits")
        return v


class SetPinRequest(PinRequest):
    """New PIN, plus the current PIN when one is already set."""

    current_pin: Optional[str] = None


@router.post("/register", response_model=LoginResponse)
async def register(user_data: UserCreate):
    """
    Create an account with a name and password.

    An existing name is refused (409) - register never logs into an
    existing account (that was name-only impersonation).
    """
    auth_service = get_auth_service()
    try:
        result = await auth_service.register(user_data)
    except AuthService.WeakPassword as e:
        raise HTTPException(status_code=422, detail=str(e))
    except AuthService.NameTaken:
        raise HTTPException(status_code=409, detail="That name is already taken")

    await _provision_message_keys(result.user.id)

    return result


@router.post("/login", response_model=LoginResponse)
async def login(request: LoginRequest):
    """
    Log in with name and password.

    Every failure - unknown name, wrong password, too many attempts, or an
    account that has not set a password yet - gets the same 401, so the
    response does not reveal which names exist.
    """
    auth_service = get_auth_service()
    result = await auth_service.login(request.name, request.password)
    if not result:
        raise HTTPException(status_code=401, detail="Invalid name or password")

    # Legacy accounts may predate key provisioning; make sure messaging
    # works for them too. A key failure must not lock the user out of
    # login - messaging will report its own honest error instead.
    await _provision_message_keys(result.user.id)

    return result


async def _provision_message_keys(user_id: str) -> None:
    """Idempotent E2E keypair provisioning; logged, never fatal to auth."""
    import logging
    try:
        from app.database import get_db
        from app.api.messages import ensure_user_message_keys
        db = await get_db()
        await ensure_user_message_keys(db, user_id)
    except Exception:
        logging.getLogger(__name__).exception(
            "message_key_provisioning_failed user_id=%s", user_id
        )


@router.post("/set-password")
async def set_password(request: SetPasswordRequest, http_request: Request,
                       user: User = Depends(require_auth)):
    """
    Set or change your password.

    Accounts created before passwords existed set one here from the session
    they already hold (no current_password). Changing an existing password
    needs current_password (attempt-limited like login) and signs out every
    other session.
    """
    auth_service = get_auth_service()
    token = (http_request.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
    try:
        await auth_service.set_password(user.id, request.new_password, request.current_password, keep_token=token)
    except AuthService.WeakPassword as e:
        raise HTTPException(status_code=422, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    return {"message": "Password set"}


@router.get("/password-status")
async def password_status(user: User = Depends(require_auth)):
    """Whether your account has a password (legacy accounts are prompted to set one)."""
    return {"password_set": await get_auth_service().has_password(user.id)}


@router.post("/logout")
async def logout(user: User = Depends(require_auth)):
    """Logout current user"""
    if not user:
        raise HTTPException(status_code=401, detail="Not logged in")

    # Extract token from request would require access to request object
    # For now, just return success
    return {"message": "Logged out successfully"}


@router.get("/me", response_model=User)
async def get_current_user_endpoint(user: Optional[User] = Depends(get_current_user)):
    """Get current user info"""
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    return user


@router.post("/set-pin")
async def set_pin(request: SetPinRequest, user: User = Depends(require_auth)):
    """
    Set (or change) the user's PIN for auto-lock re-authentication.

    GAP-108: The app auto-locks after 120s of inactivity; unlocking and
    sensitive actions require this PIN. Only a salted PBKDF2 hash is stored.

    Changing an existing PIN requires the current PIN (checked with the same
    failed-attempt accounting as /verify-pin), otherwise a locked session
    could simply set a new PIN and unlock itself.
    """
    auth_service = get_auth_service()
    if await auth_service.has_pin(user.id):
        if not request.current_pin:
            raise HTTPException(status_code=401, detail="Current PIN required to change PIN")
        if not await auth_service.verify_pin(user.id, request.current_pin):
            raise HTTPException(status_code=401, detail="Invalid PIN")
    await auth_service.set_pin(user.id, request.pin)
    return {"message": "PIN set"}


@router.post("/verify-pin")
async def verify_pin(request: PinRequest, user: User = Depends(require_auth)):
    """
    Verify the user's PIN (called by the lock screen on unlock).

    Returns 200 when the PIN matches, 401 when it does not, and 400 when
    the user has no PIN set.
    """
    auth_service = get_auth_service()
    result = await auth_service.verify_pin(user.id, request.pin)

    if result is None:
        raise HTTPException(status_code=400, detail="No PIN set for this user")
    if not result:
        raise HTTPException(status_code=401, detail="Invalid PIN")

    return {"verified": True}


@router.get("/pin-status")
async def pin_status(user: User = Depends(require_auth)):
    """Whether the user has set a PIN (the UI only auto-locks once it has one)."""
    auth_service = get_auth_service()
    return {"pin_set": await auth_service.has_pin(user.id)}


@router.post("/csrf-token")
async def get_csrf_token(response: Response):
    """
    Get CSRF token for subsequent requests.

    Sets csrf_token cookie (httponly=False so JS can read it).
    Client should include this value in X-CSRF-Token header for state-changing requests.

    GAP-56: CSRF Protection
    """
    token = generate_csrf_token()

    response.set_cookie(
        key="csrf_token",
        value=token,
        httponly=False,  # JS needs to read this for X-CSRF-Token header
        secure=settings.cookie_secure,  # COOKIE_SECURE=true in production with HTTPS
        samesite="strict",
        max_age=3600 * 24,  # 24 hours
    )

    return {
        "csrf_token": token,
        "usage": "Include this token in X-CSRF-Token header for POST/PUT/PATCH/DELETE requests"
    }
