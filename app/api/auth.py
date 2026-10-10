"""Auth API endpoints"""

import re

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, field_validator
from typing import Optional
from starlette.responses import Response

from app.auth.models import UserCreate, LoginRequest, LoginResponse, User
from app.auth.service import get_auth_service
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
    Register a new user (or login if name already exists).

    Simple name-based registration - perfect for workshops and demos.
    No passwords, no email verification needed.
    """
    auth_service = get_auth_service()
    return await auth_service.register(user_data)


@router.post("/login", response_model=LoginResponse)
async def login(request: LoginRequest):
    """
    Login with username.

    Simple name-based login for local/demo mode.
    """
    auth_service = get_auth_service()
    result = await auth_service.login(request.name)

    if not result:
        raise HTTPException(
            status_code=404,
            detail=f"User '{request.name}' not found. Try registering first."
        )

    return result


@router.post("/logout")
async def logout(user: User = Depends(get_current_user)):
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
