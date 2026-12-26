"""Script detection and MSA (Modern Standard Arabic) markers for Algerian Darija.

Darija is written two ways and a persona usually sticks to one:

* **Arabizi**: Latin letters with digits for sounds Latin lacks
  (``3`` = ع, ``7`` = ح, ``9`` = ق, ``5`` = خ, ``8`` = غ, ``2`` = ء), e.g.
  ``wach rak khouya, 3andek wa9t?``
* **Arabic script**: ``واش راك خويا، عندك الوقت؟``

LLMs tend to "correct" Darija into MSA (``ماذا تريد`` instead of ``واش
بغيت``). The marker lists below are words that are typical of MSA and that
Darija replaces with its own word. They are used twice: to tell the model
which words to avoid (``DARIJA_VS_MSA``) and to check a generated reply
(:func:`find_msa_markers`). The lists are deliberately short and
high-precision: a false alarm costs a needless regeneration, so words that
Darija speakers also use (``لكن``, ``lakin``, ``هذا``) are left out.
"""

from __future__ import annotations

import enum
import re
import unicodedata


class Script(str, enum.Enum):
    """The two ways Darija is typed."""

    arabizi = "arabizi"
    arabic = "arabic"


_ARABIC_LETTER = re.compile(r"[ء-يٮ-ۓۺ-ۿ]")
_LATIN_LETTER = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]")
_ARABIZI_DIGIT_IN_WORD = re.compile(r"(?<=[A-Za-z])[235789]|[235789](?=[A-Za-z])")
_TASHKEEL = re.compile(r"[ً-ْٰـ]")  # diacritics + tatweel

# Digit -> Arabic letter, shown to the model so its Arabizi matches the convention.
ARABIZI_DIGITS = {"2": "ء", "3": "ع", "5": "خ", "7": "ح", "8": "غ", "9": "ق"}

# (MSA word to avoid, Darija Arabic script, Darija Arabizi)
DARIJA_VS_MSA: tuple[tuple[str, str, str], ...] = (
    ("ماذا", "واش", "wach"),
    ("لماذا", "علاش", "3lach"),
    ("كيف", "كيفاش", "kifach"),
    ("أين", "وين", "win"),
    ("متى", "وقتاش", "wa9tach"),
    ("الآن", "دروك", "dork"),
    ("أريد", "بغيت", "bghit"),
    ("ليس", "ماشي", "machi"),
    ("جدا", "بزاف", "bezzaf"),
    ("سوف", "رايح / غادي", "rayah / ghadi"),
    ("هل", "واش", "wach"),
    ("لأن", "خاطر", "5ater"),
    ("حسنا", "مليح / واخا", "mli7 / wakha"),
)

# Arabic-script MSA markers (normalised: no diacritics, alef variants -> ا).
_MSA_ARABIC = (
    "ماذا",
    "لماذا",
    "سوف",
    "ليس",
    "لست",
    "لسنا",
    "الان",
    "اريد",
    "نريد",
    "تريد",
    "جدا",
    "هل",
    "لقد",
    "انني",
    "حسنا",
    "اين",
    "متى",
    "لان",
    "كيف حالك",
)

# MSA transliterated in Latin letters (Arabizi). Only words Darija never uses.
_MSA_ARABIZI = ("madha", "limadha", "sawfa", "laysa", "lastu", "jiddan", "uridu", "al2an", "hasanan")


def normalize_arabic(text: str) -> str:
    """Strip diacritics/tatweel and unify alef and alef-maqsura forms."""
    text = unicodedata.normalize("NFC", text)
    text = _TASHKEEL.sub("", text)
    return text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")


def letter_counts(text: str) -> tuple[int, int]:
    """Return ``(arabic_letters, latin_letters)`` in *text*."""
    return len(_ARABIC_LETTER.findall(text)), len(_LATIN_LETTER.findall(text))


def detect_script(text: str) -> Script | None:
    """Which script *text* is mostly written in; ``None`` if it has no letters.

    Latin text counts as Arabizi: French/English words inside Darija are normal
    code-switching and are written in Latin letters either way.
    """
    arabic, latin = letter_counts(text)
    if arabic == 0 and latin == 0:
        return None
    return Script.arabic if arabic > latin else Script.arabizi


def looks_like_arabizi(text: str) -> bool:
    """Latin text that uses the Arabizi digit convention (``3andek``, ``wa9t``)."""
    return detect_script(text) is Script.arabizi and bool(_ARABIZI_DIGIT_IN_WORD.search(text))


def _arabic_word_pattern(word: str) -> re.Pattern:
    # Arabic has no \b that works reliably across scripts: use letter lookarounds.
    # A single leading و ("and") or ف is allowed as a prefix (وهل, فماذا).
    return re.compile(rf"(?<![ء-ي])(?:[وف])?{re.escape(word)}(?![ء-ي])")


_MSA_ARABIC_PATTERNS = tuple((w, _arabic_word_pattern(w)) for w in _MSA_ARABIC)
_MSA_ARABIZI_PATTERNS = tuple((w, re.compile(rf"(?<![a-z0-9]){w}(?![a-z0-9])", re.IGNORECASE)) for w in _MSA_ARABIZI)


def find_msa_markers(text: str) -> list[str]:
    """MSA marker words found in *text* (both scripts), in list order, deduplicated."""
    found: list[str] = []
    normalized = normalize_arabic(text)
    for word, pattern in _MSA_ARABIC_PATTERNS:
        if pattern.search(normalized):
            found.append(word)
    for word, pattern in _MSA_ARABIZI_PATTERNS:
        if pattern.search(text):
            found.append(word)
    return found
