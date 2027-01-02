"""Pydantic schemas for Telegram, Reddit, ZIP upload, and data_warehouse routes."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from db.models import IndexingJobStatus, IndexingJobType
from integrations.schemas import TelegramDialog, TelegramUserInfo


class TelegramSendCodeRequest(BaseModel):
    """Request body for ``POST /api/v1/integrations/telegram/send-code``."""

    phone_number: str = Field(
        min_length=5,
        max_length=32,
        description="International phone number (e.g. '+213550123456').",
    )


class TelegramChallengeRequest(BaseModel):
    """Request body referencing an active Telegram OTP challenge."""

    challenge_id: str = Field(min_length=1)


class TelegramSendCodeResponse(BaseModel):
    """Response body after sending or resending a Telegram OTP code.

    Never exposes ``temp_session`` or ``phone_code_hash``.
    """

    challenge_id: str
    status: str = "code_sent"
    delivery_type: str | None = None
    next_type: str | None = None
    timeout: int | None = None


class TelegramCancelCodeResponse(BaseModel):
    """Response body for ``POST /api/v1/integrations/telegram/cancel-code``."""

    status: str = "cancelled"
    cancelled: bool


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


class IndexingJobQueuedResponse(BaseModel):
    """Response returned immediately after an async ingestion/indexing job is queued."""

    job_id: uuid.UUID
    status: IndexingJobStatus = IndexingJobStatus.pending
    job_type: IndexingJobType
    persona_id: uuid.UUID
    platform: str | None = None
    items_queued: int = 0


class IngestQueuedResponse(IndexingJobQueuedResponse):
    """Backward-compatible queue response for ingestion endpoints."""


class IndexingJobResponse(BaseModel):
    """Polled status and result of an async ingestion or indexing job."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    persona_id: uuid.UUID
    job_type: IndexingJobType
    platform: str | None = None
    status: IndexingJobStatus
    items_total: int
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime


class ZipUploadResponse(BaseModel):
    """Response returned after extracting, cleaning, and saving a ZIP export."""

    platform: str
    persona_id: uuid.UUID
    account_id: str | None = None
    conversations_saved: int
    messages_saved: int
    warnings: list[str] = Field(default_factory=list)


class ZipBlobUploadRequest(BaseModel):
    """Request body for ``POST /api/v1/integrations/zip/upload-url``."""

    persona_id: uuid.UUID
    owner_name: str = Field(min_length=1, max_length=255)
    blob_url: str = Field(min_length=1, max_length=4096)
    delete_url: str | None = Field(default=None, max_length=4096)


class WarehouseConversationSummary(BaseModel):
    """Summary of a cleaned conversation stored in PostgreSQL ``data_warehouse``."""

    platform: str
    conversation_id: str
    message_count: int
    is_selected: bool
    first_message_at: datetime | None = None
    last_message_at: datetime | None = None


class WarehouseConversationsResponse(BaseModel):
    """Response listing cleaned conversations available for user selection."""

    persona_id: uuid.UUID
    conversations: list[WarehouseConversationSummary]


class ConversationSelectionRequest(BaseModel):
    """Request body to toggle ``is_selected`` for conversations in ``data_warehouse``."""

    persona_id: uuid.UUID
    conversation_ids: list[str] = Field(min_length=1)
    is_selected: bool


class ConversationSelectionResponse(BaseModel):
    """Response reporting how many cleaned rows were updated."""

    persona_id: uuid.UUID
    updated_messages: int
    is_selected: bool


class RagIndexRequest(BaseModel):
    """Request body to forward selected ``data_warehouse`` conversations to RAG."""

    persona_id: uuid.UUID


class RagIndexResponse(BaseModel):
    """Response summarizing selected conversations forwarded to RAG."""

    persona_id: uuid.UUID
    conversations_indexed: int
    messages_indexed: int


class TelegramBotLinkResponse(BaseModel):
    """Deep-link URLs and token metadata for binding a user's Telegram chat."""

    linked: bool
    telegram_username: str | None = None
    expires_at: datetime
    escalation_bot_username: str | None = None
    escalation_bot_url: str | None = None
    business_bot_username: str | None = None
    business_bot_url: str | None = None


class TelegramBotStatusResponse(BaseModel):
    """Current Telegram Escalation Bot link and Business Bot Chat Automation state."""

    linked: bool
    telegram_chat_id: int | None = None
    telegram_username: str | None = None
    escalation_bot_username: str | None = None
    business_bot_username: str | None = None
    business_connected: bool = False
    business_can_reply: bool = False
    business_connection_id: str | None = None
    extra_rights_warning: list[str] = Field(default_factory=list)


class TelegramBotUnlinkResponse(BaseModel):
    """Confirmation returned after clearing a workspace's Telegram chat binding."""

    linked: bool = False

