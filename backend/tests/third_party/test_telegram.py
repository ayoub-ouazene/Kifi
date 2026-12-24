from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    RPCError,
    SessionPasswordNeededError,
)

from integrations import telegram
from integrations.config import IntegrationsConfig
from integrations.exceptions import (
    IntegrationConfigError,
    TelegramAuthError,
    TelegramIntegrationError,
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

    async def __call__(self, request):
        self.session.value = "temp-resent"
        return SimpleNamespace(
            phone_code_hash="hash-resent",
            type=SimpleNamespace(),
            next_type=None,
            timeout=60,
        )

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
    monkeypatch.setenv("TELEGRAM_API_HASH", "test-telegram-hash")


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
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    result = await telegram.send_telegram_code("+213550000000")

    assert result == {
        "phone_code_hash": "hash-123",
        "temp_session": "temp:+213550000000",
    }
    assert fake.connected is True
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_verify_telegram_code_authenticated(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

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
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    result = await telegram.verify_telegram_code(
        "+213550000000", "99999", "hash-123", "temp-session"
    )

    assert result == {"status": "2fa_required", "temp_session": "temp-after-otp"}
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_verify_telegram_code_invalid_raises(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    fake.sign_in_exc = PhoneCodeInvalidError(request=None)
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    with pytest.raises(TelegramAuthError):
        await telegram.verify_telegram_code(
            "+213550000000", "00000", "hash-123", "temp-session"
        )
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_verify_telegram_2fa_success_and_bad_password(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    result = await telegram.verify_telegram_2fa("secret-pw", "temp-after-otp")
    assert result["status"] == "authenticated"
    assert result["session_string"] == "auth-session-string"
    assert result["user_info"]["id"] == 12345
    assert fake.disconnected is True

    fake_bad = FakeTelegramClient()
    fake_bad.sign_in_exc = PasswordHashInvalidError(request=None)
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake_bad
    )

    with pytest.raises(TelegramAuthError):
        await telegram.verify_telegram_2fa("wrong", "temp-after-otp")
    assert fake_bad.disconnected is True


@pytest.mark.asyncio
async def test_list_telegram_dialogs(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    fake.dialogs = [
        SimpleNamespace(
            id=101, name="Ayoub", is_group=False, is_user=True, unread_count=2
        ),
        SimpleNamespace(
            id=-202, name="ENSIA Group", is_group=True, is_user=False, unread_count=0
        ),
    ]
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    dialogs = await telegram.list_telegram_dialogs("auth-session", limit=10)

    assert dialogs == [
        {
            "chat_id": 101,
            "name": "Ayoub",
            "is_group": False,
            "is_user": True,
            "unread_count": 2,
        },
        {
            "chat_id": -202,
            "name": "ENSIA Group",
            "is_group": True,
            "is_user": False,
            "unread_count": 0,
        },
    ]
    assert fake.disconnected is True


@pytest.mark.asyncio
async def test_fetch_telegram_history_normalizes_and_disconnects_on_flood(
    monkeypatch, telegram_env
):
    ts = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    fake = FakeTelegramClient()
    fake.messages = [
        SimpleNamespace(id=1, sender_id=101, out=False, raw_text="Salam", date=ts),
        SimpleNamespace(id=2, sender_id=12345, out=True, raw_text="Labas", date=ts),
        SimpleNamespace(id=3, sender_id=101, out=False, raw_text="", date=ts),
    ]
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    messages = await telegram.fetch_telegram_history(
        "auth-session", chat_id=101, limit=50
    )

    assert messages == [
        {
            "id": 1,
            "sender_id": 101,
            "is_me": False,
            "text": "Salam",
            "timestamp": ts.isoformat(),
        },
        {
            "id": 2,
            "sender_id": 12345,
            "is_me": True,
            "text": "Labas",
            "timestamp": ts.isoformat(),
        },
    ]
    assert fake.disconnected is True

    flood_client = FakeTelegramClient()
    flood_err = FloodWaitError(request=None, capture=42)
    flood_client.history_exc = flood_err
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: flood_client
    )

    with pytest.raises(TelegramRateLimitError) as exc_info:
        await telegram.fetch_telegram_history("auth-session", chat_id=101)
    assert exc_info.value.retry_after == 42
    assert flood_client.disconnected is True


@pytest.mark.asyncio
async def test_fetch_telegram_history_resolves_peer_via_dialogs_and_rejects_bad_session(
    monkeypatch, telegram_env
):
    with pytest.raises(TelegramAuthError):
        await telegram.fetch_telegram_history("not-a-valid-string-session", chat_id=101)

    ts = datetime(2026, 12, 9, 11, 0, tzinfo=UTC)
    resolved_marker = object()

    class UncachedPeerClient(FakeTelegramClient):
        async def iter_messages(self, chat_id, limit: int = 500):
            if chat_id == 999:
                raise ValueError(
                    "Could not find the input entity for PeerUser(user_id=999)"
                )
            assert chat_id is resolved_marker
            for msg in self.messages[:limit]:
                yield msg

    fake = UncachedPeerClient()
    fake.dialogs = [SimpleNamespace(id=999, input_entity=resolved_marker)]
    fake.messages = [
        SimpleNamespace(id=10, sender_id=999, out=False, raw_text="Wesh", date=ts)
    ]
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    messages = await telegram.fetch_telegram_history(
        "auth-session", chat_id=999, limit=10
    )
    assert messages == [
        {
            "id": 10,
            "sender_id": 999,
            "is_me": False,
            "text": "Wesh",
            "timestamp": ts.isoformat(),
        }
    ]
    assert fake.disconnected is True

    fake_missing = UncachedPeerClient()
    fake_missing.dialogs = []
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake_missing
    )
    with pytest.raises(TelegramIntegrationError):
        await telegram.fetch_telegram_history("auth-session", chat_id=999)
    assert fake_missing.disconnected is True


@pytest.mark.asyncio
async def test_send_and_resend_telegram_code_include_delivery_metadata(
    monkeypatch, telegram_env
):
    fake = FakeTelegramClient()
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    resent = await telegram.resend_telegram_code(
        "+213550000000", "hash-123", "temp-session"
    )
    assert resent == {
        "phone_code_hash": "hash-resent",
        "temp_session": "temp-resent",
        "delivery_type": "SimpleNamespace",
        "timeout": 60,
    }
    assert fake.disconnected is True

    cancelled = await telegram.cancel_telegram_code(
        "+213550000000", "hash-123", "temp-session"
    )
    assert cancelled is True
    assert fake.disconnected is True


def test_create_client_passes_device_metadata(monkeypatch, telegram_env):
    captured: dict = {}

    class DummyClient:
        def __init__(self, session, api_id, api_hash, **kwargs):
            captured["session"] = session
            captured["api_id"] = api_id
            captured["api_hash"] = api_hash
            captured["kwargs"] = kwargs

    monkeypatch.setattr(telegram, "TelegramClient", DummyClient)
    bridge = telegram.TelegramBridge(123456, "hash-abc")
    bridge._create_client()

    assert captured["api_id"] == 123456
    assert captured["api_hash"] == "hash-abc"
    assert captured["kwargs"]["device_model"] == "Kifi Desktop"
    assert captured["kwargs"]["system_version"] == "Windows 11"
    assert captured["kwargs"]["app_version"] == "5.9.0"


@pytest.mark.asyncio
async def test_open_client_disconnects_on_exit(monkeypatch, telegram_env):
    fake = FakeTelegramClient()
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake
    )

    bridge = telegram.TelegramBridge(123456, "hash-abc")
    async with bridge.open_client() as client:
        assert client is fake
        assert fake.connected is True
        assert fake.disconnected is False

    assert fake.disconnected is True


def test_non_integer_telegram_api_id_raises(monkeypatch):
    monkeypatch.setenv("TELEGRAM_API_ID", "not-an-int")
    monkeypatch.setenv("TELEGRAM_API_HASH", "test-hash")
    with pytest.raises(IntegrationConfigError):
        telegram._resolve_credentials()


@pytest.mark.asyncio
async def test_telegram_error_branches_and_unauthorized_paths(
    monkeypatch, telegram_env
):
    rpc_err = RPCError(request=None, message="boom")
    flood_err = FloodWaitError(request=None, capture=7)

    # send_code error branches
    for exc, expected in (
        (PhoneNumberInvalidError(request=None), TelegramAuthError),
        (flood_err, TelegramRateLimitError),
        (rpc_err, TelegramIntegrationError),
    ):
        fake = FakeTelegramClient()
        fake.send_code_exc = exc
        monkeypatch.setattr(
            telegram.TelegramBridge, "_create_client", lambda self, s=None, c=fake: c
        )
        with pytest.raises(expected):
            await telegram.send_telegram_code("+213550000000")
        assert fake.disconnected is True

    # resend_code error branches
    for exc, expected in (
        (PhoneCodeExpiredError(request=None), TelegramAuthError),
        (flood_err, TelegramRateLimitError),
        (rpc_err, TelegramIntegrationError),
    ):

        class _ResendFailClient(FakeTelegramClient):
            async def __call__(self, request, _e=exc):
                raise _e

        fake = _ResendFailClient()
        monkeypatch.setattr(
            telegram.TelegramBridge, "_create_client", lambda self, s=None, c=fake: c
        )
        with pytest.raises(expected):
            await telegram.resend_telegram_code("+213550000000", "h", "s")
        assert fake.disconnected is True

    # cancel_code RPC error
    class _CancelFailClient(FakeTelegramClient):
        async def __call__(self, request):
            raise rpc_err

    fake_cancel = _CancelFailClient()
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake_cancel
    )
    with pytest.raises(TelegramIntegrationError):
        await telegram.cancel_telegram_code("+213550000000", "h", "s")
    assert fake_cancel.disconnected is True

    # verify_code & verify_2fa flood/RPC errors
    for exc, expected in (
        (flood_err, TelegramRateLimitError),
        (rpc_err, TelegramIntegrationError),
    ):
        fake = FakeTelegramClient()
        fake.sign_in_exc = exc
        monkeypatch.setattr(
            telegram.TelegramBridge, "_create_client", lambda self, s=None, c=fake: c
        )
        with pytest.raises(expected):
            await telegram.verify_telegram_code("+213550000000", "123", "h", "s")
        assert fake.disconnected is True

        fake2 = FakeTelegramClient()
        fake2.sign_in_exc = exc
        monkeypatch.setattr(
            telegram.TelegramBridge, "_create_client", lambda self, s=None, c=fake2: c
        )
        with pytest.raises(expected):
            await telegram.verify_telegram_2fa("pw", "s")
        assert fake2.disconnected is True

    # list_dialogs unauthorized, flood, and RPC errors
    fake_unauth = FakeTelegramClient()
    fake_unauth.authorized = False
    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: fake_unauth
    )
    with pytest.raises(TelegramAuthError):
        await telegram.list_telegram_dialogs("s")
    with pytest.raises(TelegramAuthError):
        await telegram.fetch_telegram_history("s", chat_id=1)
    assert fake_unauth.disconnected is True

    for exc, expected in (
        (flood_err, TelegramRateLimitError),
        (rpc_err, TelegramIntegrationError),
    ):
        fake = FakeTelegramClient()
        fake.dialogs_exc = exc
        monkeypatch.setattr(
            telegram.TelegramBridge, "_create_client", lambda self, s=None, c=fake: c
        )
        with pytest.raises(expected):
            await telegram.list_telegram_dialogs("s")
        assert fake.disconnected is True

    # _normalize_message fallback to .message when raw_text is None
    msg = SimpleNamespace(
        id=99, raw_text=None, message="Fallback msg", sender_id=1, out=False, date=None
    )
    assert telegram.TelegramBridge._normalize_message(msg) == {
        "id": 99,
        "sender_id": 1,
        "is_me": False,
        "text": "Fallback msg",
        "timestamp": None,
    }
