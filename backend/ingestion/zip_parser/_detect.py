"""Platform auto-detection from ZIP archive contents.

Inspects the member list and—when necessary—a small portion of member content
to identify which social-platform export the archive represents.

Detection order:
1. Telegram  – ``result.json`` at the archive root with ``"messages"`` key.
2. WhatsApp  – at least one ``.txt`` member whose first line matches a known
   WhatsApp timestamp pattern.
3. Facebook  – ``messages/inbox/`` directory **and** a
   ``profile_information/`` directory.
4. Instagram – ``messages/inbox/`` directory (Facebook markers absent).
"""

import json
import re
import zipfile

# WhatsApp timestamp patterns:
#   iOS    – [DD/MM/YYYY, HH:MM:SS] ...
#   Android – DD/MM/YYYY, HH:MM - ...
_WA_IOS_RE = re.compile(r"^\[\d{1,2}/\d{1,2}/\d{2,4},\s*\d{1,2}:\d{2}")
_WA_ANDROID_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4},\s*\d{1,2}:\d{2}\s*-\s*")


def _member_names(zf: zipfile.ZipFile) -> set[str]:
    """Return the set of all normalised member names in *zf*.

    Args:
        zf: An open :class:`~zipfile.ZipFile`.

    Returns:
        Set of forward-slash normalised member name strings.
    """
    return {info.filename.replace("\\", "/") for info in zf.infolist()}


def _is_telegram(zf: zipfile.ZipFile, names: set[str]) -> bool:
    """Return ``True`` when the archive looks like a Telegram export.

    Args:
        zf: An open :class:`~zipfile.ZipFile`.
        names: Pre-computed set of member names.

    Returns:
        ``True`` if ``result.json`` exists at the root and contains a
        ``"messages"`` key; ``False`` otherwise.
    """
    if "result.json" not in names:
        return False
    try:
        data = json.loads(zf.read("result.json").decode("utf-8", errors="replace"))
        return isinstance(data, dict) and "messages" in data
    except Exception:  # noqa: BLE001
        return False


def _is_whatsapp(zf: zipfile.ZipFile, names: set[str]) -> bool:
    """Return ``True`` when any ``.txt`` member looks like a WhatsApp export.

    Args:
        zf: An open :class:`~zipfile.ZipFile`.
        names: Pre-computed set of member names.

    Returns:
        ``True`` if the first non-empty line of any ``.txt`` member matches a
        WhatsApp timestamp pattern.
    """
    for name in names:
        if not name.lower().endswith(".txt"):
            continue
        try:
            raw = zf.read(name).decode("utf-8", errors="replace")
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                if _WA_IOS_RE.match(line) or _WA_ANDROID_RE.match(line):
                    return True
                break  # Only check the first non-empty line.
        except (KeyError, zipfile.BadZipFile, OSError):
            return False
    return False


def _has_inbox(names: set[str]) -> bool:
    """Return ``True`` when the archive contains a ``messages/inbox/`` tree.

    Args:
        names: Pre-computed set of member names.

    Returns:
        ``True`` if any member path starts with ``messages/inbox/``.
    """
    return any(n.startswith("messages/inbox/") for n in names)


def _is_facebook(names: set[str]) -> bool:
    """Return ``True`` when ``messages/inbox/`` and Facebook markers are present.

    Args:
        names: Pre-computed set of member names.

    Returns:
        ``True`` if the archive looks like a Facebook Messenger export.
    """
    if not _has_inbox(names):
        return False
    # Facebook personal data exports include a profile_information directory.
    return any(n.startswith("profile_information/") for n in names)


def detect_platform(zf: zipfile.ZipFile) -> str:
    """Identify the social platform that generated *zf*.

    Args:
        zf: An open :class:`~zipfile.ZipFile` whose members have already
            passed security checks.

    Returns:
        One of ``"telegram"``, ``"whatsapp"``, ``"facebook"``, or
        ``"instagram"``.

    Raises:
        :class:`~zip_parser.exceptions.UnsupportedExportError`: If the archive
            does not match any known export format.
    """
    from .exceptions import UnsupportedExportError

    names = _member_names(zf)

    if _is_telegram(zf, names):
        return "telegram"
    if _is_whatsapp(zf, names):
        return "whatsapp"
    if _is_facebook(names):
        return "facebook"
    if _has_inbox(names):
        return "instagram"

    raise UnsupportedExportError(
        "Cannot identify the export platform from the archive structure. "
        "Supported formats: Instagram, Facebook Messenger, WhatsApp, Telegram."
    )
