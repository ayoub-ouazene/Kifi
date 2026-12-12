"""Telegram ``result.json`` export parser.

Telegram exports a single chat as a ``result.json`` file at the archive root.
The JSON structure contains a top-level ``"messages"`` array; each element is
a message object with ``"date"``, ``"from"``, and ``"text"`` fields.

Only objects with ``"type": "message"`` are counted; service messages
(``"type": "service"``) are excluded from the message count and participant
list.
"""

import json
import zipfile
from datetime import datetime

from .models import ConversationSummary, ParseResult


def _parse_date(date_str: str) -> datetime | None:
    """Parse a Telegram ISO 8601 date string to a naive datetime.

    Args:
        date_str: Date string in ``YYYY-MM-DDTHH:MM:SS`` format.

    Returns:
        A :class:`~datetime.datetime`, or ``None`` if parsing fails.
    """
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(date_str, fmt)
        except (ValueError, TypeError):
            continue
    return None


def parse_telegram(zf: zipfile.ZipFile) -> ParseResult:
    """Parse a Telegram ZIP export (``result.json``).

    Args:
        zf: An open, pre-validated :class:`~zipfile.ZipFile` that contains a
            ``result.json`` member.

    Returns:
        A :class:`~zip_parser.models.ParseResult` with platform ``"telegram"``
        and a single :class:`~zip_parser.models.ConversationSummary`.
    """
    warnings: list[str] = []

    try:
        raw = zf.read("result.json")
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except KeyError:
        warnings.append("result.json not found in archive.")
        return ParseResult(platform="telegram", conversations=[], warnings=warnings)
    except json.JSONDecodeError as exc:
        warnings.append(f"result.json is not valid JSON: {exc}")
        return ParseResult(platform="telegram", conversations=[], warnings=warnings)

    name = data.get("name", "Unknown")
    chat_id = str(data.get("id", name))
    messages = data.get("messages", [])

    participants: set[str] = set()
    timestamps: list[datetime] = []
    message_count = 0

    for msg in messages:
        if msg.get("type") != "message":
            continue
        sender = msg.get("from") or msg.get("actor")
        if sender:
            participants.add(str(sender))
        date_str = msg.get("date", "")
        dt = _parse_date(date_str)
        if dt:
            timestamps.append(dt)
        message_count += 1

    summary = ConversationSummary(
        conversation_id=chat_id,
        title=name,
        platform="telegram",
        participants=sorted(participants),
        message_count=message_count,
        first_message_at=min(timestamps) if timestamps else None,
        last_message_at=max(timestamps) if timestamps else None,
    )

    return ParseResult(platform="telegram", conversations=[summary], warnings=warnings)
