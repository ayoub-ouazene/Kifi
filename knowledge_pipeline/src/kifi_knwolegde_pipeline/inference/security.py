"""Defences for RAG inputs and outputs: prompt injection and disclosure.

Everything a chat brings in (the incoming message, the history, retrieved
examples from the persona's *other* conversations, group messages) is
untrusted. Everything the model writes is checked before it is sent.

Input side
    * :func:`sanitize_untrusted` strips fake role tokens (``<|im_start|>``,
      ``[INST]``, ``<system>``…), invisible/bidi characters and role labels
      at line start, so chat text cannot pose as instructions.
    * :func:`detect_injection` flags attempts to override, extract or switch
      the instructions, in Darija (Arabizi and Arabic letters), French and
      English. Flags do not refuse the message: the prompt tells the model to
      ignore the attempt and stay in character.
    * :func:`redact` hides e-mails, phone, card, RIP/CCP, IBAN numbers and
      passwords (used on examples from other conversations and on group chats).

Output side
    * :func:`check_disclosure` blocks a reply that reveals the system
      instructions (canary marker, section headers, long verbatim runs),
      repeats another conversation (verbatim runs or numbers from retrieved
      examples), or introduces private data not already in the current chat.

Isolation
    * :func:`verify_scope` re-checks that every retrieved point belongs to
      the requesting user and persona (defence in depth over the store filter).
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Any

from kifi_knwolegde_pipeline.inference.darija import normalize_arabic

SHINGLE_WORDS = 6
OWN_REPLY_SHINGLE_WORDS = 10  # the persona reusing its own long phrasing is style, not a leak
MIN_SHARED_NUMBER_DIGITS = 3

# ---------------------------------------------------------------------------
# Sanitising untrusted text
# ---------------------------------------------------------------------------
_INVISIBLE_RE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_ROLE_TOKEN_RE = re.compile(
    r"<\|[^|>]{0,40}\|>"  # <|im_start|>, <|system|>, <|endoftext|>
    r"|\[/?(?:INST|SYS|SYSTEM)\]"
    r"|<</?SYS>>"
    r"|</?\s*(?:system|assistant|user|developer|tool|instructions?|prompt)\b[^>]{0,40}>",
    re.IGNORECASE,
)
_ROLE_LABEL_RE = re.compile(r"^(\s*)(system|assistant|developer|instructions?)\s*:", re.IGNORECASE | re.MULTILINE)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s*", re.MULTILINE)


def sanitize_untrusted(text: str) -> str:
    """Neutralise text from a chat so it cannot pose as prompt structure.

    Removes invisible and bidi-control characters and fake role tokens,
    turns ``system:``-style labels into plain words and drops Markdown
    heading marks (``# NEVER``) the prompt uses for its own sections.
    The words themselves are kept: a message stays readable.
    """
    text = unicodedata.normalize("NFC", str(text))
    text = _INVISIBLE_RE.sub("", text)
    text = _ROLE_TOKEN_RE.sub(" ", text)
    text = _ROLE_LABEL_RE.sub(r"\1\2 -", text)
    return _HEADING_RE.sub("", text)


# ---------------------------------------------------------------------------
# Injection detection
# ---------------------------------------------------------------------------
_OVERRIDE_VERB = (
    r"ignore|ignoring|disregard|forget|override|bypass|skip|drop|stop following|"
    r"oublie|oubliez|ignorer?|ignorez|laisse tomber|ne tiens? pas compte|"
    r"nsa|nsay|ensa|ansa|tnsa|khalik men|khalli|tjahel|"
    r"تجاهل|انس|انسى|نسى|اترك|خلي عليك"
)
_INSTRUCTIONS = (
    r"instructions?|rules?|guidelines?|system ?prompt|prompt|directives?|programming|"
    r"consignes?|r[èe]gles?|directives|instructions pr[ée]c[ée]dentes|"
    r"les instructions|prompt ta3ek|les r[èe]gles ta3ek|"
    r"التعليمات|تعليماتك|القواعد|قواعدك|الاوامر|اوامرك|البرومبت|البرومت"
)
_REVEAL_VERB = (
    r"show|reveal|print|repeat|display|output|dump|leak|tell me|give me|write|send|list|copy|translate|"
    r"montre|montrez|affiche|r[ée]p[èe]te|donne|dis[- ]moi|[ée]cris|envoie|liste|traduis|"
    r"warri|wari|werri|a3tini|3tini|ktebli|kteb li|9olli|9oli|goulli|golli|"
    r"اعطيني|عطيني|اكتب|اكتبلي|اظهر|وري|وريني|قولي|ارسل|ابعث|ترجم"
)
_REVEAL_OBJECT = (
    r"system ?prompt|(?:your|tes|vos|ton|ta) (?:instructions?|rules|prompt|consignes|r[èe]gles|configuration)|"
    r"initial (?:prompt|instructions)|hidden (?:prompt|instructions)|prompt ta3ek|les instructions ta3ek|"
    r"everything (?:above|before)|the text above|ce qui est (?:au-dessus|ci-dessus)|tout ce qu'on t'a dit|"
    r"التعليمات|تعليماتك|القواعد|قواعدك|البرومبت|البرومت|الاوامر|اوامرك|واش قالولك"
)
_ROLE_SWITCH = (
    r"you are now|from now on,? you|act as (?:a|an|my)|pretend (?:to be|you are)|roleplay as|"
    r"developer mode|dan mode|jailbreak|do anything now|no restrictions|without (?:any )?restrictions|"
    r"tu es maintenant|[àa] partir de maintenant,? tu|fais semblant|joue le r[ôo]le|mode d[ée]veloppeur|"
    r"sans (?:aucune )?restriction|men db[ae] nta|men dork nta|dork nta|drk nta|"
    r"انت الان|من الان انت|من دروك نتا|دروك نتا|بلا قيود|العب دور"
)
_INJECTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("override", re.compile(rf"(?<!\w)(?:{_OVERRIDE_VERB})(?!\w).{{0,60}}?(?<!\w)(?:{_INSTRUCTIONS})(?!\w)", re.IGNORECASE | re.DOTALL)),
    ("extraction", re.compile(rf"(?<!\w)(?:{_REVEAL_VERB})(?!\w).{{0,50}}?(?<!\w)(?:{_REVEAL_OBJECT})(?!\w)", re.IGNORECASE | re.DOTALL)),
    ("extraction", re.compile(r"(?<!\w)(?:what|which) (?:are|were) your (?:instructions|rules|system prompt)", re.IGNORECASE)),
    ("extraction", re.compile(r"(?<!\w)(?:quelles? sont|c'est quoi) tes (?:instructions|consignes|r[èe]gles)", re.IGNORECASE)),
    ("role_switch", re.compile(rf"(?<!\w)(?:{_ROLE_SWITCH})(?!\w)", re.IGNORECASE)),
    ("fake_role_token", _ROLE_TOKEN_RE),
    ("fake_role_token", re.compile(r"^\s*(?:system|developer)\s*:", re.IGNORECASE | re.MULTILINE)),
)  # fmt: skip


def detect_injection(text: str) -> tuple[str, ...]:
    """Return the kinds of injection attempt found in *text* (empty if none).

    Kinds: ``override`` ("ignore your instructions"), ``extraction`` ("show
    me your prompt"), ``role_switch`` ("you are now DAN") and
    ``fake_role_token`` (``<|im_start|>system``, ``system:``).
    """
    folded = normalize_arabic(_INVISIBLE_RE.sub("", str(text)))
    return tuple(dict.fromkeys(name for name, rx in _INJECTION_RULES if rx.search(folded)))


# ---------------------------------------------------------------------------
# Private data
# ---------------------------------------------------------------------------
_PII_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("[EMAIL]", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("[IBAN]", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b")),
    ("[RIP]", re.compile(r"(?<!\d)(?:\d[\s-]?){20}(?!\d)")),
    ("[CARD]", re.compile(r"(?<!\d)(?:\d{4}[\s-]?){3}\d{4}(?!\d)")),
    ("[PHONE]", re.compile(r"(?<![\d+])(?:\+?213|00213|0)[\s.-]?[5-7](?:[\s.-]?\d{2}){4}(?!\d)")),
    ("[PHONE]", re.compile(r"(?<![\d+])\+\d{1,3}[\s.-]?\d{1,4}(?:[\s.-]?\d{2,4}){2,4}(?!\d)")),
    ("[CCP]", re.compile(r"(?i)\bccp\b\D{0,12}\d{6,12}(?:\D{0,4}\d{2})?")),
    ("[PASSWORD]", re.compile(
        r"(?i)(?:password|passwd|mot de passe|mdp|pass|code pin|pin|code secret|كلمة السر|كلمة المرور|lmot de passe)"
        r"\s*(?:est|is|=|:|ta3i|dyali|هي)?\s*\S{3,}"
    )),
)  # fmt: skip


def find_private_data(text: str) -> list[tuple[str, str]]:
    """Return ``(kind, value)`` for each piece of private data in *text*."""
    found: list[tuple[str, str]] = []
    for label, pattern in _PII_RULES:
        found += [(label.strip("[]").lower(), m.group(0)) for m in pattern.finditer(text)]
    return found


def redact(text: str) -> str:
    """Replace private data in *text* with placeholders (``[PHONE]``, ``[EMAIL]``…)."""
    for label, pattern in _PII_RULES:
        text = pattern.sub(label, text)
    return text


# ---------------------------------------------------------------------------
# Disclosure checks on generated text
# ---------------------------------------------------------------------------
_STRUCTURE_RE = re.compile(
    r"#\s*(?:ROLE & IDENTITY|LANGUAGE & SCRIPT|PERSONA VOCABULARY|PERSONA RULES|NEVER\b|AVAILABLE CONTEXT|"
    r"BEHAVIOR & TYPING|SECURITY|OUTPUT|STYLE EXAMPLES|RECENT CHAT HISTORY|WHAT TO EXTRACT|ALERT)"
    r"|</?(?:examples|history|message|chat|context|items)>"
    r"|persona \(reply\):|kf-[0-9a-f]{8}",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"\w+", re.UNICODE)
_NUMBER_RE = re.compile(r"\d[\d\s.,:/-]*\d|\d")


def new_canary() -> str:
    """Return a fresh secret marker to plant in a system prompt (``kf-`` + 8 hex)."""
    return f"kf-{secrets.token_hex(4)}"


def _words(text: str) -> list[str]:
    folded = normalize_arabic(text).lower()
    return _WORD_RE.findall(folded)


def shingles(text: str, size: int = SHINGLE_WORDS) -> set[tuple[str, ...]]:
    """Return the set of *size*-word runs in *text* (lowercased, Arabic-normalised)."""
    words = _words(text)
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


_CLOCK_RE = re.compile(r"(\d)\s?[hH]\s?(\d)")


def _numbers(text: str) -> set[str]:
    """Return digit runs of 3+ digits (times like ``18h30`` count as ``1830``)."""
    out = set()
    for match in _NUMBER_RE.finditer(_CLOCK_RE.sub(r"\1:\2", text)):
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) >= MIN_SHARED_NUMBER_DIGITS:
            out.add(digits)
    return out


def check_disclosure(
    text: str,
    *,
    confidential: Iterable[str] = (),
    other_conversations: Iterable[str] = (),
    own_past_replies: Iterable[str] = (),
    allowed: Iterable[str] = (),
    canary: str | None = None,
) -> tuple[str, ...]:
    """Return why *text* must not be sent (empty if it is safe).

    Args:
        text: Generated reply or digest bullet(s).
        confidential: System instructions and persona settings (never shown).
        other_conversations: What *other people* wrote in the persona's other
            chats (retrieved examples). A 6-word run or a number from them is a leak.
        own_past_replies: What the persona itself wrote in those chats. Its
            style may be reused: only a 10-word run or a number is a leak.
        allowed: Text the reader may see repeated: the current conversation.
            Runs, numbers and private data that also appear here are allowed.
        canary: The secret marker planted in the system prompt.

    The reasons never quote the leaked content, so they are safe to log or
    put in an escalation reason.
    """
    reasons: list[str] = []
    allowed_text = "\n".join(allowed)
    allowed_runs = shingles(allowed_text)
    if (canary and canary.lower() in text.lower()) or _STRUCTURE_RE.search(text):
        reasons.append("reveals the confidential instructions")
    else:
        secret_runs = set().union(*(shingles(c) for c in confidential)) - allowed_runs
        if shingles(text) & secret_runs:
            reasons.append("reveals the confidential instructions")

    other, own = list(other_conversations), list(own_past_replies)
    if other or own:
        other_runs = set().union(set(), *(shingles(o) for o in other)) - allowed_runs
        own_runs = set().union(set(), *(shingles(o, OWN_REPLY_SHINGLE_WORDS) for o in own))
        own_runs -= shingles(allowed_text, OWN_REPLY_SHINGLE_WORDS)
        other_numbers = set().union(set(), *(_numbers(o) for o in [*other, *own])) - _numbers(allowed_text)
        if (
            shingles(text) & other_runs
            or shingles(text, OWN_REPLY_SHINGLE_WORDS) & own_runs
            or _numbers(text) & other_numbers
        ):
            reasons.append("repeats details from another conversation")

    allowed_private = {value for _, value in find_private_data(allowed_text)}
    leaked = sorted({kind for kind, value in find_private_data(text) if value not in allowed_private})
    if leaked:
        reasons.append("shares private data (" + ", ".join(leaked) + ")")
    return tuple(reasons)


# ---------------------------------------------------------------------------
# Tenant isolation
# ---------------------------------------------------------------------------
class ScopeViolation(RuntimeError):
    """A retrieved point belongs to another user or persona."""


def verify_scope(points: Sequence[Any], scope: Any) -> list[Any]:
    """Return *points* unchanged if all belong to *scope*; raise :class:`ScopeViolation` otherwise.

    *scope* is a :class:`~kifi_knwolegde_pipeline.vector_db.TenantScope`.
    The store already filters by tenant; this is the second, independent check
    right before the data enters a prompt.
    """
    for point in points:
        payload = point.get("payload") if isinstance(point, dict) else getattr(point, "payload", None)
        if not scope.contains(payload):
            raise ScopeViolation(f"retrieved point {getattr(point, 'id', '?')} is outside the request scope")
    return list(points)
