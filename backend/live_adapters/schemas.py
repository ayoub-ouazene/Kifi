"""Canonical Pydantic v2 schemas for live social ingestion and egress.

Active platforms: ``telegram``, ``instagram``, ``messenger``, and ``whatsapp``.
Reddit has been permanently removed from Kifi.
"""

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

Platform = Literal["telegram", "instagram", "messenger", "whatsapp"]
MetaWebhookPlatform = Literal["messenger", "instagram", "whatsapp"]
MetaAuthMode = Literal["instagram_login", "facebook_page", "unified_login"]
OutgoingDeliveryStatus = Literal["sent", "partial", "window_expired", "failed"]


class IncomingMessageEvent(BaseModel):
    """Normalized incoming live DM emitted by any active platform adapter.

    Attributes:
        workspace_id: Owning workspace identifier resolved from ``account_id``.
        platform: Source platform (``telegram``, ``instagram``, ``messenger``,
            or ``whatsapp``).
        account_id: Connected account / page / IG business account / WhatsApp
            ``phone_number_id`` / Telegram ``business_connection_id``.
        contact_id: Platform-specific external sender identifier.
        contact_name: Display name or handle of the sender.
        message_id: Platform message ID used for deduplication.
        text: Message text content.
        timestamp: UTC-aware timestamp when the message was sent.
        reply_to_id: Optional ID of the replied-to message or story.
        attachments: Optional normalized attachment descriptors.
        raw_metadata: Optional extra platform context (e.g., story reply info).
    """

    workspace_id: str = Field(min_length=1, description="Workspace identifier.")
    platform: Platform = Field(description="Normalized source platform.")
    account_id: str = Field(min_length=1, description="Connected account identifier.")
    contact_id: str = Field(min_length=1, description="Platform sender identifier.")
    contact_name: str = Field(min_length=1, description="Sender display name/handle.")
    message_id: str = Field(min_length=1, description="Platform message identifier.")
    text: str = Field(description="Message text content.")
    timestamp: datetime = Field(description="UTC-aware message timestamp.")
    reply_to_id: str | None = Field(
        default=None, description="Optional replied-to message/story ID."
    )
    attachments: list[dict[str, Any]] = Field(
        default_factory=list, description="Optional attachment descriptors."
    )
    raw_metadata: dict[str, Any] = Field(
        default_factory=dict, description="Optional extra platform metadata."
    )

    @field_validator("timestamp")
    @classmethod
    def _ensure_utc(cls, value: datetime) -> datetime:
        """Normalize incoming datetimes to timezone-aware UTC."""
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class OutgoingReplyResult(BaseModel):
    """Summary returned after attempting to send multi-part reply bubbles."""

    platform: Platform
    account_id: str
    contact_id: str
    sent_message_ids: list[str] = Field(default_factory=list)
    parts_sent: int = Field(ge=0, default=0)
    status: OutgoingDeliveryStatus
    error: str | None = Field(default=None)


class EscalationContext(BaseModel):
    """Persisted routing context needed to deliver Telegram Approve/Edit replies."""

    escalation_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    platform: Platform
    account_id: str = Field(min_length=1)
    contact_id: str = Field(min_length=1)
    suggested_draft: str | None = Field(default=None)


class BusinessConnectionRecord(BaseModel):
    """State persisted when a user links Kifi's Telegram Business Bot.

    Attributes:
        business_connection_id: Telegram-assigned unique connection identifier.
        workspace_id: Owning Kifi workspace ID.
        owner_user_id: Telegram numeric user ID of the business owner.
        user_chat_id: Private chat ID between the owner and the central bot.
        is_enabled: ``False`` when the user disables/disconnects the bot.
        can_reply: Whether the owner granted ``Reply to Messages`` permission.
        rights: Raw serialized rights mapping reported by Telegram, if present.
    """

    business_connection_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    owner_user_id: int
    user_chat_id: int
    is_enabled: bool = True
    can_reply: bool = False
    rights: dict[str, Any] = Field(default_factory=dict)


class PlatformOnboardingSpec(BaseModel):
    """Structured onboarding requirements and UI copy for Connect Channel screens."""

    platform: Platform
    mode: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    recommended: bool = False
    account_requirement: str = Field(min_length=1)
    setup_steps: list[str] = Field(min_length=1)
    known_limits: list[str] = Field(min_length=1)
    note_for_launch: str | None = Field(default=None)


class ComplianceChecklistItem(BaseModel):
    """Structured pre-launch compliance/review requirement for Kifi channels."""

    id: str = Field(min_length=1)
    area: str = Field(min_length=1)
    title: str = Field(min_length=1)
    details: str = Field(min_length=1)
    required_for: list[str] = Field(min_length=1)


class MetaOAuthTokenResult(BaseModel):
    """Normalized OAuth access token returned by Meta channel connection flows."""

    access_token: str = Field(min_length=1)
    token_type: str = Field(default="bearer")
    expires_in: int | None = Field(default=None)
    granted_scopes: list[str] = Field(default_factory=list)
    user_id: str | None = Field(default=None)


class MetaChannelAsset(BaseModel):
    """Discovered Messenger Page, Instagram account, or WhatsApp phone number."""

    platform: MetaWebhookPlatform
    account_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    access_token: str = Field(min_length=1)
    auth_mode: MetaAuthMode | None = Field(default=None)
    linked_page_id: str | None = Field(default=None)
    waba_id: str | None = Field(default=None)
    display_phone_number: str | None = Field(default=None)
    username: str | None = Field(default=None)
    granted_scopes: list[str] = Field(default_factory=list)
    expires_in: int | None = Field(default=None)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class MetaSubscriptionResult(BaseModel):
    """Outcome of subscribing a Meta Page, IG account, or WABA to app webhooks."""

    platform: MetaWebhookPlatform
    account_id: str = Field(min_length=1)
    subscribed: bool
    subscribed_fields: list[str] = Field(default_factory=list)


class MetaSignedRequestPayload(BaseModel):
    """Verified payload decoded from Meta's HMAC-SHA256 ``signed_request``."""

    algorithm: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    issued_at: int | None = Field(default=None)
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class MetaDataDeletionResponse(BaseModel):
    """Response JSON required by Meta's Data Deletion Request Callback spec."""

    url: str = Field(min_length=1)
    confirmation_code: str = Field(min_length=1)
