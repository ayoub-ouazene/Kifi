"""Main entry point for the in-memory ZIP archive parser.

Accepts raw ``bytes`` or a binary file-like object, validates the archive
against security limits (zip-slip, zip bombs, nested archives), auto-detects
the source platform, and delegates to the matching platform parser.

Nothing is ever written to disk.
"""

import io
import zipfile
from typing import BinaryIO

from ._detect import detect_platform
from ._facebook import parse_facebook
from ._instagram import parse_instagram
from ._security import guard_archive
from ._telegram import parse_telegram
from ._whatsapp import parse_whatsapp
from .exceptions import InvalidArchiveError
from .models import ParseResult

_PARSERS = {
    "instagram": parse_instagram,
    "facebook": parse_facebook,
    "whatsapp": parse_whatsapp,
    "telegram": parse_telegram,
}


def parse_zip(source: bytes | BinaryIO) -> ParseResult:
    """Parse an uploaded social-media export ZIP entirely in memory.

    Args:
        source: Raw bytes of the ``.zip`` archive, or an open binary file-like
            object (must support ``read()`` and ``seek()``).

    Returns:
        A :class:`~zip_parser.models.ParseResult` containing the detected
        platform, list of conversation summaries, and any non-fatal warnings.

    Raises:
        InvalidArchiveError: If *source* is not a valid ZIP, is corrupt,
            contains unsafe paths (zip-slip), or contains nested archives.
        ArchiveTooLargeError: If the archive exceeds file-count or
            uncompressed-size safety limits.
        UnsupportedExportError: If the archive structure does not match any
            supported platform (Instagram, Facebook, WhatsApp, Telegram).
    """
    stream: BinaryIO = (
        io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    )

    try:
        zf = zipfile.ZipFile(stream, "r")
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise InvalidArchiveError(f"Not a valid ZIP archive: {exc}") from exc

    with zf:
        guard_archive(zf)
        platform = detect_platform(zf)
        parser_fn = _PARSERS[platform]
        return parser_fn(zf)
