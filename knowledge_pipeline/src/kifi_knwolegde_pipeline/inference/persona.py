"""Who is replying, and in which script.

Kifi serves many users, so nothing here is specific to one person: the persona
name, its rules and its script come from the backend (``Persona`` and
``BehavioralRule`` rows), and the request can override the script.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from kifi_knwolegde_pipeline.inference.darija import Script, detect_script
from pydantic import BaseModel, ConfigDict, Field, field_validator

# BehavioralRuleType values in backend/db/models.py
NEGATIVE_CONSTRAINT = "negative_constraint"
HARDCODED_RULE = "hardcoded_rule"

# Phrases quoted inside a rule ("never say 'wallah'") are treated as banned
# phrases that can be checked mechanically, on top of the rule text itself.
_QUOTED = re.compile(r"[\"“”«»]([^\"“”«»]{2,60})[\"“”«»]|(?<![\w])'([^']{2,60})'(?![\w])")

# Accepted spellings for the requested script (request metadata or persona setting).
_SCRIPT_ALIASES = {
    "arabizi": Script.arabizi,
    "latin": Script.arabizi,
    "franco": Script.arabizi,
    "arabic": Script.arabic,
    "arabic_script": Script.arabic,
    "arab": Script.arabic,
    "ar": Script.arabic,
}


def parse_script(value: Any) -> Script | None:
    """``"arabizi"``/``"latin"`` -> arabizi, ``"arabic"``/``"ar"`` -> arabic, else ``None``."""
    if isinstance(value, Script):
        return value
    if not isinstance(value, str):
        return None
    return _SCRIPT_ALIASES.get(value.strip().lower().replace("-", "_").replace(" ", "_"))


def banned_phrases(rules: Iterable[str]) -> list[str]:
    """Quoted phrases inside negative rules, lower-cased and deduplicated."""
    seen: dict[str, None] = {}
    for rule in rules:
        for match in _QUOTED.finditer(rule):
            phrase = (match.group(1) or match.group(2) or "").strip().lower()
            if phrase:
                seen.setdefault(phrase, None)
    return list(seen)


class PersonaProfile(BaseModel):
    """What the prompt needs to know about the persona."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str | None = None
    script: Script | None = None  # persona default; the request may override it
    style_rules: tuple[str, ...] = Field(default_factory=tuple)  # hardcoded_rule
    negative_rules: tuple[str, ...] = Field(default_factory=tuple)  # negative_constraint

    @field_validator("name")
    @classmethod
    def _name_non_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("persona name must not be empty")
        return value

    @property
    def banned_phrases(self) -> list[str]:
        """Quoted phrases from the negative rules, checkable in examples and replies."""
        return banned_phrases(self.negative_rules)

    @classmethod
    def from_backend(
        cls,
        *,
        name: str,
        description: str | None = None,
        rules: Sequence[Mapping[str, Any] | Any] = (),
        script: Any = None,
    ) -> PersonaProfile:
        """Build a profile from ``BehavioralRule`` rows (ORM objects or dicts).

        Inactive rules are dropped; the rest are ordered by ``priority`` (lower
        first, as the backend documents).
        """

        def get(rule, key, default=None):
            return rule.get(key, default) if isinstance(rule, Mapping) else getattr(rule, key, default)

        active = [r for r in rules if get(r, "is_active", True) and str(get(r, "content", "")).strip()]
        active.sort(key=lambda r: get(r, "priority", 0) or 0)

        def kind(rule) -> str:
            value = get(rule, "rule_type", NEGATIVE_CONSTRAINT)
            return getattr(value, "value", value)

        return cls(
            name=name,
            description=(description or "").strip() or None,
            script=parse_script(script),
            style_rules=tuple(str(get(r, "content")).strip() for r in active if kind(r) == HARDCODED_RULE),
            negative_rules=tuple(str(get(r, "content")).strip() for r in active if kind(r) == NEGATIVE_CONSTRAINT),
        )


def resolve_script(
    *,
    requested: Any = None,
    persona: PersonaProfile | None = None,
    example_replies: Sequence[str] = (),
    incoming: Sequence[str] = (),
) -> tuple[Script, str]:
    """Pick the reply script and say why: ``(script, source)``.

    Order: explicit request > persona setting > what the persona's own past
    replies use > what the contact wrote > Arabizi (the most common way
    Darija is typed in DMs).
    """
    if (script := parse_script(requested)) is not None:
        return script, "request"
    if persona is not None and persona.script is not None:
        return persona.script, "persona"
    votes = Counter(s for s in map(detect_script, example_replies) if s is not None)
    if votes:
        (top, top_n), *rest = votes.most_common()
        if not rest or top_n > rest[0][1]:
            return top, "examples"
    votes = Counter(s for s in map(detect_script, incoming) if s is not None)
    if votes:
        (top, top_n), *rest = votes.most_common()
        if not rest or top_n > rest[0][1]:
            return top, "incoming"
    return Script.arabizi, "default"
