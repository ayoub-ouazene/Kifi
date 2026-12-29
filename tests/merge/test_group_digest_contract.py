"""Contract: a 240-message group chat, sent through the backend in ``mode="summarize"``.

The backend's real ``generate_agent_reply()`` debounces the turns (joining a
sender's burst with newlines) and builds the ``InferenceRequest``. A fake bridge
runs the pipeline's ``summarize_group_chat()`` on exactly that request and
streams ``digest_to_stream_events()`` back through ``rag_bridge`` validation.
The API response must carry the 3–5 bullet digest, with every key item kept.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.schemas.agents import GenerateReplyRequest, IncomingMessageTurn
from app.services.developer_inference import generate_agent_reply
from kifi_knwolegde_pipeline.inference.digest import (
    digest_to_stream_events,
    prepare_messages,
    summarize_group_chat,
)
from kifi_knwolegde_pipeline.testing.group_chat_fixture import (
    KEY_ITEMS,
    FakeGroupLLM,
    build_group_chat,
)
from rag_bridge.schemas import STREAM_EVENT_ADAPTER

PERSONA = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())


class DigestBridge:
    """Plays the RAG server: summarises the request it receives."""

    def __init__(self):
        self.requests = []
        self.digests = []

    async def stream_inference(self, req, timeout=None):
        self.requests.append(req)
        digest = await summarize_group_chat(req.conversation_history, FakeGroupLLM(), max_chunk_tokens=500)
        self.digests.append(digest)
        for frame in digest_to_stream_events(digest, req.request_id):
            yield STREAM_EVENT_ADAPTER.validate_python(frame)


async def test_group_chat_digest_through_the_backend():
    history, _ = build_group_chat()
    payload = GenerateReplyRequest(
        messages=[IncomingMessageTurn(sender=t["sender"], text=t["text"], timestamp=t["timestamp"]) for t in history],
        mode="summarize",
        contact_id="group:L3-Info-G2",
    )
    bridge = DigestBridge()
    response = await generate_agent_reply(persona=PERSONA, payload=payload, bridge=bridge, timeout=10)

    request, digest = bridge.requests[0], bridge.digests[0]
    assert request.mode == "summarize"
    assert len(request.conversation_history) < len(history)  # the backend debounced bursts

    assert 3 <= len(response.messages_to_send) <= 5
    assert response.messages_to_send == [f"• {b}" for b in digest.bullets]
    assert response.escalated is False and response.confidence_score is None
    assert response.tokens_used == digest.stats.tokens_used

    kept = {m.text: m.id for m in prepare_messages(request.conversation_history).kept}
    key_ids = {kept[text] for _, _, text in KEY_ITEMS.values()}
    assert len(key_ids) == len(KEY_ITEMS)  # every key line survived debounce and filtering
    assert key_ids <= {i for ids in digest.bullet_sources for i in ids}
    assert digest.stats.messages_total >= 200 and digest.stats.chunks >= 3
