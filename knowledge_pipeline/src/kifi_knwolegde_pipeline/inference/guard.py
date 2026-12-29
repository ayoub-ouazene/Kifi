"""Check a generated reply against the prompt it came from.

The prompt asks for the right script, Darija rather than MSA, and no banned
phrases; models do not always comply. :func:`check_reply` makes those
checks mechanical so the RAG server can regenerate (or escalate) instead of
sending a reply that breaks the persona's rules. Free-text negative rules
that cannot be checked mechanically are still enforced by the prompt only.

:func:`check_against` also runs the disclosure check
(:func:`~kifi_knwolegde_pipeline.inference.security.check_disclosure`): no
system instructions, nothing from the persona's other conversations, no
private data the contact did not write first.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from kifi_knwolegde_pipeline.inference.darija import (
    Script,
    find_msa_markers,
    letter_counts,
)
from kifi_knwolegde_pipeline.inference.prompt import AssembledPrompt
from kifi_knwolegde_pipeline.inference.security import check_disclosure
from pydantic import BaseModel, ConfigDict

# Labels the model sometimes prefixes despite the instructions.
_LABEL = re.compile(r"^\s*(?:reply|response|persona|answer|assistant)\s*(?:\(reply\))?\s*:\s*", re.IGNORECASE)

# Assistant / AI giveaways ("ZERO AI TRAITS" in llm_twin's prompt), in the
# languages Kifi personas text in. A persona is a person, never a bot.
_AI_TRAITS = re.compile(
    r"\b(?:as an ai|i am an ai|i'm an ai|i'm a bot|language model|how can i (?:help|assist)|"
    r"en tant qu['’]ia|je suis une ia|je suis un (?:robot|assistant)|assistant virtuel|"
    r"comment puis-je vous aider)\b"
    r"|ذكاء اصطناعي|نموذج لغوي|مساعد افتراضي|كيف يمكنني مساعدتك",
    re.IGNORECASE,
)


class ReplyCheck(BaseModel):
    """Result of checking one generated reply."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    wrong_script: bool = False
    msa_markers: tuple[str, ...] = ()
    banned_phrases: tuple[str, ...] = ()
    ai_traits: tuple[str, ...] = ()
    disclosure: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()

    @property
    def leaks(self) -> bool:
        """True if the reply would disclose something confidential."""
        return bool(self.disclosure)


def clean_reply(reply: str) -> str:
    """Strip a leading label and surrounding quotes the model may add."""
    text = _LABEL.sub("", reply.strip())
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'«“":
        text = text[1:-1].strip()
    return text.strip("«»“”").strip()


def check_reply(reply: str, *, script: Script, banned: Sequence[str] = ()) -> ReplyCheck:
    """Check script, MSA fallback, banned phrases (whole-phrase, any case) and AI giveaways."""
    arabic, latin = letter_counts(reply)
    wrong_script = (arabic + latin) > 0 and (
        (script is Script.arabizi and arabic > 0) or (script is Script.arabic and latin > arabic)
    )
    msa = tuple(find_msa_markers(reply))
    lowered = reply.lower()
    hit = tuple(p for p in banned if re.search(rf"(?<!\w){re.escape(p.lower())}(?!\w)", lowered))
    ai = tuple(dict.fromkeys(m.group(0).lower() for m in _AI_TRAITS.finditer(reply)))

    reasons = []
    if wrong_script:
        reasons.append(f"not written in {script.value}")
    if msa:
        reasons.append("uses MSA instead of Darija: " + ", ".join(msa))
    if hit:
        reasons.append("uses banned phrase(s): " + ", ".join(hit))
    if ai:
        reasons.append("sounds like an AI assistant: " + ", ".join(ai))
    return ReplyCheck(
        ok=not reasons,
        wrong_script=wrong_script,
        msa_markers=msa,
        banned_phrases=hit,
        ai_traits=ai,
        reasons=tuple(reasons),
    )


def check_against(prompt: AssembledPrompt, reply: str) -> ReplyCheck:
    """Run :func:`check_reply` with the prompt's script and banned phrases, plus the disclosure check."""
    text = clean_reply(reply)
    check = check_reply(text, script=prompt.script, banned=prompt.banned_phrases)
    disclosure = check_disclosure(
        text,
        confidential=prompt.confidential,
        other_conversations=prompt.other_conversations,
        own_past_replies=prompt.own_past_replies,
        allowed=prompt.conversation,
        canary=prompt.canary,
    )
    if not disclosure:
        return check
    return check.model_copy(
        update={"ok": False, "disclosure": disclosure, "reasons": (*check.reasons, *disclosure)}
    )
