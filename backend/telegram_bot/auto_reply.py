"""Platform-scoped auto-reply control schemas, resolver, and store protocol."""

import hashlib
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field, field_validator

ContactStatus = Literal["active", "paused_manual", "paused_until"]
ContactToggleStatus = Literal["active", "paused_manual"]
EffectiveBlockReason = Literal[
    "active",
    "global_paused",
    "platform_paused",
    "contact_paused_manual",
    "contact_paused_until",
]

DEFAULT_PLATFORMS: tuple[str, ...] = (
    "telegram",
    "instagram",
    "messenger",
    "whatsapp",
)

_PLATFORM_DISPLAY_NAMES: dict[str, str] = {
    "telegram": "Telegram",
    "instagram": "Instagram",
    "messenger": "Messenger",
    "facebook": "Facebook",
    "whatsapp": "WhatsApp",
}


def normalize_platform(platform: str) -> str:
    """Normalize a platform identifier to lowercase stripped form."""
    cleaned = platform.strip().lower()
    if not cleaned:
        raise ValueError("platform must not be blank")
    return cleaned


def format_platform_label(platform: str) -> str:
    """Return a clean human-readable display name for *platform*."""
    norm = platform.strip().lower()
    return _PLATFORM_DISPLAY_NAMES.get(norm, norm.replace("_", " ").title())


def _to_utc(dt: datetime) -> datetime:
    """Ensure *dt* is timezone-aware in UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class ContactKey(BaseModel):
    """Composite identity key uniquely identifying a contact on a platform.

    Attributes:
        workspace_id: Owning workspace identifier.
        platform: Normalized platform slug (e.g., ``"instagram"``, ``"telegram"``).
        contact_id: Platform-specific contact identifier.
    """

    workspace_id: str = Field(min_length=1, description="Workspace identifier.")
    platform: str = Field(min_length=1, description="Platform slug.")
    contact_id: str = Field(min_length=1, description="Platform contact ID.")

    @field_validator("platform")
    @classmethod
    def _normalize_platform(cls, value: str) -> str:
        """Normalize platform slug to lowercase."""
        return normalize_platform(value)

    def as_tuple(self) -> tuple[str, str, str]:
        """Return ``(workspace_id, platform, contact_id)`` tuple key."""
        return (self.workspace_id, self.platform, self.contact_id)


class ContactRecord(BaseModel):
    """Saved auto-reply configuration for a contact on a specific platform.

    Attributes:
        workspace_id: Owning workspace identifier.
        platform: Normalized platform slug.
        contact_id: Platform-specific contact identifier.
        display_name: Human-readable contact display name.
        handle: Optional platform handle/username.
        status: Saved contact status (``active``, ``paused_manual``, ``paused_until``).
        paused_until: Optional UTC expiry timestamp when ``status == "paused_until"``.
    """

    workspace_id: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    contact_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    handle: str | None = Field(default=None)
    status: ContactStatus = Field(default="active")
    paused_until: datetime | None = Field(default=None)

    @field_validator("platform")
    @classmethod
    def _normalize_platform(cls, value: str) -> str:
        """Normalize platform slug to lowercase."""
        return normalize_platform(value)

    @property
    def key(self) -> ContactKey:
        """Return the composite :class:`ContactKey` for this contact."""
        return ContactKey(
            workspace_id=self.workspace_id,
            platform=self.platform,
            contact_id=self.contact_id,
        )


class AutoReplyOverview(BaseModel):
    """Snapshot of global, per-platform, and per-contact auto-reply state."""

    workspace_id: str
    global_paused: bool = False
    platform_paused: dict[str, bool] = Field(default_factory=dict)
    contacts: list[ContactRecord] = Field(default_factory=list)


class EffectiveReplyDecision(BaseModel):
    """Result of evaluating 3-level auto-reply precedence for one contact."""

    allowed: bool
    reason: EffectiveBlockReason
    saved_contact_status: str


def is_contact_currently_paused(
    contact: ContactRecord,
    *,
    now: datetime | None = None,
) -> bool:
    """Return ``True`` if *contact*'s own saved state currently pauses replies."""
    if contact.status == "paused_manual":
        return True
    if contact.status == "paused_until" and contact.paused_until is not None:
        current = _to_utc(now or datetime.now(UTC))
        return _to_utc(contact.paused_until) > current
    return False


def resolve_effective_status(
    *,
    global_paused: bool,
    platform_paused: dict[str, bool],
    platform: str,
    contact: ContactRecord | None,
    now: datetime | None = None,
) -> EffectiveReplyDecision:
    """Evaluate non-destructive 3-level auto-reply precedence.

    Precedence:
        1. ``global_paused`` -> blocked (``global_paused``).
        2. ``platform_paused.get(platform, False)`` -> blocked (``platform_paused``).
        3. Contact state:
           - ``paused_manual`` -> blocked (``contact_paused_manual``).
           - ``paused_until`` in the future -> blocked (``contact_paused_until``).
           - Otherwise (including expired ``paused_until``) -> allowed (``active``).

    Args:
        global_paused: Workspace-level global pause flag.
        platform_paused: Mapping of normalized platform slug -> paused flag.
        platform: Target contact's platform.
        contact: Optional contact record for ``(workspace_id, platform, contact_id)``.
        now: Optional UTC reference timestamp (defaults to ``datetime.now(UTC)``).

    Returns:
        Evaluated :class:`EffectiveReplyDecision` preserving ``saved_contact_status``.
    """
    norm_platform = normalize_platform(platform)
    saved_status = contact.status if contact is not None else "active"

    if global_paused:
        return EffectiveReplyDecision(
            allowed=False,
            reason="global_paused",
            saved_contact_status=saved_status,
        )

    normalized_platforms = {
        k.strip().lower(): bool(v) for k, v in platform_paused.items()
    }
    if normalized_platforms.get(norm_platform, False):
        return EffectiveReplyDecision(
            allowed=False,
            reason="platform_paused",
            saved_contact_status=saved_status,
        )

    if contact is not None:
        if contact.status == "paused_manual":
            return EffectiveReplyDecision(
                allowed=False,
                reason="contact_paused_manual",
                saved_contact_status=saved_status,
            )
        if contact.status == "paused_until" and contact.paused_until is not None:
            current = _to_utc(now or datetime.now(UTC))
            if _to_utc(contact.paused_until) > current:
                return EffectiveReplyDecision(
                    allowed=False,
                    reason="contact_paused_until",
                    saved_contact_status=saved_status,
                )

    return EffectiveReplyDecision(
        allowed=True,
        reason="active",
        saved_contact_status=saved_status,
    )


class AutoReplyControlStore(Protocol):
    """Async storage contract for global, per-platform, and per-contact controls."""

    async def resolve_workspace_by_chat_id(self, telegram_chat_id: int) -> str | None:
        """Return the linked ``workspace_id`` for *telegram_chat_id*, or ``None``."""
        ...

    async def get_overview(self, workspace_id: str) -> AutoReplyOverview:
        """Return a snapshot of global, platform, and contact auto-reply state."""
        ...

    async def set_global_paused(self, workspace_id: str, paused: bool) -> None:
        """Toggle global pause without overwriting platform or contact states."""
        ...

    async def set_platform_paused(
        self, workspace_id: str, platform: str, paused: bool
    ) -> None:
        """Toggle one platform pause without overwriting contact states."""
        ...

    async def set_contact_status(
        self, key: ContactKey, status: ContactToggleStatus
    ) -> ContactRecord:
        """Update only ``(workspace_id, platform, contact_id)`` status."""
        ...

    async def can_auto_reply(
        self, key: ContactKey, now: datetime | None = None
    ) -> EffectiveReplyDecision:
        """Resolve effective auto-reply permission for *key*."""
        ...


class InMemoryAutoReplyControlStore:
    """Default in-memory :class:`AutoReplyControlStore` for local testing."""

    def __init__(self) -> None:
        """Initialize empty workspace links, flags, and contact mappings."""
        self._chat_to_workspace: dict[int, str] = {}
        self._global_paused: dict[str, bool] = {}
        self._platform_paused: dict[str, dict[str, bool]] = {}
        self._contacts: dict[tuple[str, str, str], ContactRecord] = {}

    def link_chat(self, telegram_chat_id: int, workspace_id: str) -> None:
        """Associate a Telegram ``chat_id`` with *workspace_id*."""
        self._chat_to_workspace[telegram_chat_id] = workspace_id

    def seed_contact(self, record: ContactRecord) -> None:
        """Register or replace a contact record keyed by ``(ws, platform, id)``."""
        key = record.key.as_tuple()
        self._contacts[key] = record.model_copy(deep=True)
        platforms = self._platform_paused.setdefault(record.workspace_id, {})
        platforms.setdefault(record.platform, False)

    def register_platform(
        self, workspace_id: str, platform: str, *, paused: bool = False
    ) -> None:
        """Ensure *platform* appears in *workspace_id*'s overview."""
        norm = normalize_platform(platform)
        platforms = self._platform_paused.setdefault(workspace_id, {})
        platforms[norm] = paused

    async def resolve_workspace_by_chat_id(self, telegram_chat_id: int) -> str | None:
        """Look up the workspace linked to *telegram_chat_id*."""
        return self._chat_to_workspace.get(telegram_chat_id)

    async def get_overview(self, workspace_id: str) -> AutoReplyOverview:
        """Return a deep-copied snapshot of *workspace_id*'s auto-reply settings."""
        contacts = [
            rec.model_copy(deep=True)
            for (ws_id, _plat, _cid), rec in self._contacts.items()
            if ws_id == workspace_id
        ]
        contacts.sort(key=lambda c: (c.platform, c.display_name.lower(), c.contact_id))

        platforms = dict(self._platform_paused.get(workspace_id, {}))
        for contact in contacts:
            platforms.setdefault(contact.platform, False)

        return AutoReplyOverview(
            workspace_id=workspace_id,
            global_paused=self._global_paused.get(workspace_id, False),
            platform_paused=dict(sorted(platforms.items())),
            contacts=contacts,
        )

    async def set_global_paused(self, workspace_id: str, paused: bool) -> None:
        """Set workspace-level ``global_paused`` flag non-destructively."""
        self._global_paused[workspace_id] = bool(paused)

    async def set_platform_paused(
        self, workspace_id: str, platform: str, paused: bool
    ) -> None:
        """Set one platform's pause flag without touching contact rows."""
        norm = normalize_platform(platform)
        platforms = self._platform_paused.setdefault(workspace_id, {})
        platforms[norm] = bool(paused)

    async def set_contact_status(
        self, key: ContactKey, status: ContactToggleStatus
    ) -> ContactRecord:
        """Set saved status strictly for ``(workspace_id, platform, contact_id)``."""
        tuple_key = key.as_tuple()
        existing = self._contacts.get(tuple_key)
        if existing is None:
            record = ContactRecord(
                workspace_id=key.workspace_id,
                platform=key.platform,
                contact_id=key.contact_id,
                display_name=key.contact_id,
                status=status,
                paused_until=None,
            )
        else:
            record = existing.model_copy(
                update={"status": status, "paused_until": None}
            )
        self._contacts[tuple_key] = record
        platforms = self._platform_paused.setdefault(key.workspace_id, {})
        platforms.setdefault(key.platform, False)
        return record.model_copy(deep=True)

    async def can_auto_reply(
        self, key: ContactKey, now: datetime | None = None
    ) -> EffectiveReplyDecision:
        """Evaluate 3-level effective auto-reply status for *key*."""
        contact = self._contacts.get(key.as_tuple())
        return resolve_effective_status(
            global_paused=self._global_paused.get(key.workspace_id, False),
            platform_paused=self._platform_paused.get(key.workspace_id, {}),
            platform=key.platform,
            contact=contact,
            now=now,
        )


def build_demo_auto_reply_store(
    workspace_id: str = "ws-local-test",
) -> InMemoryAutoReplyControlStore:
    """Create a pre-populated in-memory control store for local Telegram testing.

    Includes duplicate contact name ``"Ahmed"`` on both ``instagram`` and
    ``telegram``, plus >8 contacts on ``telegram`` to test pagination.
    """
    store = InMemoryAutoReplyControlStore()
    for plat in DEFAULT_PLATFORMS:
        store.register_platform(workspace_id, plat, paused=False)

    samples = [
        # Same display name "Ahmed" across two separate platforms.
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001001",
            display_name="Ahmed",
            handle="@ahmed_tg",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="instagram",
            contact_id="ig_psid_8877665544332211009988776655443322",
            display_name="Ahmed",
            handle="@ahmed.ig",
            status="paused_manual",
        ),
        # Extra Telegram contacts (9 total -> 2 pages at 6/page).
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001002",
            display_name="Karim",
            handle="@karim_dz",
            status="paused_manual",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001003",
            display_name="Yasmine",
            handle="@yasmine_k",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001004",
            display_name="Sofiane",
            handle="@sofiane_dev",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001005",
            display_name="Amine",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001006",
            display_name="Rania",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001007",
            display_name="Walid",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001008",
            display_name="Lina",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="telegram",
            contact_id="tg_1001009",
            display_name="Nadir",
            status="active",
        ),
        # Instagram, Messenger.
        ContactRecord(
            workspace_id=workspace_id,
            platform="instagram",
            contact_id="ig_psid_1122334455667788990011223344556677",
            display_name="Meriem",
            handle="@meriem.b",
            status="active",
        ),
        ContactRecord(
            workspace_id=workspace_id,
            platform="messenger",
            contact_id="msgr_psid_99887766554433221100998877665544",
            display_name="Tarek",
            status="active",
        ),
    ]
    for sample in samples:
        store.seed_contact(sample)
    return store


def _to_base36(value: int) -> str:
    """Encode a non-negative integer as compact lowercase base-36."""
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    if value == 0:
        return "0"
    out: list[str] = []
    num = value
    while num > 0:
        num, rem = divmod(num, 36)
        out.append(chars[rem])
    return "".join(reversed(out))


def _stable_ref(prefix: str, *parts: str, length: int = 10) -> str:
    """Derive a compact deterministic base-36 ref across processes/restarts."""
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()
    token = _to_base36(int.from_bytes(digest[:8], "big")).rjust(length, "0")
    return f"{prefix}{token[:length]}"


class ControlCallbackRefs:
    """Bounded short-ID reference registry keeping ``callback_data`` <= 64 bytes.

    Uses deterministic base-36 digests so two separate instances (or a
    restarted serverless replica) produce identical short button tokens,
    plus LRU lookup caches re-hydratable via :meth:`warm_from_overview`.
    """

    def __init__(self, max_entries: int = 5_000) -> None:
        """Initialize bounded LRU maps for platform and contact references."""
        self._max_entries = max(16, max_entries)
        self._plat_to_ref: dict[tuple[str, str], str] = {}
        self._ref_to_plat: OrderedDict[str, tuple[str, str]] = OrderedDict()
        self._contact_to_ref: dict[tuple[str, str, str], str] = {}
        self._ref_to_contact: OrderedDict[str, tuple[str, str, str]] = OrderedDict()

    def get_platform_ref(self, workspace_id: str, platform: str) -> str:
        """Return a stable deterministic short ref for ``(workspace_id, platform)``."""
        norm = normalize_platform(platform)
        key = (workspace_id, norm)
        existing = self._plat_to_ref.get(key)
        if existing is not None:
            self._ref_to_plat.move_to_end(existing)
            return existing
        ref = _stable_ref("p", workspace_id, norm, length=10)
        self._plat_to_ref[key] = ref
        self._ref_to_plat[ref] = key
        if len(self._ref_to_plat) > self._max_entries:
            _old_ref, old_key = self._ref_to_plat.popitem(last=False)
            self._plat_to_ref.pop(old_key, None)
        return ref

    def resolve_platform_ref(self, ref: str) -> tuple[str, str] | None:
        """Resolve *ref* to ``(workspace_id, platform)`` or ``None`` if expired."""
        entry = self._ref_to_plat.get(ref)
        if entry is not None:
            self._ref_to_plat.move_to_end(ref)
        return entry

    def get_contact_ref(self, key: ContactKey) -> str:
        """Return a stable deterministic short ref for ``(ws, platform, contact_id)``."""
        tuple_key = key.as_tuple()
        existing = self._contact_to_ref.get(tuple_key)
        if existing is not None:
            self._ref_to_contact.move_to_end(existing)
            return existing
        ref = _stable_ref("c", *tuple_key, length=12)
        self._contact_to_ref[tuple_key] = ref
        self._ref_to_contact[ref] = tuple_key
        if len(self._ref_to_contact) > self._max_entries:
            _old_ref, old_key = self._ref_to_contact.popitem(last=False)
            self._contact_to_ref.pop(old_key, None)
        return ref

    def resolve_contact_ref(self, ref: str) -> ContactKey | None:
        """Resolve *ref* to a :class:`ContactKey` or ``None`` if expired."""
        entry = self._ref_to_contact.get(ref)
        if entry is None:
            return None
        self._ref_to_contact.move_to_end(ref)
        ws_id, platform, contact_id = entry
        return ContactKey(workspace_id=ws_id, platform=platform, contact_id=contact_id)

    def warm_from_overview(self, overview: AutoReplyOverview) -> None:
        """Re-hydrate platform and contact refs from *overview* after a restart."""
        for platform in overview.platform_paused:
            self.get_platform_ref(overview.workspace_id, platform)
        for contact in overview.contacts:
            self.get_platform_ref(overview.workspace_id, contact.platform)
            self.get_contact_ref(contact.key)
