from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)

from integrations import telegram
from integrations.config import IntegrationsConfig
from integrations.exceptions import (
    IntegrationConfigError,
    TelegramAuthError,
    TelegramRateLimitError,
)


class FakeSession:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def save(self) -> str:
        return self.value


class FakeTelegramClient:
    def __init__(self, session_value: str = "saved-session") -> None:
        self.session = FakeSession(session_value)
        self.connected = False
        self.disconnected = False
        self.authorized = True
        self.sign_in_calls: list[dict] = []
        self.dialogs: list[SimpleNamespace] = []
        self.messages: list[SimpleNamespace] = []
        self.send_code_exc: Exception | None = None
        self.sign_in_exc: Exception | None = None
        self.dialogs_exc: Exception | None = None
        self.history_exc: Exception | None = None
        self.user = SimpleNamespace(
            id=12345,
            username="kifi_user",
            first_name="Kifi",
            last_name="Tester",
            phone="+213550000000",
        )

    async def connect(self) -> None:
        self.connected = True

    async def disconnect(self) -> None:
        self.disconnected = True

    async def is_user_authorized(self) -> bool:
        return self.authorized

    async def send_code_request(self, phone_number: str) -> SimpleNamespace:
        if self.send_code_exc:
            raise self.send_code_exc
        self.session.value = f"temp:{phone_number}"
        return SimpleNamespace(phone_code_hash="hash-123")

    async def sign_in(self, **kwargs):
        self.sign_in_calls.append(kwargs)
        if self.sign_in_exc:
            raise self.sign_in_exc
        self.session.value = "auth-session-string"
        return self.user

    async def iter_dialogs(self, limit: int = 100):
        if self.dialogs_exc:
            raise self.dialogs_exc
        for dialog in self.dialogs[:limit]:
            yield dialog

    async def iter_messages(self, chat_id: int, limit: int = 500):
        if self.history_exc:
            raise self.history_exc
        for msg in self.messages[:limit]:
            yield msg


@pytest.fixture
def telegram_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_API_ID", "123456")
    monkeypatch.setenv("TELEGRAM_API_HASH", "0123456789abcdef")


def test_missing_telegram_credentials_raises(monkeypatch):
    monkeypatch.delenv("TELEGRAM_API_ID", raising=False)
    monkeypatch.delenv("TELEGRAM_API_HASH", raising=False)
    monkeypatch.setattr(
        telegram,
        "settings",
        IntegrationsConfig(telegram_api_id=None, telegram_api_hash=None),
    )
    with pytest.raises(IntegrationConfigError):
        telegram._resolve_credentials()


@pytest.mark.asyncio
async def test_send_telegram_code(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake)

    result = await telegram.send_telegram_code("+213550000000")

    assert result == {"phone_code_hash": "hash-123", "temp_session": "temp:+213550000000"}
    assert fake.connected is True
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_verify_telegram_code_authenticated(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake)

    result = await telegram.verify_telegram_code(
        "+213550000000", "99999", "hash-123", "temp-session"
    )

    assert result["status"] == "authenticated"
    assert result["session_string"] == "auth-session-string"
    assert result["user_info"] == {
        "id": 12345,
        "username": "kifi_user",
        "first_name": "Kifi",
        "last_name": "Tester",
        "phone": "+213550000000",
    }
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_verify_telegram_code_requires_2fa(monkeypatch, telegram_env):
    fake = FakeTelegramClient(session_value="temp-after-otp")
    fake.sign_in_exc = SessionPasswordNeededError(request=None)
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake)

    result = await telegram.verify_telegram_code(
        "+213550000000", "99999", "hash-123", "temp-session"
    )

    assert result == {"status": "2fa_required", "temp_session": "temp-after-otp"}
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_verify_telegram_code_invalid_raises(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    fake.sign_in_exc = PhoneCodeInvalidError(request=None)
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake)

    with pytest.raises(TelegramAuthError):
        await telegram.verify_telegram_code("+213550000000", "00000", "hash-123", "temp-session")
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_verify_telegram_2fa_success_and_bad_password(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake)

    result = await telegram.verify_telegram_2fa("secret-pw", "temp-after-otp")
    assert result["status"] == "authenticated"
    assert result["session_string"] == "auth-session-string"
    assert result["user_info"]["id"] == 12345
    assert fake.disconnected is True

    fake_bad = FakeTelegramClient()
    fake_bad.sign_in_exc = PasswordHashInvalidError(request=None)
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake_bad)

    with pytest.raises(TelegramAuthError):
        await telegram.verify_telegram_2fa("wrong", "temp-after-otp")
    assert fake_bad.disconnected is True


@pytest.mark.asyncio
async def test_list_telegram_dialogs(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    fake.dialogs = [
        SimpleNamespace(id=101, name="Ayoub", is_group=False, is_user=True, unread_count=2),
        SimpleNamespace(id=-202, name="ENSIA Group", is_group=True, is_user=False, unread_count=0),
    ]
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake)

    dialogs = await telegram.list_telegram_dialogs("auth-session", limit=10)

    assert dialogs == [
        {"chat_id": 101, "name": "Ayoub", "is_group": False, "is_user": True, "unread_count": 2},
        {"chat_id": -202, "name": "ENSIA Group", "is_group": True, "is_user": False, "unread_count": 0},
    ]
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_fetch_telegram_history_normalizes_and_disconnects_on_flood(monkeypatch, telegram_env):
    ts = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    fake = FakeTelegramClient()
    fake.messages = [
        SimpleNamespace(id=1, sender_id=101, out=False, raw_text="Salam", date=ts),
        SimpleNamespace(id=2, sender_id=12345, out=True, raw_text="Labas", date=ts),
        SimpleNamespace(id=3, sender_id=101, out=False, raw_text="", date=ts),
    ]
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: fake)

    messages = await telegram.fetch_telegram_history("auth-session", chat_id=101, limit=50)

    assert messages == [
        {"id": 1, "sender_id": 101, "is_me": False, "text": "Salam", "timestamp": ts.isoformat()},
        {"id": 2, "sender_id": 12345, "is_me": True, "text": "Labas", "timestamp": ts.isoformat()},
    ]
    assert fake.disconnected is True

    flood_client = FakeTelegramClient()
    flood_err = FloodWaitError(request=None, capture=42)
    flood_client.history_exc = flood_err
    monkeypatch.setattr(telegram.TelegramBridge, "_create_client", lambda self, s=None: flood_client)

    with pytest.raises(TelegramRateLimitError) as exc_info:
        await telegram.fetch_telegram_history("auth-session", chat_id=101)
    assert exc_info.value.retry_after == 42
    assert flood_client.disconnected is True
