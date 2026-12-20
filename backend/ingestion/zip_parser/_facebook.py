"""Facebook Messenger JSON export parser.

Facebook exports use the same directory structure as Instagram
(``messages/inbox/<thread>/message_N.json``) but have a known encoding bug:
UTF-8 strings are stored in JSON as if each UTF-8 byte were a separate
latin-1 character (*mojibake*).  This module applies the standard
encode-as-latin-1 → decode-as-utf-8 fix to every string field so that
Arabic, Darija, and French-accented text round-trip correctly.
"""

import json
import zipfile
from datetime import UTC, datetime

from .models import ConversationSummary, ParseResult


def _fix_mojibake(text: str) -> str:
    """Repair Facebook's latin-1-over-UTF-8 mojibake encoding.

    Facebook encodes UTF-8 text by treating each UTF-8 byte as a latin-1
    code point.  To reverse this, re-encode the string as latin-1 (which
    recovers the original UTF-8 bytes) and then decode as UTF-8.

    Args:
        text: Possibly mojibake-encoded string from a Facebook JSON file.

    Returns:
        Correctly decoded UTF-8 string, or the original *text* if the round-
        trip fails (e.g. for already-correct ASCII text).
    """
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _ts_to_dt(timestamp_ms: int) -> datetime:
    """Convert a millisecond epoch timestamp to a UTC-aware datetime.

    Args:
        timestamp_ms: Unix timestamp in milliseconds.

    Returns:
        Timezone-aware UTC :class:`~datetime.datetime`.
    """
    return datetime.fromtimestamp(timestamp_ms / 1000.0, tz=UTC)


def _parse_thread(
    thread_name: str,
    parts: list[bytes],
    warnings: list[str],
) -> ConversationSummary | None:
    """Merge all JSON parts of a Facebook thread and return a summary.

    Args:
        thread_name: Thread slug used as ``conversation_id``.
        parts: Raw bytes of each ``message_N.json`` file for the thread.
        warnings: Mutable list to append non-fatal warning strings to.

    Returns:
        A :class:`~zip_parser.models.ConversationSummary`, or ``None`` if the
        thread contains no parseable messages.
    """
    participants: set[str] = set()
    timestamps: list[int] = []
    message_count = 0
    title = thread_name

    for raw in parts:
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            warnings.append(f"Facebook thread {thread_name!r}: JSON error – {exc}")
            continue

        raw_title = data.get("title", thread_name)
        if isinstance(raw_title, str):
            title = _fix_mojibake(raw_title)

        for p in data.get("participants", []):
            name = p.get("name", "")
            if name:
                participants.add(_fix_mojibake(name))

        for msg in data.get("messages", []):
            ts = msg.get("timestamp_ms")
            if ts is not None:
                timestamps.append(ts)
            message_count += 1

    if message_count == 0 and not participants:
        warnings.append(f"Facebook thread {thread_name!r}: no messages, skipping.")
        return None

    return ConversationSummary(
        conversation_id=thread_name,
        title=title,
        platform="facebook",
        participants=sorted(participants),
        message_count=message_count,
        first_message_at=_ts_to_dt(min(timestamps)) if timestamps else None,
        last_message_at=_ts_to_dt(max(timestamps)) if timestamps else None,
    )


def parse_facebook(zf: zipfile.ZipFile) -> ParseResult:
    """Parse a Facebook Messenger ZIP export.

    Args:
        zf: An open, pre-validated :class:`~zipfile.ZipFile`.

    Returns:
        A :class:`~zip_parser.models.ParseResult` with one entry per thread
        found under ``messages/inbox/``.
    """
    warnings: list[str] = []
    threads: dict[str, dict[int, bytes]] = {}

    for info in zf.infolist():
        path = info.filename.replace("\\", "/")
        if not path.startswith("messages/inbox/"):
            continue
        parts = path.split("/")
        if len(parts) < 4:
            continue
        thread_name = parts[2]
        filename = parts[-1]
        if not filename.startswith("message_") or not filename.endswith(".json"):
            continue
        try:
            part_num = int(filename[len("message_") : -len(".json")])
        except ValueError:
            continue

        threads.setdefault(thread_name, {})[part_num] = zf.read(info.filename)

    conversations: list[ConversationSummary] = []
    for thread_name, part_map in sorted(threads.items()):
        ordered_parts = [part_map[k] for k in sorted(part_map)]
        summary = _parse_thread(thread_name, ordered_parts, warnings)
        if summary is not None:
            conversations.append(summary)

    if not conversations and not warnings:
        warnings.append("No conversation threads found under messages/inbox/.")

    return ParseResult(
        platform="facebook", conversations=conversations, warnings=warnings
    )
