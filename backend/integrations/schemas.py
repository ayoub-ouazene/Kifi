"""Pydantic schemas for Telegram MTProto and Reddit OAuth2 integrations."""

from typing import Literal

from pydantic import BaseModel, Field


class TelegramCodeSent(BaseModel):
    """Result of initiating a Telegram phone login handshake.

    Attributes:
        phone_code_hash: Hash returned by Telegram to match the OTP verification step.
        temp_session: Ephemeral Telethon ``StringSession`` captured after requesting the code.
        delivery_type: Telethon ``SentCodeType*`` class name indicating how Telegram
            dispatched the code (e.g., ``SentCodeTypeApp`` or ``SentCodeTypeSms``).
        next_type: Optional fallback ``CodeType*`` available via resend.
        timeout: Optional cooldown in seconds before a resend is allowed.
    """

    phone_code_hash: str = Field(description="Telegram phone_code_hash for sign_in.")
    temp_session: str = Field(description="Serialized temporary StringSession.")
    delivery_type: str | None = Field(
        default=None, description="Telegram SentCodeType class name."
    )
    next_type: str | None = Field(
        default=None, description="Fallback CodeType class name for resend."
    )
    timeout: int | None = Field(
        default=None, description="Seconds before resend_code is permitted."
    )


class TelegramUserInfo(BaseModel):
    """Normalized Telegram account metadata returned upon authentication.

    Attributes:
        id: Telegram numeric user identifier.
        username: Telegram handle without ``@``, if set.
        first_name: Telegram account first name, if set.
        last_name: Telegram account last name, if set.
        phone: Phone number associated with the account, if available.
    """

    id: int = Field(description="Telegram numeric user ID.")
    username: str | None = Field(default=None, description="Telegram username, if set.")
    first_name: str | None = Field(default=None, description="First name, if set.")
    last_name: str | None = Field(default=None, description="Last name, if set.")
    phone: str | None = Field(
        default=None, description="Account phone number, if available."
    )


class TelegramAuthResult(BaseModel):
    """Result of verifying a Telegram login code or 2FA password.

    Attributes:
        status: Either ``"2fa_required"`` or ``"authenticated"``.
        temp_session: Updated temporary ``StringSession`` when 2FA is still needed.
        session_string: Final authenticated ``StringSession`` when signed in.
        user_info: Normalized user details when signed in.
    """

    status: Literal["2fa_required", "authenticated"] = Field(
        description="Authentication state after verification."
    )
    temp_session: str | None = Field(
        default=None, description="Ephemeral StringSession when 2FA is required."
    )
    session_string: str | None = Field(
        default=None, description="Authenticated StringSession on success."
    )
    user_info: TelegramUserInfo | None = Field(
        default=None, description="Authenticated Telegram user metadata."
    )


class TelegramDialog(BaseModel):
    """Normalized summary of a Telegram conversation dialog.

    Attributes:
        chat_id: Telegram dialog/entity identifier.
        name: Display title of the chat or contact.
        is_group: Whether the dialog is a group or supergroup/channel.
        is_user: Whether the dialog is a direct 1-on-1 user conversation.
        unread_count: Current number of unread messages in the dialog.
    """

    chat_id: int = Field(description="Telegram dialog ID.")
    name: str = Field(description="Dialog display title.")
    is_group: bool = Field(description="True if dialog is a group chat.")
    is_user: bool = Field(description="True if dialog is a direct user chat.")
    unread_count: int = Field(default=0, description="Unread message count.")


class TelegramMessage(BaseModel):
    """Normalized Telegram text message ready for downstream RAG ingestion.

    Attributes:
        id: Telegram message ID within the chat.
        sender_id: Sender user/peer ID, if present.
        is_me: Whether the authenticated account authored the message.
        text: Message text content.
        timestamp: ISO-8601 UTC timestamp string, if available.
    """

    id: int = Field(description="Telegram message ID.")
    sender_id: int | None = Field(default=None, description="Sender ID, if available.")
    is_me: bool = Field(description="True if sent by the authenticated account.")
    text: str = Field(description="Message text body.")
    timestamp: str | None = Field(
        default=None, description="ISO-8601 timestamp string."
    )


class RedditTokenResponse(BaseModel):
    """Normalized Reddit OAuth2 token exchange or refresh payload.

    Attributes:
        access_token: Short-lived Reddit OAuth2 bearer token.
        refresh_token: Long-lived refresh token for offline access, if returned.
        expires_in: Token lifetime in seconds.
        scope: Space-separated scopes granted by Reddit.
    """

    access_token: str = Field(description="Reddit OAuth2 access token.")
    refresh_token: str | None = Field(
        default=None, description="Reddit OAuth2 refresh token, if provided."
    )
    expires_in: int = Field(description="Access token lifetime in seconds.")
    scope: str = Field(description="Granted OAuth2 scope string.")


class RedditUserProfile(BaseModel):
    """Normalized Reddit account identity returned by ``/api/v1/me``.

    Attributes:
        id: Reddit account ID.
        name: Reddit username.
    """

    id: str = Field(description="Reddit account ID.")
    name: str = Field(description="Reddit username.")


class RedditPrivateMessage(BaseModel):
    """Normalized Reddit private message (PM) ready for RAG ingestion.

    Attributes:
        id: Reddit message fullname or ID (e.g., ``t4_abc`` or ``abc``).
        thread_id: Conversation root identifier (``first_message_name`` fallback to ``name``).
        author: Sender Reddit username, if available.
        dest: Recipient Reddit username, if available.
        is_me: Whether the authenticated user authored the message.
        subject: Message subject line.
        body: Message body text.
        created_utc: Unix epoch timestamp in seconds (UTC).
    """

    id: str = Field(description="Reddit PM ID.")
    thread_id: str = Field(
        description="Thread identifier grouped by first_message_name."
    )
    author: str | None = Field(default=None, description="Message author username.")
    dest: str | None = Field(default=None, description="Message recipient username.")
    is_me: bool = Field(
        description="True if authored by the authenticated Reddit user."
    )
    subject: str = Field(default="", description="Private message subject.")
    body: str = Field(default="", description="Private message body text.")
    created_utc: float = Field(description="UTC creation timestamp in seconds.")
