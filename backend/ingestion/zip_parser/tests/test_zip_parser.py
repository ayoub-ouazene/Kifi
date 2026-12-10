"""Tests for the in-memory ZIP archive parser.

Covers:
- Instagram (multi-file thread merging, Arabic/Darija text)
- Facebook Messenger (latin-1-over-UTF-8 mojibake repair for Arabic/Darija)
- WhatsApp (iOS + Android formats, multi-line messages, system lines)
- Telegram (result.json, service messages excluded)
- Security guards (zip-slip, nested ZIP, file count bomb, size bomb)
- Corrupt / non-ZIP / unsupported archive error handling
"""

import io
import json
import zipfile

import pytest

from ingestion.zip_parser import (
    ArchiveTooLargeError,
    InvalidArchiveError,
    UnsupportedExportError,
    _security,
    parse_zip,
)

# ---------------------------------------------------------------------------
# Helpers for building synthetic in-memory ZIP fixtures
# ---------------------------------------------------------------------------


def _build_zip(files: dict[str, bytes | str]) -> bytes:
    """Create an in-memory ZIP archive from a mapping of path -> content.

    Args:
        files: Mapping of archive member path to raw bytes or UTF-8 string.

    Returns:
        Raw bytes of the ZIP archive.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(path, data)
    return buf.getvalue()


def _to_fb_mojibake(text: str) -> str:
    """Encode a UTF-8 string the way Facebook Messenger exports corrupt it."""
    return text.encode("utf-8").decode("latin-1")


# ---------------------------------------------------------------------------
# Instagram
# ---------------------------------------------------------------------------


def test_instagram_single_and_multi_file_merge():
    """Multi-part message_1.json + message_2.json for one thread are merged."""
    part1 = json.dumps(
        {
            "title": "Aymen",
            "participants": [{"name": "Aymen"}, {"name": "Mouatez"}],
            "messages": [
                {
                    "sender_name": "Aymen",
                    "timestamp_ms": 1700000100000,
                    "content": "Salam!",
                },
                {
                    "sender_name": "Mouatez",
                    "timestamp_ms": 1700000200000,
                    "content": "Labas",
                },
            ],
        }
    )
    part2 = json.dumps(
        {
            "title": "Aymen",
            "participants": [{"name": "Aymen"}, {"name": "Mouatez"}],
            "messages": [
                {
                    "sender_name": "Aymen",
                    "timestamp_ms": 1700000050000,
                    "content": "Marhba",
                },
            ],
        }
    )
    raw = _build_zip(
        {
            "messages/inbox/aymen_123/message_1.json": part1,
            "messages/inbox/aymen_123/message_2.json": part2,
        }
    )
    result = parse_zip(raw)

    assert result.platform == "instagram"
    assert len(result.conversations) == 1
    conv = result.conversations[0]
    assert conv.conversation_id == "aymen_123"
    assert conv.title == "Aymen"
    assert conv.participants == ["Aymen", "Mouatez"]
    assert conv.message_count == 3
    assert conv.first_message_at < conv.last_message_at


def test_instagram_accepts_file_like_object():
    """parse_zip accepts a BytesIO stream in addition to raw bytes."""
    payload = json.dumps(
        {
            "title": "Test",
            "participants": [{"name": "Test"}],
            "messages": [{"sender_name": "Test", "timestamp_ms": 1700000000000}],
        }
    )
    raw = _build_zip({"messages/inbox/test_1/message_1.json": payload})
    result = parse_zip(io.BytesIO(raw))

    assert result.platform == "instagram"
    assert len(result.conversations) == 1


# ---------------------------------------------------------------------------
# Facebook Messenger (mojibake repair)
# ---------------------------------------------------------------------------


def test_facebook_mojibake_arabic_and_darija():
    """Facebook's latin-1-over-UTF-8 mojibake is repaired for Arabic/Darija."""
    arabic_name = "محمد أمين"
    darija_title = "كيفي — مجموعة الدارجة"

    payload = json.dumps(
        {
            "title": _to_fb_mojibake(darija_title),
            "participants": [
                {"name": _to_fb_mojibake(arabic_name)},
                {"name": "Mouatez"},
            ],
            "messages": [
                {
                    "sender_name": _to_fb_mojibake(arabic_name),
                    "timestamp_ms": 1700000000000,
                    "content": _to_fb_mojibake("واش راك خويا؟"),
                }
            ],
        },
        ensure_ascii=False,
    )
    raw = _build_zip(
        {
            "profile_information/profile_information.json": "{}",
            "messages/inbox/mohammed_99/message_1.json": payload,
        }
    )
    result = parse_zip(raw)

    assert result.platform == "facebook"
    assert len(result.conversations) == 1
    conv = result.conversations[0]
    assert conv.title == darija_title
    assert arabic_name in conv.participants
    assert conv.message_count == 1


# ---------------------------------------------------------------------------
# WhatsApp
# ---------------------------------------------------------------------------


def test_whatsapp_ios_format_with_multiline_and_system():
    """iOS [DD/MM/YYYY, HH:MM:SS] style, multi-line messages, and system lines."""
    chat = (
        "[29/11/2026, 10:00:00] Messages and calls are end-to-end encrypted.\n"
        "[29/11/2026, 10:01:00] Karim: Salam khoya, wach rak?\n"
        "Rani f dar daba.\n"
        "[29/11/2026, 10:02:30] Mouatez: Hamdoullah w nta?"
    )
    raw = _build_zip({"WhatsApp Chat with Karim.txt": chat})
    result = parse_zip(raw)

    assert result.platform == "whatsapp"
    assert len(result.conversations) == 1
    conv = result.conversations[0]
    assert conv.title == "Karim"
    assert conv.participants == ["Karim", "Mouatez"]
    assert conv.message_count == 2  # system line excluded, multiline not double-counted
    assert conv.first_message_at < conv.last_message_at


def test_whatsapp_android_format_with_arabic():
    """Android DD/MM/YYYY, HH:MM - style with Arabic & Arabizi text."""
    chat = (
        "29/11/2026, 14:00 - ياسين: واش كاين شي جديد؟\n"
        "29/11/2026, 14:05 - Mouatez: Walou sahbi, koulchi mzyan 3la Allah"
    )
    raw = _build_zip({"_chat.txt": chat})
    result = parse_zip(raw)

    assert result.platform == "whatsapp"
    conv = result.conversations[0]
    assert conv.participants == ["Mouatez", "ياسين"]
    assert conv.message_count == 2


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------


def test_telegram_result_json():
    """Telegram result.json is parsed and service messages are excluded."""
    data = {
        "name": "Kifi Dev Group",
        "id": 987654,
        "messages": [
            {
                "id": 1,
                "type": "service",
                "date": "2026-11-29T09:00:00",
                "actor": "Admin",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-11-29T09:05:00",
                "from": "Chouaib",
                "text": "PR ready",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-11-29T09:10:00",
                "from": "Mouatez",
                "text": "Merging",
            },
        ],
    }
    raw = _build_zip({"result.json": json.dumps(data)})
    result = parse_zip(raw)

    assert result.platform == "telegram"
    assert len(result.conversations) == 1
    conv = result.conversations[0]
    assert conv.conversation_id == "987654"
    assert conv.title == "Kifi Dev Group"
    assert conv.participants == ["Chouaib", "Mouatez"]
    assert conv.message_count == 2


# ---------------------------------------------------------------------------
# Error handling & Security guards
# ---------------------------------------------------------------------------


def test_invalid_non_zip_bytes():
    """Non-ZIP bytes raise InvalidArchiveError."""
    with pytest.raises(InvalidArchiveError):
        parse_zip(b"this is definitely not a zip file")


def test_unsupported_export_structure():
    """A valid ZIP with unrecognised structure raises UnsupportedExportError."""
    raw = _build_zip({"random/notes.txt": "just some plain text without timestamps"})
    with pytest.raises(UnsupportedExportError):
        parse_zip(raw)


def test_zip_slip_path_traversal_rejected():
    """Archive members with ../ path traversal raise InvalidArchiveError."""
    raw = _build_zip({"../../etc/passwd": "root:x:0:0:"})
    with pytest.raises(InvalidArchiveError, match="Path traversal"):
        parse_zip(raw)


def test_zip_slip_absolute_path_rejected():
    """Archive members with absolute paths raise InvalidArchiveError."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("/etc/shadow"), "secret")
    with pytest.raises(InvalidArchiveError, match="Unsafe absolute path"):
        parse_zip(buf.getvalue())


def test_nested_zip_rejected():
    """Archives containing another .zip file raise InvalidArchiveError."""
    inner = _build_zip({"a.txt": "hello"})
    outer = _build_zip({"nested.zip": inner})
    with pytest.raises(InvalidArchiveError, match="Nested ZIP"):
        parse_zip(outer)


def test_zip_bomb_file_count_limit(monkeypatch):
    """Archives exceeding MAX_FILE_COUNT raise ArchiveTooLargeError."""
    monkeypatch.setattr(_security, "MAX_FILE_COUNT", 2)
    raw = _build_zip({"a.txt": "1", "b.txt": "2", "c.txt": "3"})
    with pytest.raises(ArchiveTooLargeError, match="members"):
        parse_zip(raw)


def test_zip_bomb_per_file_size_limit(monkeypatch):
    """A single member exceeding MAX_FILE_BYTES raises ArchiveTooLargeError."""
    monkeypatch.setattr(_security, "MAX_FILE_BYTES", 10)
    raw = _build_zip({"big.txt": "A" * 50})
    with pytest.raises(ArchiveTooLargeError, match="uncompressed"):
        parse_zip(raw)


def test_zip_bomb_total_size_limit(monkeypatch):
    """Combined uncompressed size exceeding MAX_TOTAL_BYTES raises ArchiveTooLargeError."""
    monkeypatch.setattr(_security, "MAX_TOTAL_BYTES", 20)
    raw = _build_zip({"a.txt": "A" * 15, "b.txt": "B" * 15})
    with pytest.raises(ArchiveTooLargeError, match="total uncompressed"):
        parse_zip(raw)
