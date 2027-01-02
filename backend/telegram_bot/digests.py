"""Group chat digest schemas, RAG summarizer bridge, and HTML formatters.

Supports on-demand ``/summarize`` commands and scheduled daily digests
delivered through :class:`~telegram_bot.bot.TelegramEscalationBot`.
"""

from __future__ import annotations

import html
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field

from rag_bridge import (
    DoneEvent,
    ErrorEvent,
    EscalateEvent,
    InferenceRequest,
    MessagePartEvent,
    TokenEvent,
)

from .auto_reply import format_platform_label, normalize_platform
from .exceptions import TelegramBotError

logger = logging.getLogger(__name__)

MAX_DIGEST_MESSAGE_LENGTH = 4096


class GroupDigestError(TelegramBotError):
    """Raised when generating a group chat digest fails."""


class GroupDigestRequest(BaseModel):
    """Input parameters for summarizing unread group chats."""

    workspace_id: str = Field(min_length=1)
    hours: int = Field(default=24, ge=1, le=168)
    platform: str | None = Field(default=None)
    group_id: str | None = Field(default=None)


class DigestBullet(BaseModel):
    """One concise bullet point in a group chat digest."""

    text: str = Field(min_length=1)
    source_tag: str | None = Field(default=None)
    participants: list[str] = Field(default_factory=list)


class GroupThreadSource(BaseModel):
    """Unread group chat thread passed into the RAG summarizer."""

    group_id: str = Field(min_length=1)
    group_name: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    persona_id: str = Field(min_length=1)
    turns: list[dict[str, Any]] = Field(default_factory=list)
    noise_filtered: int = Field(default=0, ge=0)


class GroupDigestSummary(BaseModel):
    """Formatted digest summary for a single group conversation."""

    digest_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    group_id: str = Field(min_length=1)
    group_name: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    window_hours: int = Field(default=24, ge=1)
    messages_scanned: int = Field(default=0, ge=0)
    noise_filtered: int = Field(default=0, ge=0)
    bullets: list[DigestBullet] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class UnreadGroupHistoryProvider(Protocol):
    """Fetches unread group turns over the requested time window."""

    async def list_unread_groups(
        self,
        workspace_id: str,
        *,
        hours: int = 24,
        platform: str | None = None,
        group_id: str | None = None,
    ) -> list[GroupThreadSource]:
        """Return unread group chat threads scoped strictly to *workspace_id*."""
        ...


class GroupDigestProvider(Protocol):
    """Injectable provider returning group chat digests for Telegram delivery."""

    async def generate_digests(
        self, req: GroupDigestRequest
    ) -> list[GroupDigestSummary]:
        """Generate structured digests matching *req*."""
        ...


class InMemoryGroupDigestProvider:
    """In-memory :class:`GroupDigestProvider` seeded for local testing."""

    def __init__(self) -> None:
        """Initialize empty workspace-scoped digest fixtures."""
        self._digests: dict[str, list[GroupDigestSummary]] = {}

    def seed_digest(self, workspace_id: str, digest: GroupDigestSummary) -> None:
        """Store a group digest under *workspace_id*."""
        self._digests.setdefault(workspace_id, []).append(digest.model_copy(deep=True))

    async def generate_digests(
        self, req: GroupDigestRequest
    ) -> list[GroupDigestSummary]:
        """Return matching digests filtered by *platform* and *group_id*."""
        items = self._digests.get(req.workspace_id, [])
        norm_plat = normalize_platform(req.platform) if req.platform else None
        results: list[GroupDigestSummary] = []
        for item in items:
            if norm_plat is not None and normalize_platform(item.platform) != norm_plat:
                continue
            if req.group_id is not None and item.group_id != req.group_id:
                continue
            copy = item.model_copy(update={"window_hours": req.hours}, deep=True)
            results.append(copy)
        return results


def build_demo_group_digest_provider(
    workspace_id: str = "ws_demo",
) -> InMemoryGroupDigestProvider:
    """Create a pre-populated demo digest provider with Algerian group chats."""
    provider = InMemoryGroupDigestProvider()
    provider.seed_digest(
        workspace_id,
        GroupDigestSummary(
            group_id="tg_grp_ensia",
            group_name="ENSIA PFE & AI Club",
            platform="telegram",
            window_hours=24,
            messages_scanned=214,
            noise_filtered=179,
            bullets=[
                DigestBullet(
                    text="Deadline: Final PFE architecture slide deck due Thursday 18:00 on Drive.",
                    source_tag="Deadline · #slides",
                    participants=["Amine", "Yasmine"],
                ),
                DigestBullet(
                    text="Action: Moncef to publish hosted Qdrant + RAG WebSocket URL before Friday.",
                    source_tag="To do · #rag",
                    participants=["Moncef", "Ayoub"],
                ),
            ],
        ),
    )
    provider.seed_digest(
        workspace_id,
        GroupDigestSummary(
            group_id="wa_grp_orders",
            group_name="Livraison Alger & Oran",
            platform="whatsapp",
            window_hours=24,
            messages_scanned=138,
            noise_filtered=104,
            bullets=[
                DigestBullet(
                    text="Yalidine courier pickup moved from 14:00 to 16:30 for Bab Ezzouar parcels.",
                    source_tag="Announcement · #logistics",
                    participants=["Karim"],
                ),
            ],
        ),
    )
    return provider


def _parse_bullets_from_stream_text(
    parts: list[str], fallback_tokens: list[str]
) -> list[DigestBullet]:
    """Parse streamed JSON or line-bullet events into :class:`DigestBullet` rows."""
    cleaned_parts = [p.strip() for p in parts if p and p.strip()]
    joined = (
        "\n".join(cleaned_parts)
        if cleaned_parts
        else "".join(fallback_tokens).strip()
    )
    if not joined:
        return []

    # Support structured JSON payloads emitted by the RAG summarizer when present.
    if joined.startswith(("{", "[")):
        try:
            parsed = json.loads(joined)
            raw_items = (
                parsed.get("bullets") if isinstance(parsed, dict) else parsed
            )
            if isinstance(raw_items, list):
                bullets: list[DigestBullet] = []
                for item in raw_items:
                    if isinstance(item, str) and item.strip():
                        bullets.append(DigestBullet(text=item.strip()))
                    elif isinstance(item, dict) and str(item.get("text") or "").strip():
                        raw_parts = item.get("participants")
                        participants = (
                            [str(p).strip() for p in raw_parts if str(p).strip()]
                            if isinstance(raw_parts, list)
                            else []
                        )
                        tag = item.get("source_tag")
                        bullets.append(
                            DigestBullet(
                                text=str(item["text"]).strip(),
                                source_tag=str(tag).strip() if tag else None,
                                participants=participants,
                            )
                        )
                if bullets:
                    return bullets
        except ValueError:
            pass

    if cleaned_parts:
        bullets = []
        for part in cleaned_parts:
            for line in part.splitlines():
                stripped = line.strip().lstrip("•-*").strip()
                if stripped:
                    bullets.append(DigestBullet(text=stripped))
        if bullets:
            return bullets

    return [
        DigestBullet(text=line.strip().lstrip("•-*").strip())
        for line in joined.splitlines()
        if line.strip()
    ]


class RagGroupDigestProvider:
    """Calls ``RAGWebSocketBridge`` with ``mode='summarize'`` for unread groups."""

    def __init__(
        self,
        *,
        history_provider: UnreadGroupHistoryProvider,
        rag_bridge: Any,
        inference_timeout: float = 45.0,
    ) -> None:
        """Initialize the group digest provider with history source and RAG bridge."""
        self._history_provider = history_provider
        self._rag_bridge = rag_bridge
        self._inference_timeout = inference_timeout

    async def generate_digests(
        self, req: GroupDigestRequest
    ) -> list[GroupDigestSummary]:
        """Summarize each unread group thread over *req.hours* via ``mode='summarize'``."""
        threads = await self._history_provider.list_unread_groups(
            req.workspace_id,
            hours=req.hours,
            platform=req.platform,
            group_id=req.group_id,
        )
        summaries: list[GroupDigestSummary] = []
        for thread in threads:
            if not thread.turns:
                continue

            inference_req = InferenceRequest(
                user_id=req.workspace_id,
                persona_id=thread.persona_id,
                contact_id=thread.group_id,
                mode="summarize",
                conversation_history=thread.turns,
                metadata={
                    "platform": thread.platform,
                    "group_id": thread.group_id,
                    "group_name": thread.group_name,
                    "window_hours": req.hours,
                },
            )
            parts: list[MessagePartEvent] = []
            tokens: list[str] = []

            async for ev in self._rag_bridge.stream_inference(
                inference_req, timeout=self._inference_timeout
            ):
                if isinstance(ev, TokenEvent):
                    tokens.append(ev.chunk)
                elif isinstance(ev, MessagePartEvent):
                    parts.append(ev)
                elif isinstance(ev, ErrorEvent):
                    raise GroupDigestError(
                        f"RAG summarizer error ({ev.code}): {ev.message}"
                    )
                elif isinstance(ev, EscalateEvent):
                    logger.warning(
                        "Group digest emitted escalate for group=%s (%s)",
                        thread.group_id,
                        ev.reason,
                    )
                    break
                elif isinstance(ev, DoneEvent):
                    break

            parts.sort(key=lambda p: p.part_index)
            bullets = _parse_bullets_from_stream_text(
                [p.text for p in parts], tokens
            )
            if bullets:
                summaries.append(
                    GroupDigestSummary(
                        group_id=thread.group_id,
                        group_name=thread.group_name,
                        platform=thread.platform,
                        window_hours=req.hours,
                        messages_scanned=len(thread.turns) + thread.noise_filtered,
                        noise_filtered=thread.noise_filtered,
                        bullets=bullets,
                    )
                )
        return summaries


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _truncate_plain(text: str, max_units: int, suffix: str = "…") -> str:
    if _utf16_len(text) <= max_units:
        return text
    budget = max(0, max_units - _utf16_len(suffix))
    used = 0
    out: list[str] = []
    for ch in text:
        ch_len = _utf16_len(ch)
        if used + ch_len > budget:
            break
        out.append(ch)
        used += ch_len
    return f"{''.join(out)}{suffix}"


def format_digest_message(summary: GroupDigestSummary) -> str:
    """Format one :class:`GroupDigestSummary` as safe Telegram HTML <= 4096 UTF-16 units."""
    name_safe = html.escape(_truncate_plain(summary.group_name, 100))
    plat_safe = html.escape(format_platform_label(summary.platform))
    header = (
        f"<b>📌 Group Digest — {name_safe}</b>\n"
        f"<i>{plat_safe} · Last {summary.window_hours}h · "
        f"{summary.messages_scanned} msgs ({summary.noise_filtered} noise filtered)</i>\n\n"
    )
    bullet_lines: list[str] = []
    for idx, bullet in enumerate(summary.bullets, start=1):
        line = f"<b>{idx:02d}.</b> {html.escape(_truncate_plain(bullet.text, 600))}"
        meta_bits: list[str] = []
        if bullet.source_tag:
            meta_bits.append(html.escape(_truncate_plain(bullet.source_tag, 60)))
        if bullet.participants:
            who = ", ".join(_truncate_plain(p, 32) for p in bullet.participants[:4])
            meta_bits.append(html.escape(who))
        if meta_bits:
            line += f"\n    <i>{' · '.join(meta_bits)}</i>"
        bullet_lines.append(line)

    if not bullet_lines:
        return f"{header}<i>No key topics or action items detected.</i>"

    kept: list[str] = []
    used = _utf16_len(header)
    for idx, line in enumerate(bullet_lines):
        sep = 2 if kept else 0
        if used + sep + _utf16_len(line) > MAX_DIGEST_MESSAGE_LENGTH - 64:
            remaining = len(bullet_lines) - idx
            kept.append(f"<i>… (+{remaining} more item(s))</i>")
            break
        kept.append(line)
        used += sep + _utf16_len(line)
    return f"{header}" + "\n\n".join(kept)


def format_daily_digest_bundle(summaries: list[GroupDigestSummary]) -> list[str]:
    """Pack multiple group digests into one or more Telegram messages <= 4096 units."""
    if not summaries:
        return []
    messages: list[str] = []
    current = ""
    for summary in summaries:
        block = format_digest_message(summary)
        if not current:
            current = block
            continue
        candidate = f"{current}\n\n{'─' * 16}\n\n{block}"
        if _utf16_len(candidate) <= MAX_DIGEST_MESSAGE_LENGTH:
            current = candidate
        else:
            messages.append(current)
            current = block
    if current:
        messages.append(current)
    return messages
