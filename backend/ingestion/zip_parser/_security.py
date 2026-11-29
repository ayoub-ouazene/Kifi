"""Security guards for ZIP archive ingestion.

Protects against three attack classes:

* **Zip-slip** – archive members whose paths escape the virtual root via
  ``../`` or absolute paths.
* **Zip bomb (count)** – archives with an excessive number of members.
* **Zip bomb (size)** – archives whose total or per-file uncompressed size
  exceeds safe limits.
* **Nested archives** – members that are themselves ``.zip`` files.

All limits are module-level constants so they can be overridden in tests via
``monkeypatch``.
"""

import re
import zipfile
from pathlib import PurePosixPath

from .exceptions import ArchiveTooLargeError, InvalidArchiveError

#: Maximum number of members allowed in a single archive.
MAX_FILE_COUNT: int = 10_000

#: Maximum uncompressed size (bytes) of any single archive member.
MAX_FILE_BYTES: int = 100 * 1024 * 1024  # 100 MB

#: Maximum total uncompressed size (bytes) of all members combined.
MAX_TOTAL_BYTES: int = 500 * 1024 * 1024  # 500 MB

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _guard_member_path(name: str) -> None:
    """Reject archive member paths that could escape the extraction root.

    Args:
        name: The member path as stored inside the ZIP archive.

    Raises:
        InvalidArchiveError: If the path is absolute or contains ``..``
            components.
    """
    # Normalise separators to forward slash for consistent splitting.
    normalised = name.replace("\\", "/")
    if PurePosixPath(normalised).is_absolute() or _WINDOWS_DRIVE_RE.match(normalised):
        raise InvalidArchiveError(f"Unsafe absolute path in archive: {name!r}")
    parts = normalised.split("/")
    if ".." in parts:
        raise InvalidArchiveError(
            f"Path traversal detected in archive member: {name!r}"
        )


def guard_archive(zf: zipfile.ZipFile) -> None:
    """Validate every member of *zf* against all security limits.

    Args:
        zf: An open :class:`~zipfile.ZipFile` object.

    Raises:
        InvalidArchiveError: If any member has an unsafe path or is itself a
            ZIP archive.
        ArchiveTooLargeError: If the member count or uncompressed size exceeds
            configured limits.
    """
    import sys

    # Import the module so monkeypatch can override the constants at runtime.
    _mod = sys.modules[__name__]

    members = zf.infolist()

    if len(members) > _mod.MAX_FILE_COUNT:
        raise ArchiveTooLargeError(
            f"Archive contains {len(members)} members; limit is {_mod.MAX_FILE_COUNT}."
        )

    total_bytes = 0
    for info in members:
        _guard_member_path(info.filename)

        if info.filename.lower().endswith(".zip"):
            raise InvalidArchiveError(
                f"Nested ZIP archives are not permitted: {info.filename!r}"
            )

        if info.file_size > _mod.MAX_FILE_BYTES:
            raise ArchiveTooLargeError(
                f"Member {info.filename!r} is {info.file_size} bytes uncompressed; "
                f"limit is {_mod.MAX_FILE_BYTES}."
            )

        total_bytes += info.file_size
        if total_bytes > _mod.MAX_TOTAL_BYTES:
            raise ArchiveTooLargeError(
                f"Archive total uncompressed size exceeds {_mod.MAX_TOTAL_BYTES} bytes."
            )
