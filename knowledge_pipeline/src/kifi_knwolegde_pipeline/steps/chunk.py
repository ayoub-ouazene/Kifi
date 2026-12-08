"""``chunk_messages``: cleaned conversations -> tenant-tagged anchor/reply chunks.

Adapted from the llm_twin reference's temporal capsule chunker. Input is the
output of ``clean_messages``: ``MessagesDocument`` objects whose ``messages``
are dicts with ``sender_name``, ``timestamp_ms``, ``content`` and
``participant_name`` (bursts already merged, PII already redacted).

Rules (timestamps in epoch ms):

1. **Anchor**: a message *not* from the owner, immediately followed by an owner
   message (the reply) sent within ``REPLY_MAX_MINUTES``.
2. **Monologue filter**: drop the anchor if more than ``MONOLOGUE_MAX_PRECEDING``
   messages from the same sender precede it in an unbroken run spanning at most
   ``MONOLOGUE_MAX_HOURS`` (the reply then answers the burst, not the anchor).
3. **Context**: up to ``CONTEXT_SIZE`` messages before / after the anchor, each
   within ``CONTEXT_MAX_MINUTES`` of it (the reply itself is not repeated).
"""

from __future__ import annotations

from typing import Annotated

from llm_twin.domain.documents import MessagesDocument
from loguru import logger
from zenml import get_step_context, step

from kifi_knwolegde_pipeline.domain.chunks import ContextMessage, MessageChunk, SourcePlatform, Tenant
from kifi_knwolegde_pipeline.vector_db.schema import chunk_point_id

REPLY_MAX_MINUTES = 45
CONTEXT_MAX_MINUTES = 45
CONTEXT_SIZE = 2
MONOLOGUE_MAX_PRECEDING = 3
MONOLOGUE_MAX_HOURS = 1

_MINUTE_MS = 60_000


def _normalise(raw_messages: list[dict]) -> list[ContextMessage]:
    out = []
    for msg in raw_messages:
        ts = msg.get("timestamp_ms")
        content = msg.get("content")
        sender = msg.get("sender_name")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not content or not sender:
            continue
        out.append(ContextMessage(sender_name=str(sender), content=str(content), timestamp_ms=int(ts)))
    out.sort(key=lambda m: m.timestamp_ms)
    return out


def _is_monologue(messages: list[ContextMessage], idx: int) -> bool:
    sender = messages[idx].sender_name
    start = idx
    while start > 0 and messages[start - 1].sender_name == sender:
        start -= 1
    preceding = idx - start
    if preceding <= MONOLOGUE_MAX_PRECEDING:
        return False
    elapsed_ms = messages[idx].timestamp_ms - messages[start].timestamp_ms
    return elapsed_ms <= MONOLOGUE_MAX_HOURS * 60 * _MINUTE_MS


def _context(messages: list[ContextMessage], anchor_idx: int) -> tuple[list[ContextMessage], list[ContextMessage]]:
    anchor_ts = messages[anchor_idx].timestamp_ms
    max_gap = CONTEXT_MAX_MINUTES * _MINUTE_MS

    before: list[ContextMessage] = []
    i = anchor_idx - 1
    while i >= 0 and len(before) < CONTEXT_SIZE and anchor_ts - messages[i].timestamp_ms <= max_gap:
        before.insert(0, messages[i])
        i -= 1

    after: list[ContextMessage] = []
    i = anchor_idx + 2  # anchor_idx + 1 is the reply, stored on its own
    while i < len(messages) and len(after) < CONTEXT_SIZE and messages[i].timestamp_ms - anchor_ts <= max_gap:
        after.append(messages[i])
        i += 1
    return before, after


def extract_chunks(
    messages: list[ContextMessage],
    *,
    owner_name: str,
    tenant: Tenant,
    document_id: str,
    participant_name: str,
) -> list[MessageChunk]:
    chunks: list[MessageChunk] = []
    for i in range(len(messages) - 1):
        anchor, reply = messages[i], messages[i + 1]
        if anchor.sender_name == owner_name or reply.sender_name != owner_name:
            continue
        if reply.timestamp_ms - anchor.timestamp_ms > REPLY_MAX_MINUTES * _MINUTE_MS:
            continue
        if _is_monologue(messages, i):
            continue
        before, after = _context(messages, i)
        chunks.append(
            MessageChunk(
                chunk_id=chunk_point_id(tenant, participant_name, anchor.sender_name, anchor.timestamp_ms),
                tenant=tenant,
                document_id=document_id,
                participant_name=participant_name,
                anchor_sender=anchor.sender_name,
                anchor_text=anchor.content,
                anchor_timestamp_ms=anchor.timestamp_ms,
                reply_text=reply.content,
                reply_timestamp_ms=reply.timestamp_ms,
                context_before=before,
                context_after=after,
            )
        )
    return chunks


@step
def chunk_messages(
    cleaned_messages: list[MessagesDocument],
    owner_name: str,
    user_id: str,
    persona_id: str,
    source_platform: str,
) -> Annotated[list[MessageChunk], "message_chunks"]:
    tenant = Tenant(user_id=user_id, persona_id=persona_id, source_platform=SourcePlatform(source_platform))
    if not owner_name or not owner_name.strip():
        raise ValueError("owner_name is required to tell the owner's replies apart")

    by_id: dict[str, MessageChunk] = {}
    for doc in cleaned_messages:
        doc_user = getattr(doc, "user_id", None)
        if doc_user is not None and str(doc_user) != tenant.user_id:
            raise ValueError(
                f"MessagesDocument {doc.id} belongs to user {doc_user}, not {tenant.user_id}; "
                "refusing to mix tenants in one ingestion run"
            )
        messages = _normalise(doc.messages)
        doc_chunks = extract_chunks(
            messages,
            owner_name=owner_name,
            tenant=tenant,
            document_id=str(doc.id),
            participant_name=str(doc.participant_name),
        )
        if messages and not any(m.sender_name == owner_name for m in messages):
            logger.warning(f"MessagesDocument {doc.id}: owner {owner_name!r} never speaks, no chunks")
        logger.info(f"MessagesDocument {doc.id}: {len(doc_chunks)} chunk(s) from {len(messages)} message(s)")
        for chunk in doc_chunks:  # same anchor in two exports -> keep one point
            by_id[chunk.chunk_id] = chunk

    chunks = list(by_id.values())
    try:
        get_step_context().add_output_metadata(
            output_name="message_chunks",
            metadata={"num_input_documents": len(cleaned_messages), "num_chunks": len(chunks)},
        )
    except Exception as e:
        logger.warning(f"Failed to add step metadata: {e}")
    return chunks
