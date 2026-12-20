"""Custom exceptions raised by the ZIP archive parser.

All exceptions derive from :class:`ZipParserError` so callers can catch the
entire family with a single ``except ZipParserError`` clause.
"""


class ZipParserError(Exception):
    """Base exception for all ZIP parser failures.

    Args:
        message: Human-readable description of the failure.
    """


class InvalidArchiveError(ZipParserError):
    """Raised when the supplied bytes are not a valid or safe ZIP archive.

    Covers corrupt ZIPs, zip-slip paths, and nested archive members.

    Args:
        message: Human-readable description of the failure.
    """


class ArchiveTooLargeError(ZipParserError):
    """Raised when the archive exceeds safety size or file-count limits.

    Args:
        message: Human-readable description of the limit that was exceeded.
    """


class UnsupportedExportError(ZipParserError):
    """Raised when the archive structure does not match any known export format.

    Args:
        message: Human-readable description of the detection failure.
    """
