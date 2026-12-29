"""Split kept group messages into token-bounded chunks, preferring quiet gaps.

The same idea as llm_twin's ``chunk.py``: use the timeline (gaps between
messages) to find natural boundaries. Here the goal is different. The
digest's map step reads one chunk per LLM call, so no prompt ever holds the
full history.

* A chunk never exceeds ``max_tokens`` (estimated).
* A new chunk starts at a gap longer than ``gap_minutes`` once the current
  chunk is at least ``min_fill`` full, so conversations stay together.
* Each chunk carries the last few messages of the previous chunk as
  read-only context, so a reply like "ok 18h" still makes sense.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from kifi_knwolegde_pipeline.inference.digest.noise import GroupMessage
from pydantic import BaseModel, ConfigDict

MAX_CHUNK_TOKENS = 1200
GAP_MINUTES = 90
MIN_FILL = 0.5
CONTEXT_MESSAGES = 2


def estimate_tokens(text: str) -> int:
    """Return a cheap, conservative token estimate (~3 characters per token for mixed Darija/French/Arabic)."""
    return math.ceil(len(text) / 3) + 1


def format_message(message: GroupMessage) -> str:
    """Return the line the LLM sees: ``[id] HH:MM sender: text``."""
    clock = f" {message.timestamp:%a %H:%M}" if message.timestamp else ""
    return f"[{message.id}]{clock} {message.sender}: {message.text}"


class Chunk(BaseModel):
    """A slice of the chat for one map call."""

    model_config = ConfigDict(frozen=True)

    index: int
    messages: list[GroupMessage]
    context: list[GroupMessage] = []

    @property
    def ids(self) -> set[int]:
        """Message ids this chunk may cite (context messages excluded)."""
        return {m.id for m in self.messages}

    @property
    def tokens(self) -> int:
        """Estimated tokens of the chunk's lines, context included."""
        return sum(estimate_tokens(format_message(m)) for m in [*self.context, *self.messages])


def chunk_messages(
    messages: Sequence[GroupMessage],
    *,
    max_tokens: int = MAX_CHUNK_TOKENS,
    gap_minutes: float = GAP_MINUTES,
    min_fill: float = MIN_FILL,
    context_messages: int = CONTEXT_MESSAGES,
) -> list[Chunk]:
    """Group *messages* (oldest first) into chunks of at most *max_tokens*.

    Every message lands in exactly one chunk, in order.
    """
    if max_tokens < 50:
        raise ValueError("max_tokens must be at least 50")
    groups: list[list[GroupMessage]] = []
    current: list[GroupMessage] = []
    used = 0
    for message in messages:
        cost = estimate_tokens(format_message(message))
        quiet_gap = (
            current
            and message.timestamp is not None
            and current[-1].timestamp is not None
            and (message.timestamp - current[-1].timestamp).total_seconds() / 60 > gap_minutes
        )
        if current and (used + cost > max_tokens or (quiet_gap and used >= min_fill * max_tokens)):
            groups.append(current)
            current, used = [], 0
        current.append(message)
        used += cost
    if current:
        groups.append(current)
    return [
        Chunk(index=i, messages=group, context=groups[i - 1][-context_messages:] if i and context_messages else [])
        for i, group in enumerate(groups)
    ]
