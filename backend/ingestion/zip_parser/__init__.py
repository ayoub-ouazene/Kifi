"""In-memory ZIP archive parser for social-media conversation exports.

Supports Instagram, Facebook Messenger (including latin-1-over-UTF-8 mojibake
repair for Arabic/Darija), WhatsApp (iOS and Android text exports), and
Telegram (``result.json``).

Example::

    from ingestion.zip_parser import parse_zip

    result = parse_zip(uploaded_bytes)
    for conv in result.conversations:
        print(conv.title, conv.message_count)
"""

from .exceptions import (
    ArchiveTooLargeError,
    InvalidArchiveError,
    UnsupportedExportError,
    ZipParserError,
)
from .extract import ExtractedZipConversation, extract_zip_messages
from .models import ConversationSummary, ParseResult
from .parser import parse_zip

__all__ = [
    "ArchiveTooLargeError",
    "ConversationSummary",
    "ExtractedZipConversation",
    "InvalidArchiveError",
    "ParseResult",
    "UnsupportedExportError",
    "ZipParserError",
    "extract_zip_messages",
    "parse_zip",
]
