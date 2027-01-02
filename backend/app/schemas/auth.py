"""Pydantic schemas for JWT authentication and user profiles."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    """Request payload for ``POST /register``."""

    email: EmailStr = Field(description="User email address.")
    password: str = Field(
        min_length=8,
        max_length=128,
        description="Account password (at least 8 characters).",
    )


class LoginRequest(BaseModel):
    """Request payload for ``POST /login``."""

    email: EmailStr = Field(description="User email address.")
    password: str = Field(min_length=1, max_length=128, description="Account password.")


class UserResponse(BaseModel):
    """Public user profile returned by ``/me`` and auth responses.

    Never exposes ``password_hash`` or ``provider_user_id``.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    auth_provider: str
    g_balance: Decimal
    is_premium: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


class TokenResponse(BaseModel):
    """JWT access token response returned by ``/register`` and ``/login``."""

    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class LogoutResponse(BaseModel):
    """Response returned after revoking the current access token."""

    status: str = "logged_out"


class OAuthExchangeRequest(BaseModel):
    """Request payload for ``POST /auth/oauth/exchange``."""

    code: str = Field(
        min_length=1,
        max_length=2048,
        description="Short-lived signed OAuth handoff token from URL fragment.",
    )
