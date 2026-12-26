"""WhatsApp ``.txt`` chat export parser.

WhatsApp exports each conversation as a single UTF-8 text file inside a ZIP.
Two timestamp formats are in common use:

* **iOS** – ``[DD/MM/YYYY, HH:MM:SS] Author: message``
* **Android** – ``DD/MM/YYYY, HH:MM - Author: message``

Both are handled.  Lines that do not start with a recognised timestamp are
treated as continuations of the preceding message (multi-line support).
System messages (no author colon) are detected and excluded from the
message count.
"""

import re
import zipfile
from datetime import datetime
from pathlib import PurePosixPath

from .models import ConversationSummary, ParseResult

# ---------------------------------------------------------------------------
# Timestamp regular expressions
# ---------------------------------------------------------------------------

# iOS:     [29/11/2026, 18:30:00] Author: text
_IOS_MSG_RE = re.compile(
    r"^\[(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\]\s+([^:]+):\s*(.*)"
)
# iOS system (no author):  [29/11/2026, 18:30:00] You were added
_IOS_SYS_RE = re.compile(
    r"^\[(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\]\s+(.*)"
)
# Android: 29/11/2026, 18:30 - Author: text
_ANDROID_MSG_RE = re.compile(
    r"^(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*-\s*([^:]+):\s*(.*)"
)
# Android system (no author):  29/11/2026, 18:30 - Messages and calls are end-to-end encrypted
_ANDROID_SYS_RE = re.compile(
    r"^(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*-\s*(.*)"
)


def _parse_datetime(date: str, time: str) -> datetime | None:
    """Parse a WhatsApp date + time string pair into a naive datetime.

    Args:
        date: Date string in ``DD/MM/YYYY`` or ``DD/MM/YY`` format.
        time: Time string in ``HH:MM`` or ``HH:MM:SS`` format.

    Returns:
        A :class:`~datetime.datetime` instance, or ``None`` if parsing fails.
    """
    combined = f"{date.strip()} {time.strip()}"
    for fmt in (
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%y %H:%M:%S",
        "%d/%m/%y %H:%M",
    ):
        try:
            return datetime.strptime(combined, fmt)
        except ValueError:
            continue
    return None


def _thread_title_from_filename(filename: str) -> str:
    """Derive a human-readable title from a WhatsApp export filename.

    Args:
        filename: The archive member filename (e.g.
            ``WhatsApp Chat with Alice.txt`` or ``_chat.txt``).

    Returns:
        A cleaned title string.
    """
    stem = PurePosixPath(filename).stem
    for prefix in ("WhatsApp Chat with ", "WhatsApp Chat - ", "_chat"):
        if stem.startswith(prefix):
            return stem[len(prefix) :].strip() or stem
    return stem


def _parse_chat_text(text: str) -> tuple[list[str], list[datetime], int]:
    """Parse the full text of a WhatsApp chat export.

    Args:
        text: UTF-8 decoded content of the ``.txt`` file.

    Returns:
        A 3-tuple of (participants, timestamps, message_count) where
        *participants* is a de-duplicated sorted list of sender names,
        *timestamps* is a list of parsed datetimes, and *message_count*
        is the number of user (non-system) messages.
    """
    participants: set[str] = set()
    timestamps: list[datetime] = []
    message_count = 0

    for line in text.splitlines():
        # Try iOS user message first.
        m = _IOS_MSG_RE.match(line)
        if m:
            date, time, author, _ = m.groups()
            dt = _parse_datetime(date, time)
            if dt:
                timestamps.append(dt)
            participants.add(author.strip())
            message_count += 1
            continue

        # Try Android user message.
        m = _ANDROID_MSG_RE.match(line)
        if m:
            date, time, author, _ = m.groups()
            dt = _parse_datetime(date, time)
            if dt:
                timestamps.append(dt)
            participants.add(author.strip())
            message_count += 1
            continue

        # System messages are detected but not counted.
        # (Lines that match IOS_SYS_RE / ANDROID_SYS_RE without an author colon.)

    return sorted(participants), timestamps, message_count


def parse_whatsapp(zf: zipfile.ZipFile) -> ParseResult:
    """Parse a WhatsApp ZIP export and return one conversation summary.

    WhatsApp always exports a single conversation per ZIP, so the result
    contains exactly one :class:`~zip_parser.models.ConversationSummary`
    (or none with a warning if no parseable ``.txt`` file is found).

    Args:
        zf: An open, pre-validated :class:`~zipfile.ZipFile`.

    Returns:
        A :class:`~zip_parser.models.ParseResult` with platform ``"whatsapp"``.
    """
    warnings: list[str] = []
    conversations: list[ConversationSummary] = []

    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if not name.lower().endswith(".txt"):
            continue

        try:
            raw = zf.read(info.filename)
            text = raw.decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Could not read {info.filename!r}: {exc}")
            continue

        participants, timestamps, message_count = _parse_chat_text(text)

        # Skip files that contain no recognisable WhatsApp messages.
        if message_count == 0:
            continue

        filename_stem = PurePosixPath(name).name
        title = _thread_title_from_filename(filename_stem)
        conversation_id = PurePosixPath(name).stem

        conversations.append(
            ConversationSummary(
                conversation_id=conversation_id,
                title=title,
                platform="whatsapp",
                participants=participants,
                message_count=message_count,
                first_message_at=min(timestamps) if timestamps else None,
                last_message_at=max(timestamps) if timestamps else None,
            )
        )

    if not conversations:
        warnings.append("No WhatsApp chat .txt file found in archive.")

    return ParseResult(
        platform="whatsapp", conversations=conversations, warnings=warnings
    )
