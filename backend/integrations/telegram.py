"""Telegram MTProto authentication handshake and chat history extractor."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from telethon import TelegramClient, functions
from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    RPCError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

from .config import settings
from .exceptions import (
    IntegrationConfigError,
    TelegramAuthError,
    TelegramIntegrationError,
    TelegramRateLimitError,
)
from .schemas import (
    TelegramAuthResult,
    TelegramCodeSent,
    TelegramDialog,
    TelegramMessage,
    TelegramUserInfo,
)


def _resolve_credentials(
    api_id: int | None = None,
    api_hash: str | None = None,
) -> tuple[int, str]:
    """Resolve Telegram API credentials from arguments, environment, or config.

    Args:
        api_id: Optional explicit Telegram API ID.
        api_hash: Optional explicit Telegram API hash.

    Returns:
        Tuple of ``(api_id, api_hash)``.

    Raises:
        IntegrationConfigError: If either credential is missing or invalid.
    """
    resolved_id: int | None = api_id
    if resolved_id is None:
        env_id = os.getenv("TELEGRAM_API_ID")
        if env_id and env_id.strip():
            try:
                resolved_id = int(env_id.strip())
            except ValueError as exc:
                raise IntegrationConfigError(
                    "TELEGRAM_API_ID must be an integer"
                ) from exc
        else:
            resolved_id = settings.telegram_api_id

    resolved_hash = (
        api_hash or os.getenv("TELEGRAM_API_HASH") or settings.telegram_api_hash
    )

    if not resolved_id or not resolved_hash:
        raise IntegrationConfigError(
            "TELEGRAM_API_ID and TELEGRAM_API_HASH must be configured in the environment"
        )
    return resolved_id, resolved_hash


def _build_user_info(user: object) -> TelegramUserInfo:
    """Convert a Telethon user object into a normalized ``TelegramUserInfo`` model.

    Args:
        user: Telethon ``User`` object returned by ``sign_in`` or ``get_me``.

    Returns:
        Normalized ``TelegramUserInfo`` schema instance.
    """
    return TelegramUserInfo(
        id=int(user.id),  # type: ignore[attr-defined]
        username=getattr(user, "username", None),
        first_name=getattr(user, "first_name", None),
        last_name=getattr(user, "last_name", None),
        phone=getattr(user, "phone", None),
    )


class TelegramBridge:
    """Framework-agnostic async Telegram MTProto client using ``StringSession``.

    Args:
        api_id: Telegram API ID issued by my.telegram.org.
        api_hash: Telegram API hash issued by my.telegram.org.
        device_model: Device model reported in MTProto ``InitConnectionRequest``.
        system_version: OS version reported in MTProto ``InitConnectionRequest``.
        app_version: App version reported in MTProto ``InitConnectionRequest``.
        lang_code: ISO language code reported to Telegram.
        system_lang_code: OS language tag reported to Telegram.
    """

    def __init__(
        self,
        api_id: int,
        api_hash: str,
        *,
        device_model: str = "Kifi Desktop",
        system_version: str = "Windows 11",
        app_version: str = "5.9.0",
        lang_code: str = "en",
        system_lang_code: str = "en-US",
    ) -> None:
        """Initialize the Telegram MTProto bridge.

        Args:
            api_id: Telegram API ID issued by my.telegram.org.
            api_hash: Telegram API hash issued by my.telegram.org.
            device_model: Device model string sent on connection init.
            system_version: System version string sent on connection init.
            app_version: Client app version sent on connection init.
            lang_code: Client language code.
            system_lang_code: System language code.
        """
        self.api_id = api_id
        self.api_hash = api_hash
        self.device_model = device_model
        self.system_version = system_version
        self.app_version = app_version
        self.lang_code = lang_code
        self.system_lang_code = system_lang_code

    def _create_client(self, session_string: str | None = None) -> TelegramClient:
        """Instantiate an in-memory ``TelegramClient`` backed by ``StringSession``.

        Args:
            session_string: Optional serialized session string to restore.

        Returns:
            Configured ``TelegramClient`` instance without disk session files.

        Raises:
            TelegramAuthError: If ``session_string`` is malformed.
        """
        try:
            session = (
                StringSession(session_string) if session_string else StringSession()
            )
        except ValueError as exc:
            raise TelegramAuthError("Invalid Telegram session string") from exc
        return TelegramClient(
            session,
            self.api_id,
            self.api_hash,
            device_model=self.device_model,
            system_version=self.system_version,
            app_version=self.app_version,
            lang_code=self.lang_code,
            system_lang_code=self.system_lang_code,
        )

    @asynccontextmanager
    async def open_client(
        self, session_string: str | None = None
    ) -> AsyncIterator[TelegramClient]:
        """Keep a single ``TelegramClient`` connected across a multi-step flow.

        Useful for interactive CLI or single-worker handshakes where keeping the
        MTProto socket open between ``send_code_request`` and ``sign_in`` avoids
        unnecessary reconnects.

        Args:
            session_string: Optional existing ``StringSession`` to restore.

        Yields:
            Connected ``TelegramClient`` instance, disconnected on exit.
        """
        client = self._create_client(session_string)
        try:
            await client.connect()
            yield client
        finally:
            await client.disconnect()

    @staticmethod
    def _build_code_sent(sent: object, temp_session: str) -> dict:
        """Build a normalized ``TelegramCodeSent`` dict from a Telethon ``SentCode``."""
        sent_type = getattr(sent, "type", None)
        next_type = getattr(sent, "next_type", None)
        timeout = getattr(sent, "timeout", None)
        payload = TelegramCodeSent(
            phone_code_hash=str(sent.phone_code_hash),  # type: ignore[attr-defined]
            temp_session=temp_session,
            delivery_type=type(sent_type).__name__ if sent_type is not None else None,
            next_type=type(next_type).__name__ if next_type is not None else None,
            timeout=int(timeout) if isinstance(timeout, int) else None,
        )
        return payload.model_dump(exclude_none=True)

    async def send_code(self, phone_number: str) -> dict:
        """Start the Telegram phone login handshake by sending an OTP code.

        Args:
            phone_number: International phone number (e.g., ``"+213550123456"``).

        Returns:
            Dictionary with ``phone_code_hash``, ephemeral ``temp_session``,
            and optional ``delivery_type`` / ``next_type`` / ``timeout``.

        Raises:
            TelegramAuthError: If the phone number is invalid.
            TelegramRateLimitError: If Telegram enforces a FloodWait limit.
            TelegramIntegrationError: If Telethon raises an unexpected RPC error.
        """
        client = self._create_client()
        try:
            await client.connect()
            sent = await client.send_code_request(phone_number)
            temp_session = client.session.save()
            return self._build_code_sent(sent, temp_session)
        except PhoneNumberInvalidError as exc:
            raise TelegramAuthError("Invalid Telegram phone number") from exc
        except FloodWaitError as exc:
            raise TelegramRateLimitError(
                f"Telegram rate limit exceeded; retry after {exc.seconds} seconds",
                retry_after=exc.seconds,
            ) from exc
        except RPCError as exc:
            raise TelegramIntegrationError(
                f"Telegram send_code_request failed: {exc}"
            ) from exc
        finally:
            await client.disconnect()

    async def resend_code(
        self,
        phone_number: str,
        phone_code_hash: str,
        temp_session: str,
    ) -> dict:
        """Ask Telegram to resend the login code using its fallback delivery method.

        Args:
            phone_number: International phone number used in ``send_code``.
            phone_code_hash: Hash returned by ``send_code``.
            temp_session: Ephemeral ``StringSession`` from ``send_code``.

        Returns:
            Updated dictionary with ``phone_code_hash``, ``temp_session``, and
            delivery metadata.

        Raises:
            TelegramAuthError: If the code hash expired or phone is invalid.
            TelegramRateLimitError: If Telegram enforces a FloodWait limit.
            TelegramIntegrationError: If Telethon raises an unexpected RPC error.
        """
        client = self._create_client(temp_session)
        try:
            await client.connect()
            sent = await client(
                functions.auth.ResendCodeRequest(
                    phone_number=phone_number,
                    phone_code_hash=phone_code_hash,
                )
            )
            return self._build_code_sent(sent, client.session.save())
        except (PhoneCodeExpiredError, PhoneNumberInvalidError) as exc:
            raise TelegramAuthError("Cannot resend Telegram verification code") from exc
        except FloodWaitError as exc:
            raise TelegramRateLimitError(
                f"Telegram rate limit exceeded; retry after {exc.seconds} seconds",
                retry_after=exc.seconds,
            ) from exc
        except RPCError as exc:
            raise TelegramIntegrationError(
                f"Telegram ResendCodeRequest failed: {exc}"
            ) from exc
        finally:
            await client.disconnect()

    async def cancel_code(
        self,
        phone_number: str,
        phone_code_hash: str,
        temp_session: str,
    ) -> bool:
        """Cancel a pending Telegram OTP verification request cleanly.

        Args:
            phone_number: International phone number used in ``send_code``.
            phone_code_hash: Hash returned by ``send_code``.
            temp_session: Ephemeral ``StringSession`` from ``send_code``.

        Returns:
            ``True`` when Telegram confirms cancellation.

        Raises:
            TelegramIntegrationError: If Telethon raises an unexpected RPC error.
        """
        client = self._create_client(temp_session)
        try:
            await client.connect()
            result = await client(
                functions.auth.CancelCodeRequest(
                    phone_number=phone_number,
                    phone_code_hash=phone_code_hash,
                )
            )
            return bool(result)
        except RPCError as exc:
            raise TelegramIntegrationError(
                f"Telegram CancelCodeRequest failed: {exc}"
            ) from exc
        finally:
            await client.disconnect()

    async def verify_code(
        self,
        phone_number: str,
        code: str,
        phone_code_hash: str,
        temp_session: str,
    ) -> dict:
        """Complete OTP verification, returning either 2FA challenge or session.

        Args:
            phone_number: International phone number used in ``send_code``.
            code: One-time verification code entered by the user.
            phone_code_hash: Hash returned by ``send_code``.
            temp_session: Temporary ``StringSession`` from ``send_code``.

        Returns:
            Dictionary with ``status="2fa_required"`` and ``temp_session``, or
            ``status="authenticated"`` with ``session_string`` and ``user_info``.

        Raises:
            TelegramAuthError: If the OTP code is invalid or expired.
            TelegramRateLimitError: If Telegram enforces a FloodWait limit.
            TelegramIntegrationError: If Telethon raises an unexpected RPC error.
        """
        client = self._create_client(temp_session)
        try:
            await client.connect()
            try:
                user = await client.sign_in(
                    phone=phone_number,
                    code=code,
                    phone_code_hash=phone_code_hash,
                )
            except SessionPasswordNeededError:
                result = TelegramAuthResult(
                    status="2fa_required",
                    temp_session=client.session.save(),
                )
                return result.model_dump(exclude_none=True)

            if user is None:
                user = await client.get_me()
            if user is None:
                raise TelegramAuthError(
                    "Telegram sign_in succeeded without returning a user"
                )

            result = TelegramAuthResult(
                status="authenticated",
                session_string=client.session.save(),
                user_info=_build_user_info(user),
            )
            return result.model_dump(exclude_none=True)
        except (PhoneCodeInvalidError, PhoneCodeExpiredError) as exc:
            raise TelegramAuthError(
                "Invalid or expired Telegram verification code"
            ) from exc
        except FloodWaitError as exc:
            raise TelegramRateLimitError(
                f"Telegram rate limit exceeded; retry after {exc.seconds} seconds",
                retry_after=exc.seconds,
            ) from exc
        except RPCError as exc:
            raise TelegramIntegrationError(f"Telegram sign_in failed: {exc}") from exc
        finally:
            await client.disconnect()

    async def verify_2fa(self, password: str, temp_session: str) -> dict:
        """Complete Telegram two-factor authentication login with account password.

        Args:
            password: Telegram 2FA cloud password.
            temp_session: Ephemeral ``StringSession`` returned when 2FA was required.

        Returns:
            Dictionary with ``status="authenticated"``, ``session_string``, and
            ``user_info``.

        Raises:
            TelegramAuthError: If the 2FA password is incorrect.
            TelegramRateLimitError: If Telegram enforces a FloodWait limit.
            TelegramIntegrationError: If Telethon raises an unexpected RPC error.
        """
        client = self._create_client(temp_session)
        try:
            await client.connect()
            user = await client.sign_in(password=password)
            if user is None:
                user = await client.get_me()
            if user is None:
                raise TelegramAuthError("Telegram 2FA sign_in failed to resolve user")

            result = TelegramAuthResult(
                status="authenticated",
                session_string=client.session.save(),
                user_info=_build_user_info(user),
            )
            return result.model_dump(exclude_none=True)
        except PasswordHashInvalidError as exc:
            raise TelegramAuthError("Invalid Telegram 2FA password") from exc
        except FloodWaitError as exc:
            raise TelegramRateLimitError(
                f"Telegram rate limit exceeded; retry after {exc.seconds} seconds",
                retry_after=exc.seconds,
            ) from exc
        except RPCError as exc:
            raise TelegramIntegrationError(
                f"Telegram 2FA sign_in failed: {exc}"
            ) from exc
        finally:
            await client.disconnect()

    async def list_dialogs(self, session_string: str, limit: int = 100) -> list[dict]:
        """List available Telegram dialogs for conversation selection.

        Args:
            session_string: Authenticated Telethon ``StringSession``.
            limit: Maximum number of dialogs to return.

        Returns:
            List of normalized dialog dictionaries with ``chat_id``, ``name``,
            ``is_group``, ``is_user``, and ``unread_count``.

        Raises:
            TelegramAuthError: If the session string is unauthorized or expired.
            TelegramRateLimitError: If Telegram enforces a FloodWait limit.
            TelegramIntegrationError: If Telethon raises an unexpected RPC error.
        """
        client = self._create_client(session_string)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise TelegramAuthError("Telegram session is not authorized")

            dialogs: list[dict] = []
            async for dialog in client.iter_dialogs(limit=limit):
                normalized = TelegramDialog(
                    chat_id=int(dialog.id),
                    name=str(
                        getattr(dialog, "name", "")
                        or getattr(dialog, "title", "")
                        or ""
                    ),
                    is_group=bool(getattr(dialog, "is_group", False)),
                    is_user=bool(getattr(dialog, "is_user", False)),
                    unread_count=int(getattr(dialog, "unread_count", 0) or 0),
                )
                dialogs.append(normalized.model_dump())
            return dialogs
        except FloodWaitError as exc:
            raise TelegramRateLimitError(
                f"Telegram rate limit exceeded; retry after {exc.seconds} seconds",
                retry_after=exc.seconds,
            ) from exc
        except RPCError as exc:
            raise TelegramIntegrationError(
                f"Failed to list Telegram dialogs: {exc}"
            ) from exc
        finally:
            await client.disconnect()

    @staticmethod
    def _normalize_message(msg: object) -> dict | None:
        """Convert a Telethon ``Message`` into a normalized dict if it has text.

        Args:
            msg: Telethon message object yielded by ``iter_messages``.

        Returns:
            Normalized message dictionary or ``None`` for non-text/empty items.
        """
        text = getattr(msg, "raw_text", None)
        if text is None:
            text = getattr(msg, "message", None)
        if not isinstance(text, str) or not text:
            return None

        msg_date = getattr(msg, "date", None)
        sender_id = getattr(msg, "sender_id", None)
        normalized = TelegramMessage(
            id=int(msg.id),  # type: ignore[attr-defined]
            sender_id=int(sender_id) if sender_id is not None else None,
            is_me=bool(getattr(msg, "out", False)),
            text=text,
            timestamp=msg_date.isoformat() if msg_date is not None else None,
        )
        return normalized.model_dump()

    async def fetch_history(
        self,
        session_string: str,
        chat_id: int,
        limit: int = 500,
    ) -> list[dict]:
        """Extract normalized text message history from a Telegram chat.

        Args:
            session_string: Authenticated Telethon ``StringSession``.
            chat_id: Target Telegram chat or user ID.
            limit: Maximum number of messages to retrieve.

        Returns:
            List of normalized message dictionaries containing ``id``,
            ``sender_id``, ``is_me``, ``text``, and ``timestamp``.

        Raises:
            TelegramAuthError: If the session string is unauthorized or expired.
            TelegramRateLimitError: If Telegram enforces a FloodWait limit.
            TelegramIntegrationError: If Telethon raises an unexpected RPC error.
        """
        client = self._create_client(session_string)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise TelegramAuthError("Telegram session is not authorized")

            messages: list[dict] = []
            try:
                async for msg in client.iter_messages(chat_id, limit=limit):
                    normalized = self._normalize_message(msg)
                    if normalized is not None:
                        messages.append(normalized)
            except ValueError as exc:
                # StringSession does not persist peer access_hash values across
                # disconnects, so non-contact DMs or channels may require warming
                # the in-memory entity cache from dialogs first.
                resolved_peer = None
                async for dialog in client.iter_dialogs():
                    if dialog.id == chat_id:
                        resolved_peer = getattr(dialog, "input_entity", dialog.id)
                        break
                if resolved_peer is None:
                    raise TelegramIntegrationError(
                        f"Telegram chat {chat_id} could not be resolved for this session"
                    ) from exc

                messages = []
                async for msg in client.iter_messages(resolved_peer, limit=limit):
                    normalized = self._normalize_message(msg)
                    if normalized is not None:
                        messages.append(normalized)
            return messages
        except FloodWaitError as exc:
            raise TelegramRateLimitError(
                f"Telegram rate limit exceeded; retry after {exc.seconds} seconds",
                retry_after=exc.seconds,
            ) from exc
        except RPCError as exc:
            raise TelegramIntegrationError(
                f"Failed to fetch Telegram history: {exc}"
            ) from exc
        finally:
            await client.disconnect()


async def send_telegram_code(phone_number: str) -> dict:
    """Send a Telegram verification code using environment-configured API credentials.

    Args:
        phone_number: International phone number (e.g., ``"+213550123456"``).

    Returns:
        Dictionary containing ``phone_code_hash``, ``temp_session``, and optional
        delivery metadata.
    """
    api_id, api_hash = _resolve_credentials()
    return await TelegramBridge(api_id, api_hash).send_code(phone_number)


async def resend_telegram_code(
    phone_number: str,
    phone_code_hash: str,
    temp_session: str,
) -> dict:
    """Resend a Telegram verification code via Telegram's fallback delivery channel.

    Args:
        phone_number: International phone number used in ``send_telegram_code``.
        phone_code_hash: Hash returned by ``send_telegram_code``.
        temp_session: Temporary ``StringSession`` from ``send_telegram_code``.

    Returns:
        Updated dictionary with ``phone_code_hash``, ``temp_session``, and
        delivery metadata.
    """
    api_id, api_hash = _resolve_credentials()
    return await TelegramBridge(api_id, api_hash).resend_code(
        phone_number=phone_number,
        phone_code_hash=phone_code_hash,
        temp_session=temp_session,
    )


async def cancel_telegram_code(
    phone_number: str,
    phone_code_hash: str,
    temp_session: str,
) -> bool:
    """Cancel a pending Telegram OTP verification code request.

    Args:
        phone_number: International phone number used in ``send_telegram_code``.
        phone_code_hash: Hash returned by ``send_telegram_code``.
        temp_session: Temporary ``StringSession`` from ``send_telegram_code``.

    Returns:
        ``True`` if Telegram accepted the cancellation.
    """
    api_id, api_hash = _resolve_credentials()
    return await TelegramBridge(api_id, api_hash).cancel_code(
        phone_number=phone_number,
        phone_code_hash=phone_code_hash,
        temp_session=temp_session,
    )


async def verify_telegram_code(
    phone_number: str,
    code: str,
    phone_code_hash: str,
    temp_session: str,
) -> dict:
    """Verify a Telegram OTP login code and return session or 2FA status.

    Args:
        phone_number: International phone number used in ``send_telegram_code``.
        code: Verification code received by the user.
        phone_code_hash: Hash returned by ``send_telegram_code``.
        temp_session: Temporary ``StringSession`` returned by ``send_telegram_code``.

    Returns:
        Dictionary with ``status="2fa_required"`` and ``temp_session``, or
        ``status="authenticated"`` with ``session_string`` and ``user_info``.
    """
    api_id, api_hash = _resolve_credentials()
    return await TelegramBridge(api_id, api_hash).verify_code(
        phone_number=phone_number,
        code=code,
        phone_code_hash=phone_code_hash,
        temp_session=temp_session,
    )


async def verify_telegram_2fa(password: str, temp_session: str) -> dict:
    """Complete Telegram 2FA authentication with the user's cloud password.

    Args:
        password: Telegram 2FA cloud password.
        temp_session: Temporary ``StringSession`` from ``verify_telegram_code``.

    Returns:
        Dictionary with ``status="authenticated"``, ``session_string``, and
        ``user_info``.
    """
    api_id, api_hash = _resolve_credentials()
    return await TelegramBridge(api_id, api_hash).verify_2fa(
        password=password,
        temp_session=temp_session,
    )


async def list_telegram_dialogs(session_string: str, limit: int = 100) -> list[dict]:
    """List Telegram dialogs for an authenticated ``StringSession``.

    Args:
        session_string: Authenticated Telethon ``StringSession``.
        limit: Maximum number of dialogs to fetch.

    Returns:
        List of dialog summaries with ``chat_id``, ``name``, ``is_group``,
        ``is_user``, and ``unread_count``.
    """
    api_id, api_hash = _resolve_credentials()
    return await TelegramBridge(api_id, api_hash).list_dialogs(
        session_string=session_string,
        limit=limit,
    )


async def fetch_telegram_history(
    session_string: str,
    chat_id: int,
    limit: int = 500,
) -> list[dict]:
    """Fetch normalized text message history for a Telegram chat.

    Args:
        session_string: Authenticated Telethon ``StringSession``.
        chat_id: Target Telegram chat or user ID.
        limit: Maximum number of messages to retrieve.

    Returns:
        List of normalized message dictionaries containing ``id``,
        ``sender_id``, ``is_me``, ``text``, and ``timestamp``.
    """
    api_id, api_hash = _resolve_credentials()
    return await TelegramBridge(api_id, api_hash).fetch_history(
        session_string=session_string,
        chat_id=chat_id,
        limit=limit,
    )
