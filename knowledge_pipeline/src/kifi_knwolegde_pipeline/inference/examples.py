"""Retrieved anchor/reply chunks -> few-shot style examples.

Same idea as llm_twin's ``Prompt_Builder``: the closest past exchanges show
the model how the persona writes. Kifi chunks store the owner's reply on its
own (``reply_text``), so each example is shown as context -> contact's
message -> the persona's actual reply, which is the part the model imitates.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from kifi_knwolegde_pipeline.inference.darija import (
    Script,
    detect_script,
    find_msa_markers,
    normalize_arabic,
)
from kifi_knwolegde_pipeline.vector_db.schema import PayloadField
from pydantic import BaseModel, ConfigDict, Field


class ExampleTurn(BaseModel):
    """One context message around an example (from the persona or the contact)."""

    model_config = ConfigDict(frozen=True)

    from_persona: bool
    text: str


class StyleExample(BaseModel):
    """A past exchange: what the contact wrote and how the persona replied."""

    model_config = ConfigDict(frozen=True)

    score: float
    anchor_text: str
    reply_text: str
    context_before: tuple[ExampleTurn, ...] = Field(default_factory=tuple)
    context_after: tuple[ExampleTurn, ...] = Field(default_factory=tuple)

    @property
    def reply_script(self) -> Script | None:
        """Script the persona's reply is written in."""
        return detect_script(self.reply_text)

    def all_persona_text(self) -> list[str]:
        """Everything the persona wrote in this example (reply + its context turns)."""
        return [self.reply_text] + [t.text for t in (*self.context_before, *self.context_after) if t.from_persona]

    @classmethod
    def from_point(cls, point: Any) -> StyleExample | None:
        """From a Qdrant ``ScoredPoint`` (or ``{"score", "payload"}`` dict); ``None`` if unusable."""
        if isinstance(point, Mapping):
            payload, score = point.get("payload") or {}, point.get("score", 0.0)
        else:
            payload, score = getattr(point, "payload", None) or {}, getattr(point, "score", 0.0)
        anchor = str(payload.get(PayloadField.ANCHOR_TEXT) or "").strip()
        reply = str(payload.get(PayloadField.REPLY_TEXT) or "").strip()
        if not anchor or not reply:
            return None
        contact = payload.get(PayloadField.ANCHOR_SENDER)

        def turns(raw) -> tuple[ExampleTurn, ...]:
            out = []
            for m in raw or []:
                text = str((m or {}).get("content") or "").strip()
                if text:
                    out.append(ExampleTurn(from_persona=(m.get("sender_name") != contact), text=text))
            return tuple(out)

        return cls(
            score=float(score or 0.0),
            anchor_text=anchor,
            reply_text=reply,
            context_before=turns(payload.get(PayloadField.CONTEXT_BEFORE)),
            context_after=turns(payload.get(PayloadField.CONTEXT_AFTER)),
        )


def _contains_phrase(text: str, phrase: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text.lower()) is not None


def select_examples(
    points: Iterable[Any],
    *,
    script: Script,
    banned: Sequence[str] = (),
    limit: int = 5,
    min_score: float = 0.0,
) -> list[StyleExample]:
    """Pick the few-shot examples for one reply.

    * drop points without anchor/reply, below ``min_score``, or duplicates
      (same anchor + reply);
    * drop examples whose *reply* uses a banned phrase or MSA: showing them
      would teach the model exactly what the rules forbid;
    * rank replies already in the requested script first (they show the
      persona's spelling in that script), then by similarity.
    """
    seen: set[tuple[str, str]] = set()
    kept: list[StyleExample] = []
    for point in points:
        ex = StyleExample.from_point(point)
        if ex is None or ex.score < min_score:
            continue
        key = (ex.anchor_text.lower(), ex.reply_text.lower())
        if key in seen:
            continue
        seen.add(key)
        if any(_contains_phrase(ex.reply_text, p) for p in banned):
            continue
        if find_msa_markers(ex.reply_text):
            continue
        kept.append(ex)
    kept.sort(key=lambda e: (e.reply_script is not script, -e.score))
    return kept[:limit]


_PLACEHOLDER = re.compile(r"\[[A-Z]+\]")  # [EMAIL], [PHONE]... from the cleaning step
_TOKEN = re.compile(r"[\w']+", re.UNICODE)
_STOPWORDS = {
    # Very common function words: they say nothing about personal style.
    "the", "and", "you", "for", "les", "des", "est", "pas", "que", "qui", "une", "dans", "pour",
    "ana", "nta", "nti", "howa", "hiya", "fi", "ila", "wla", "w", "ya",
    "انا", "نتا", "نتي", "هو", "هي", "في", "على", "من", "ما", "لا", "و", "يا",
}  # fmt: skip


def extract_vocabulary(examples: Sequence[StyleExample], *, script: Script, limit: int = 15) -> list[str]:
    """Words the persona itself uses in the examples, in the reply script.

    Ranked by how many examples use the word, then by frequency, so the
    persona's habitual words and spellings ("bezzaf", "khouya", "wesh") win
    over one-offs. Only words written in *script* are kept, so the list never
    pulls the model towards the other script.
    """
    # Words are grouped by a normalised key (case, Arabic diacritics/alef forms)
    # but shown as the persona first wrote them, so spelling is preserved.
    doc_freq: Counter[str] = Counter()
    freq: Counter[str] = Counter()
    shown: dict[str, str] = {}
    for ex in examples:
        keys = []
        for text in ex.all_persona_text():
            text = _PLACEHOLDER.sub(" ", text)
            for raw in _TOKEN.findall(text):
                key = normalize_arabic(raw) if script is Script.arabic else raw.lower()
                if len(key) < 3 or key.isdigit() or key in _STOPWORDS:
                    continue
                if detect_script(key) is not script or find_msa_markers(key):
                    continue
                keys.append(key)
                shown.setdefault(key, raw if script is Script.arabic else raw.lower())
        for key in keys:
            freq[key] += 1
        for key in set(keys):
            doc_freq[key] += 1
    order = {key: i for i, key in enumerate(shown)}
    ranked = sorted(freq, key=lambda k: (-doc_freq[k], -freq[k], order[k]))
    return [shown[k] for k in ranked[:limit]]
