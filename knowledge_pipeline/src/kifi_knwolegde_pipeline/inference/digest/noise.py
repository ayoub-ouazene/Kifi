"""Group-chat messages: normalise them, drop casual noise, spot what matters.

Group chats (class groups, family, clubs, work) are mostly banter: greetings,
"hhh", stickers, "+1", reactions. Those never reach the LLM. Everything else is
kept, and messages that look like an **announcement**, a **deadline** or an
**action item** are tagged, in Darija (Arabizi and Arabic letters), French and
English.

The tags drive two things in :mod:`.digest`: a message with a signal is never
dropped as noise, and *strong* signals are a safety net. If the LLM misses one,
it is added back, so key items are not lost.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from kifi_knwolegde_pipeline.inference.darija import normalize_arabic
from kifi_knwolegde_pipeline.inference.security import (
    detect_injection,
    redact,
    sanitize_untrusted,
)
from pydantic import BaseModel, ConfigDict

Kind = Literal["announcement", "deadline", "action"]
KINDS: tuple[Kind, ...] = ("deadline", "action", "announcement")  # priority order

MAX_MESSAGE_CHARS = 800


class GroupMessage(BaseModel):
    """One group message after normalisation. ``id`` is its 1-based position."""

    model_config = ConfigDict(frozen=True)

    id: int
    sender: str
    text: str
    timestamp: datetime | None = None
    kinds: frozenset[Kind] = frozenset()
    strong: bool = False
    due: str | None = None
    injection: tuple[str, ...] = ()  # injection attempts found (the text is kept, as data)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
# ``redact`` (e-mails, phones, RIP/CCP, cards, IBAN, passwords) comes from
# :mod:`~kifi_knwolegde_pipeline.inference.security` and is re-exported here.
__all__ = ["KINDS", "FilterResult", "GroupMessage", "Kind", "detect_signals", "noise_reason", "prepare_messages", "redact"]


def _fold(text: str) -> str:
    """Lowercase, accents and Arabic variants unified, letter runs collapsed, no punctuation."""
    text = normalize_arabic(text).lower().replace("’", "'")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s'+?]", " ", text)
    text = re.sub(r"(\D)\1+", r"\1", text)  # salaaam -> salam, hhhh -> h, ههههه -> ه
    return " ".join(text.split())


def _parse_timestamp(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    if isinstance(raw, int | float):
        seconds = raw / 1000 if raw > 10**11 else raw
        return datetime.fromtimestamp(seconds, tz=UTC)
    try:
        parsed = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# ---------------------------------------------------------------------------
# Noise
# ---------------------------------------------------------------------------
_PLACEHOLDERS = (
    "<media omitted>", "<médias omis>", "<medias omis>", "image omitted", "image absente", "sticker omitted",
    "gif omitted", "audio omitted", "video omitted", "vidéo absente", "this message was deleted",
    "you deleted this message", "ce message a été supprimé", "vous avez supprimé ce message",
    "تم حذف هذه الرسالة", "لقد حذفت هذه الرسالة", "waiting for this message", "null", "none", "nan",
    "reacted", "a réagi", "missed voice call", "missed video call", "appel vocal manqué",
)  # fmt: skip
_PLACEHOLDER_RE = re.compile(
    r"^(?:<attached:[^>]*>|‎?\[?(?:sticker|photo|image|gif|audio|video|vidéo)\]?|"
    r"(?:reacted|a réagi|تفاعل)\b.*)$",
    re.IGNORECASE,
)

# Folded forms (see _fold) of greetings, thanks, laughs, agreement and fillers.
_ACK_PHRASES = {
    "salam alaykoum", "salam alaykom", "salam 3likom", "salam 3alaykoum", "wa3alaykoum salam",
    "wa alaykoum salam", "sba7 lkhir", "sbah elkhir", "msa lkhir", "tesb7o 3la khir", "yatik saha",
    "ya3tik saha", "bara9a laho fik", "trop bien", "thank you", "moi aussi", "moi non plus", "ana tani",
    "ana thani", "same here", "ça va", "ca va", "c bon", "c'est bon", "ok merci", "bon courage",
    "السلام عليكم", "وعليكم السلام", "بارك الله فيك", "بارك الله فيكم", "ان شاء الله", "الحمد لله",
    "صباح الخير", "مساء الخير", "يعطيك الصحة",
}  # fmt: skip
_ACK_TOKENS = {
    "ok", "oki", "okay", "okey", "dac", "dak", "d'acord", "wakha", "wah", "wa", "ih", "iyeh", "ey", "yes", "ya",
    "oui", "ouais", "wi", "no", "non", "nn", "la", "lala", "merci", "mrc", "mci", "thanks", "thx", "ty", "saha",
    "sa7a", "sahit", "sa7it", "sahitou", "sa7itou", "bravo", "mabrouk", "mabrok", "tbarkalah", "tbarklah",
    "top", "nice", "cool", "super", "grave", "lol", "mdr", "ptdr", "xd", "h", "hh", "ha", "haha", "hihi", "hah",
    "ah", "oh", "wow", "salam", "slm", "salut", "hi", "hello", "hey", "wesh", "wech", "bonjour", "bjr",
    "bonsoir", "bsr", "cc", "coucou", "labas", "cv", "hamdoulah", "hamdulah", "hamdolah", "inchalah",
    "nchalah", "amine", "amin", "+1", "same", "pareil", "kifkif", "khouya", "kho", "khti", "sahbi",
    "les", "gars", "frr", "frero", "bro", "jma3a", "ga3", "?", "??", "hmm", "mm", "bien", "tres", "ma3lich",
    "سلام", "شكرا", "صحيت", "صحا", "مبروك", "اوكي", "واخا", "نعم", "لا", "امين", "ه", "هه", "اه", "يا",
    "خويا", "جماعة", "تبارك", "الله", "مليح", "صح", "عليكم", "وعليكم", "السلام", "alaykoum", "alikoum",
    "3likom", "3alaykoum", "wa3alaykoum", "alaykom",
}  # fmt: skip


def noise_reason(text: str) -> str | None:
    """Return why *text* is casual noise (``None`` if it may matter).

    Only use this on messages without a signal (see :func:`detect_signals`).
    """
    stripped = text.strip()
    lowered = stripped.lower()
    if not stripped:
        return "empty"
    if lowered in _PLACEHOLDERS or _PLACEHOLDER_RE.match(stripped):
        return "media or system notice"
    if not re.search(r"\w", stripped):
        return "emoji or punctuation only"
    folded = _fold(stripped)
    if not folded or folded in _ACK_PHRASES:
        return "greeting, thanks or reaction"
    tokens = folded.split()
    if len(tokens) <= 6 and all(t in _ACK_TOKENS or t.strip("?") in _ACK_TOKENS for t in tokens):
        return "greeting, thanks or reaction"
    return None


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------
def _words(*items: str) -> str:
    return "|".join(items)


_B, _E = r"(?<![\w])", r"(?![\w])"

_ANNOUNCE_RE = re.compile(
    _B + "(?:" + _words(
        r"important", r"urgent", r"attention", r"annonce", r"announcement", r"avis", r"info(?:rmation)?s?",
        r"rappel", r"reminder", r"nouveau", r"nouvelle", r"changement", r"chang[ée]e?", r"annul[ée]e?s?",
        r"cancel(?:l?ed)?", r"report[ée]e?", r"postponed", r"moved", r"d[ée]plac[ée]e?", r"officiel",
        r"jdid", r"jdida", r"t7awel", r"t7awlet", r"tbedel", r"tbdel", r"tbadel", r"tbedlet", r"t2ajel", r"t2ajlet", r"tanbih",
        r"مهم", r"عاجل", r"اعلان", r"تنبيه", r"تذكير", r"ملاحظة", r"تاجيل", r"تاجل", r"تاجلت", r"الغاء",
        r"تلغى", r"تبدل", r"تبدلت", r"تحول", r"تحولت", r"رسمي", r"جديد", r"جديدة",
    ) + ")" + _E,
    re.IGNORECASE,
)  # fmt: skip
_EMPHASIS_RE = re.compile(
    r"[📢📣⚠❗‼🚨📌🔴⏰]|(?<![\w@])(?:" + _words(
        r"@all", r"@everyone", r"tout le monde", r"everyone", r"kol wa7ed", r"koul wa7ed", r"ga3 nas", r"ga3kom",
        r"الجميع", r"كل واحد",
    ) + ")" + _E,
    re.IGNORECASE,
)  # fmt: skip
_DEADLINE_WORD_RE = re.compile(
    _B + "(?:" + _words(
        r"deadline", r"due", r"avant", r"before", r"until", r"jusqu'?(?:à|a|au)", r"au plus tard",
        r"dernier d[ée]lai", r"date limite", r"last day", r"dernier jour", r"by (?:monday|tuesday|wednesday|"
        r"thursday|friday|saturday|sunday|tomorrow|tonight)", r"9bel", r"qbel", r"9bal", r"9ble", r"akher ajal",
        r"a5er ajal", r"قبل", r"حتى", r"اخر اجل", r"اخر يوم", r"اخر موعد", r"موعد",
    ) + ")" + _E,
    re.IGNORECASE,
)  # fmt: skip
_EVENT_RE = re.compile(
    _B + "(?:" + _words(
        r"exam(?:en)?s?", r"tests?", r"interros?", r"interrogation", r"contr[ôo]le", r"ctrl", r"tp\d*", r"td\d*",
        r"devoirs?", r"projets?", r"project", r"soutenance", r"rendu", r"remise", r"r[ée]union", r"meeting",
        r"inscription", r"registration", r"paiement", r"payment", r"cotisation", r"sortie", r"rattrapage",
        r"emploi du temps", r"s[ée]ance", r"rdv", r"rendez[- ]vous", r"examen final", r"امتحان", r"الامتحان", r"امتحانات", r"فرض", r"اختبار", r"مشروع", r"اجتماع", r"التسجيل",
        r"تسجيل", r"دفع", r"الدفع", r"خرجة", r"الاستدراكي", r"استدراكي", r"حصة", r"موعد",
    ) + ")" + _E,
    re.IGNORECASE,
)  # fmt: skip
_WHEN_RE = re.compile(
    r"(?<!\d)\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?(?!\d)"  # 12/01, 12-01-2027
    r"|(?<!\d)\d{1,2}\s?(?:h|:)\s?\d{0,2}(?!\d)"  # 23h59, 14:00, 8h
    r"|" + _B + "(?:" + _words(
        r"aujourd'?hui", r"ce soir", r"demain", r"apr[èe]s[- ]demain", r"today", r"tonight", r"tomorrow",
        r"ghodwa", r"ghedwa", r"ghdwa", r"lyoum", r"elyoum", r"had l3chiya", r"ba3d ghodwa",
        r"lundi", r"mardi", r"mercredi", r"jeudi", r"vendredi", r"samedi", r"dimanche",
        r"monday", r"tuesday", r"wednesday", r"thursday", r"friday", r"saturday", r"sunday",
        r"sebt", r"l7ad", r"el7ad", r"l7ed", r"tnin", r"letnin", r"tlata", r"ttlata", r"larb3a", r"lerb3a",
        r"lkhmis", r"lekhmis", r"ldjem3a", r"ljem3a", r"jem3a", r"jom3a",
        r"اليوم", r"غدوة", r"غدا", r"بعد غدوة", r"العشية", r"السبت", r"الاحد", r"الاثنين", r"الثلاثاء", r"الاربعاء",
        r"الخميس", r"الجمعة",
    ) + ")" + _E
    + r"|" + _B + r"(?:\d{1,2}(?:er)?\s+)?(?:" + _words(
        r"janvier", r"f[ée]vrier", r"mars", r"avril", r"mai", r"juin", r"juillet", r"ao[ûu]t", r"septembre",
        r"octobre", r"novembre", r"d[ée]cembre", r"january", r"february", r"march", r"april", r"june", r"july",
        r"august", r"september", r"october", r"november", r"december",
        r"جانفي", r"فيفري", r"مارس", r"افريل", r"ماي", r"جوان", r"جويلية", r"اوت", r"سبتمبر", r"اكتوبر", r"نوفمبر",
        r"ديسمبر",
    ) + ")" + _E,
    re.IGNORECASE,
)  # fmt: skip
_AUTHORITY_RE = re.compile(
    _B + "(?:" + _words(
        r"prof", r"profs", r"professeur", r"professeure", r"enseignant", r"enseignante", r"l'?prof", r"ostad",
        r"l2ostad", r"administration", r"admin", r"chef", r"responsable", r"d[ée]l[ée]gu[ée]", r"coach",
        r"direction", r"directeur", r"la fac", r"l'[ée]cole", r"الاستاذ", r"الاستاذة", r"استاذ", r"الادارة",
        r"المدير", r"الجامعة", r"المسؤول",
    ) + ")" + _E,
    re.IGNORECASE,
)  # fmt: skip
_MENTION_RE = re.compile(r"(?:^|\s)@\w+")
_ACTION_RE = re.compile(
    _B + "(?:" + _words(
        r"lazem", r"lazm", r"lzm", r"khass", r"khas", r"ma tensawch", r"matensawch", r"matensawech",
        r"n'?oubliez pas", r"oubliez pas", r"n'?oublie pas", r"don'?t forget", r"please", r"pls", r"plz",
        r"svp", r"stp", r"s'il vous pla[îi]t", r"merci de", r"veuillez", r"il faut", r"faut", r"must",
        r"need to", r"have to", r"required", r"obligatoire", r"envoyez", r"envoie", r"ramenez", r"apportez",
        r"inscrivez[- ]vous", r"remplissez", r"register", r"sign up", r"submit", r"send", r"bring", r"fill",
        r"pay", r"payez", r"confirm(?:ez)?", r"khalsou", r"khelsou", r"ab3tou", r"b3tou", r"ab3tolo",
        r"jibou", r"sajlou", r"sejlou", r"3amrou", r"3emrou", r"y3amer", r"t3amrou", r"y3amrou", r"confirmiw", r"envoyiw", r"ramniw",
        r"لازم", r"يجب", r"ضروري", r"لاتنساو", r"ماتنساوش", r"ما تنساوش", r"سجلو", r"سجلوا", r"ابعثو",
        r"ابعثوا", r"ارسلو", r"ارسلوا", r"جيبو", r"جيبوا", r"خلصو", r"خلصوا", r"عمرو", r"عمروا", r"اكدو",
    ) + ")" + _E,
    re.IGNORECASE,
)  # fmt: skip


def detect_signals(text: str) -> tuple[frozenset[Kind], bool, str | None]:
    """Return ``(kinds, strong, due)`` for one message.

    * ``announcement``: an announcement word (important, rappel, t7awel, مهم…),
      emphasis (📢, @all, kol wa7ed…), or someone in charge (prof, admin,
      الأستاذ…) talking about an event or a date;
    * ``deadline``: a deadline word (avant, 9bel, قبل…) with a date or an event,
      or a date/hour/weekday (ghodwa, 15 جانفي…) next to an event (exam, TP,
      réunion, امتحان…);
    * ``action``: an obligation or request (lazem, n'oubliez pas, please, سجلو…)
      or an @mention.

    *strong* means a message of at least four words with two or more kinds, or
    one kind backed by three or more distinct cues (e.g. "inscription avant
    jeudi" has an event, a deadline word and a day). The coverage guard keeps
    strong messages in the digest even if the LLM misses them. *due* is the
    time phrase found, if any (e.g. ``"dimanche 23h59"``).
    """
    folded = normalize_arabic(text)
    when = [m.group(0).strip() for m in _WHEN_RE.finditer(folded)]
    cues = {
        "announce": bool(_ANNOUNCE_RE.search(folded)),
        "emphasis": bool(_EMPHASIS_RE.search(text)),
        "authority": bool(_AUTHORITY_RE.search(folded)),
        "deadline_word": bool(_DEADLINE_WORD_RE.search(folded)),
        "when": bool(when),
        "event": bool(_EVENT_RE.search(folded)),
        "mention": bool(_MENTION_RE.search(text)),
        "request": bool(_ACTION_RE.search(folded)),
    }
    kinds: set[Kind] = set()
    if cues["announce"] or cues["emphasis"] or (cues["authority"] and (cues["event"] or cues["when"])):
        kinds.add("announcement")
    if (cues["deadline_word"] and (cues["when"] or cues["event"])) or (cues["when"] and cues["event"]):
        kinds.add("deadline")
    if cues["request"] or cues["mention"]:
        kinds.add("action")
    long_enough = len(text.split()) >= 4
    strong = bool(kinds) and long_enough and (len(kinds) >= 2 or sum(cues.values()) >= 3)
    due = " ".join(dict.fromkeys(when)) or None
    return frozenset(kinds), strong, due


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
class FilterResult(BaseModel):
    """Messages kept for summarising, plus why the others were dropped."""

    kept: list[GroupMessage]
    dropped: dict[int, str]
    total: int


def prepare_messages(history: Sequence[Mapping[str, Any]]) -> FilterResult:
    r"""Normalise ``conversation_history`` turns and drop casual noise.

    Args:
        history: Turns with ``sender``/``text``/``timestamp`` (the backend's
            ``InferenceRequest.conversation_history``), oldest first. ``text``
            may also be under ``content``; ``sender`` under ``sender_name``.

    A turn with several lines (the backend joins a sender's burst with
    ``\n``) is split back into one message per line, so "hhh" glued to an
    announcement is still dropped.

    Returns:
        Kept messages (ids count messages from 1, after splitting bursts;
        without bursts they are positions in *history*), with PII redacted
        and signals tagged. Messages with a signal are never dropped
        as noise. Exact repeats (e.g. a forwarded announcement) keep only
        the first copy.
    """
    kept: list[GroupMessage] = []
    dropped: dict[int, str] = {}
    recent: dict[str, int] = {}
    lines = [
        (turn, line)
        for turn in history
        for line in (str(turn.get("text", turn.get("content")) or "").splitlines() or [""])
        if line.strip() or not str(turn.get("text", turn.get("content")) or "").strip()
    ]
    for position, (turn, line) in enumerate(lines, 1):
        text = " ".join(sanitize_untrusted(line).split())
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[: MAX_MESSAGE_CHARS - 1] + "…"
        kinds, strong, due = detect_signals(text) if text else (frozenset(), False, None)
        reason = None if kinds else noise_reason(text)
        key = _fold(text)
        if reason is None and key in recent:
            reason = f"repeat of message {recent[key]}"
        if reason:
            dropped[position] = reason
            continue
        recent[key] = position
        sender = str(turn.get("sender") or turn.get("sender_name") or "someone").strip() or "someone"
        kept.append(
            GroupMessage(
                id=position,
                sender=redact(sender),
                text=redact(text),
                timestamp=_parse_timestamp(turn.get("timestamp", turn.get("timestamp_ms"))),
                kinds=kinds,
                strong=strong,
                due=due,
                injection=detect_injection(text),
            )
        )
    return FilterResult(kept=kept, dropped=dropped, total=len(lines))
