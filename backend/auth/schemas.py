"""Pydantic schemas shared by OAuth providers and application routes."""

from typing import Literal

from pydantic import BaseModel, Field


class OAuthUserProfile(BaseModel):
    """Normalized identity data returned by Google OAuth.

    Attributes:
        provider: Provider identifier (``"google"``).
        provider_user_id: Stable provider-issued user identifier (Google ``sub``).
        email: Provider email address when available.
        name: Provider display name when available.
        avatar_url: Provider-hosted profile image URL when available.
    """

    provider: Literal["google"] = Field(
        description="OAuth provider identifier ('google')."
    )
    provider_user_id: str = Field(
        description="Stable provider user ID (Google sub claim)."
    )
    email: str | None = Field(
        default=None, description="Provider email address, if available."
    )
    name: str | None = Field(
        default=None, description="Provider display name, if available."
    )
    avatar_url: str | None = Field(
        default=None, description="Profile image URL, if available."
    )
