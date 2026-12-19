"""Raw message extraction helpers for ZIP archives feeding ``clean_messages``."""

import io
import json
import zipfile
from dataclasses import dataclass
from datetime import UTC
from pathlib import PurePosixPath
from typing import Any, BinaryIO

from ._detect import detect_platform
from ._facebook import _fix_mojibake
from ._security import guard_archive
from ._telegram import _parse_date as _parse_telegram_date
from ._whatsapp import (
    _ANDROID_MSG_RE,
    _ANDROID_SYS_RE,
    _IOS_MSG_RE,
    _IOS_SYS_RE,
    _thread_title_from_filename,
)
from ._whatsapp import (
    _parse_datetime as _parse_wa_datetime,
)
from .exceptions import InvalidArchiveError


@dataclass
class ExtractedZipConversation:
    """Raw extracted messages for a single conversation inside a ZIP archive."""

    conversation_id: str
    title: str
    platform: str
    participants: list[str]
    messages: list[dict[str, Any]]


def _extract_meta_json_messages(
    zf: zipfile.ZipFile,
    platform: str,
    warnings: list[str],
) -> list[ExtractedZipConversation]:
    """Extract raw text messages from Instagram or Facebook ``message_N.json`` files."""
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

    conversations: list[ExtractedZipConversation] = []
    for thread_name, part_map in sorted(threads.items()):
        title = thread_name
        participants: set[str] = set()
        messages: list[dict[str, Any]] = []

        for part_num in sorted(part_map):
            try:
                data = json.loads(part_map[part_num].decode("utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                warnings.append(f"Thread {thread_name!r}: JSON decode error - {exc}")
                continue

            raw_title = data.get("title", thread_name)
            if isinstance(raw_title, str):
                title = _fix_mojibake(raw_title)

            for participant in data.get("participants", []):
                name = participant.get("name", "")
                if name:
                    participants.add(_fix_mojibake(name))

            for msg in data.get("messages", []):
                content = msg.get("content")
                ts_ms = msg.get("timestamp_ms")
                sender = msg.get("sender_name")
                if not isinstance(content, str) or not content or ts_ms is None:
                    continue
                sender_name = _fix_mojibake(str(sender)) if sender else "unknown"
                messages.append(
                    {
                        "sender_name": sender_name,
                        "timestamp_ms": int(ts_ms),
                        "content": _fix_mojibake(content),
                    }
                )

        if messages:
            conversations.append(
                ExtractedZipConversation(
                    conversation_id=thread_name,
                    title=title,
                    platform=platform,
                    participants=sorted(participants),
                    messages=messages,
                )
            )
    return conversations


def _extract_whatsapp_messages(
    zf: zipfile.ZipFile,
    warnings: list[str],
) -> list[ExtractedZipConversation]:
    """Extract raw text messages (including multi-line turns) from WhatsApp exports."""
    conversations: list[ExtractedZipConversation] = []

    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if not name.lower().endswith(".txt"):
            continue
        try:
            text = zf.read(info.filename).decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Could not read {info.filename!r}: {exc}")
            continue

        participants: set[str] = set()
        messages: list[dict[str, Any]] = []

        for line in text.splitlines():
            matched = _IOS_MSG_RE.match(line) or _ANDROID_MSG_RE.match(line)
            if matched:
                date_str, time_str, author, body = matched.groups()
                dt = _parse_wa_datetime(date_str, time_str)
                if dt is None:
                    continue
                sender = author.strip()
                participants.add(sender)
                if body:
                    messages.append(
                        {
                            "sender_name": sender,
                            "timestamp_ms": int(
                                dt.replace(tzinfo=UTC).timestamp() * 1000
                            ),
                            "content": body,
                        }
                    )
                continue

            if _IOS_SYS_RE.match(line) or _ANDROID_SYS_RE.match(line):
                continue

            if messages and line.strip():
                messages[-1]["content"] = f"{messages[-1]['content']}\n{line}"

        if messages:
            filename_stem = PurePosixPath(name).name
            conversations.append(
                ExtractedZipConversation(
                    conversation_id=PurePosixPath(name).stem,
                    title=_thread_title_from_filename(filename_stem),
                    platform="whatsapp",
                    participants=sorted(participants),
                    messages=messages,
                )
            )
    return conversations


def _flatten_telegram_text(raw_text: Any) -> str:
    """Normalize Telegram ``result.json`` message text (str or entity list)."""
    if isinstance(raw_text, str):
        return raw_text
    if isinstance(raw_text, list):
        parts: list[str] = []
        for item in raw_text:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def _extract_telegram_json_messages(
    zf: zipfile.ZipFile,
    warnings: list[str],
) -> list[ExtractedZipConversation]:
    """Extract raw text messages from a Telegram ``result.json`` ZIP export."""
    try:
        data = json.loads(zf.read("result.json").decode("utf-8", errors="replace"))
    except (KeyError, json.JSONDecodeError) as exc:
        warnings.append(f"Could not extract result.json: {exc}")
        return []

    name = str(data.get("name", "Unknown"))
    chat_id = str(data.get("id", name))
    participants: set[str] = set()
    messages: list[dict[str, Any]] = []

    for msg in data.get("messages", []):
        if msg.get("type") != "message":
            continue
        content = _flatten_telegram_text(msg.get("text"))
        if not content:
            continue
        sender = str(msg.get("from") or msg.get("actor") or "unknown")
        participants.add(sender)

        ts_ms: int | None = None
        if msg.get("date_unixtime") is not None:
            try:
                ts_ms = int(msg["date_unixtime"]) * 1000
            except (TypeError, ValueError):
                ts_ms = None
        if ts_ms is None:
            dt = _parse_telegram_date(str(msg.get("date", "")))
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                ts_ms = int(dt.timestamp() * 1000)
        if ts_ms is None:
            continue

        messages.append(
            {
                "sender_name": sender,
                "timestamp_ms": ts_ms,
                "content": content,
            }
        )

    if not messages:
        return []

    return [
        ExtractedZipConversation(
            conversation_id=chat_id,
            title=name,
            platform="telegram",
            participants=sorted(participants),
            messages=messages,
        )
    ]


def extract_zip_messages(
    source: bytes | BinaryIO,
) -> tuple[str, list[ExtractedZipConversation], list[str]]:
    """Validate an uploaded ZIP archive and extract raw message conversations.

    Args:
        source: Raw ZIP bytes or binary file-like object.

    Returns:
        Tuple of ``(platform, conversations, warnings)``.
    """
    stream: BinaryIO = (
        io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    )
    try:
        zf = zipfile.ZipFile(stream, "r")
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise InvalidArchiveError(f"Not a valid ZIP archive: {exc}") from exc

    warnings: list[str] = []
    with zf:
        guard_archive(zf)
        platform = detect_platform(zf)
        if platform in {"instagram", "facebook"}:
            convs = _extract_meta_json_messages(zf, platform, warnings)
        elif platform == "whatsapp":
            convs = _extract_whatsapp_messages(zf, warnings)
        else:
            convs = _extract_telegram_json_messages(zf, warnings)
    return platform, convs, warnings
