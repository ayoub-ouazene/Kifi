"""Instagram direct-message JSON export parser.

Instagram exports store each conversation thread as a directory under
``messages/inbox/<thread_slug>/`` containing one or more ``message_N.json``
files.  All files for the same thread are merged before counting.

JSON strings in Instagram exports are properly UTF-8 encoded (no mojibake
fixup required; see :mod:`_facebook` for the Facebook variant).
"""

import json
import zipfile
from datetime import UTC, datetime

from .models import ConversationSummary, ParseResult


def _fix_instagram_mojibake(text: str) -> str:
    """Attempt to repair latin-1-over-UTF-8 mojibake in Instagram exports.

    Older Instagram exports share Facebook's encoding bug. We attempt the
    fix and silently fall back to the original string if it fails.

    Args:
        text: Possibly mojibake-encoded string from an Instagram JSON file.

    Returns:
        Correctly decoded UTF-8 string, or the original *text* on failure.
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
    thread_name: str, parts: list[bytes], warnings: list[str]
) -> ConversationSummary | None:
    """Merge all JSON parts of a thread and return a ConversationSummary.

    Args:
        thread_name: The slug directory name used as ``conversation_id``.
        parts: Raw bytes of each ``message_N.json`` file for this thread.
        warnings: Mutable list to append non-fatal warning strings to.

    Returns:
        A :class:`~zip_parser.models.ConversationSummary`, or ``None`` if no
        valid JSON could be parsed from any part.
    """
    participants: set[str] = set()
    timestamps: list[int] = []
    message_count = 0
    title = thread_name

    for raw in parts:
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            warnings.append(f"Thread {thread_name!r}: JSON decode error – {exc}")
            continue

        # Attempt mojibake repair on the title.
        raw_title = data.get("title", thread_name)
        title = (
            _fix_instagram_mojibake(raw_title)
            if isinstance(raw_title, str)
            else thread_name
        )

        for p in data.get("participants", []):
            name = p.get("name", "")
            if name:
                participants.add(_fix_instagram_mojibake(name))

        for msg in data.get("messages", []):
            ts = msg.get("timestamp_ms")
            if ts is not None:
                timestamps.append(ts)
            message_count += 1

    if message_count == 0 and not participants:
        warnings.append(f"Thread {thread_name!r}: no messages found, skipping.")
        return None

    return ConversationSummary(
        conversation_id=thread_name,
        title=title,
        platform="instagram",
        participants=sorted(participants),
        message_count=message_count,
        first_message_at=_ts_to_dt(min(timestamps)) if timestamps else None,
        last_message_at=_ts_to_dt(max(timestamps)) if timestamps else None,
    )


def parse_instagram(zf: zipfile.ZipFile) -> ParseResult:
    """Parse an Instagram direct-message ZIP export.

    Discovers all threads under ``messages/inbox/``, merges multi-part JSON
    files for each thread, and returns a :class:`~zip_parser.models.ParseResult`.

    Args:
        zf: An open, pre-validated :class:`~zipfile.ZipFile`.

    Returns:
        A :class:`~zip_parser.models.ParseResult` with one
        :class:`~zip_parser.models.ConversationSummary` per thread.
    """
    warnings: list[str] = []
    # Collect message_N.json files grouped by thread slug.
    threads: dict[str, dict[int, bytes]] = {}

    for info in zf.infolist():
        path = info.filename.replace("\\", "/")
        if not path.startswith("messages/inbox/"):
            continue
        parts = path.split("/")
        # Expected: messages/inbox/<thread>/<file>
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
        platform="instagram", conversations=conversations, warnings=warnings
    )
