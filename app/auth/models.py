"""Auth data models"""

from pydantic import BaseModel, Field
from datetime import datetime
from typing import Optional


class User(BaseModel):
    """User model"""
    id: str
    name: str
    email: Optional[str] = None
    created_at: datetime
    last_login: Optional[datetime] = None
    settings: dict = {}

    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat() if v else None
        }


class UserCreate(BaseModel):
    """User creation request"""
    name: str
    password: str = Field(repr=False)
    email: Optional[str] = None


class Session(BaseModel):
    """Session model"""
    id: str
    user_id: str
    token: str
    expires_at: datetime
    created_at: datetime


class LoginRequest(BaseModel):
    """Login request"""
    name: str
    password: str = Field(repr=False)


class SetPasswordRequest(BaseModel):
    """Set or change the caller's password (current_password required once one exists)."""
    new_password: str = Field(repr=False)
    current_password: Optional[str] = Field(default=None, repr=False)


class LoginResponse(BaseModel):
    """Login response"""
    user: User
    token: str
    expires_at: datetime
