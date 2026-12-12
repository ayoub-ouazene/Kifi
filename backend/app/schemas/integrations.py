"""Pydantic schemas for Telegram and Reddit integration endpoints."""

import uuid

from pydantic import BaseModel, Field

from integrations.schemas import TelegramDialog, TelegramUserInfo


class TelegramSendCodeRequest(BaseModel):
    """Request body for ``POST /api/v1/integrations/telegram/send-code``."""

    phone_number: str = Field(
        min_length=5,
        max_length=32,
        description="International phone number (e.g. '+213550123456').",
    )


class TelegramSendCodeResponse(BaseModel):
    """Response body after initiating Telegram OTP login.

    Never exposes ``temp_session`` or ``phone_code_hash``.
    """

    challenge_id: str
    status: str = "code_sent"


class TelegramVerifyCodeRequest(BaseModel):
    """Request body for ``POST /api/v1/integrations/telegram/verify-code``."""

    challenge_id: str = Field(min_length=1)
    code: str = Field(min_length=1, max_length=20)


class TelegramVerify2FARequest(BaseModel):
    """Request body for ``POST /api/v1/integrations/telegram/verify-2fa``."""

    challenge_id: str = Field(min_length=1)
    password: str = Field(min_length=1, max_length=256)


class TelegramVerifyResponse(BaseModel):
    """Response returned after OTP or 2FA verification.

    Never exposes ``temp_session`` or ``session_string``.
    """

    status: str
    challenge_id: str | None = None
    account: TelegramUserInfo | None = None


class TelegramDialogsResponse(BaseModel):
    """Response body for ``GET /api/v1/integrations/telegram/dialogs``."""

    dialogs: list[TelegramDialog]


class TelegramDialogSelection(BaseModel):
    """Dialog selected by the user for ingestion."""

    chat_id: int
    name: str
    is_user: bool = True
    is_group: bool = False


class TelegramIngestRequest(BaseModel):
    """Request body for ``POST /api/v1/integrations/telegram/ingest``."""

    persona_id: uuid.UUID
    dialogs: list[TelegramDialogSelection] = Field(min_length=1)
    limit: int = Field(default=500, ge=1, le=5000)


class RedditIngestRequest(BaseModel):
    """Request body for ``POST /api/v1/integrations/reddit/ingest``."""

    persona_id: uuid.UUID
    max_pages: int = Field(default=10, ge=1, le=50)


class IngestQueuedResponse(BaseModel):
    """Response returned when an async ingestion job is queued."""

    status: str = "queued"
    platform: str
    persona_id: uuid.UUID
    items_queued: int
