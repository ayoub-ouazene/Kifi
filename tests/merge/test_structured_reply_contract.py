"""Contract: the pipeline's structured replies and verification reports, read by the backend.

* ``to_stream_events()`` frames are valid ``rag_bridge`` events, and the
  backend's real ``generate_agent_reply()`` turns them into a
  ``GenerateReplyResponse`` with the same bubbles, confidence and escalation.
* A pipeline ``VerificationReport`` is accepted by the backend's
  ``AgentVerificationResult``, and only a passing one makes the persona ready.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from app.schemas.agents import GenerateReplyRequest
from app.schemas.verification import AgentVerificationResult
from app.services.developer_inference import generate_agent_reply
from app.services.persona_readiness import apply_verification
from db.models import PersonaStatus
from kifi_knwolegde_pipeline.inference import (
    StructuredReply,
    VerificationReport,
    to_stream_events,
)
from rag_bridge.schemas import STREAM_EVENT_ADAPTER


class FakeBridge:
    """Streams the pipeline's frames for whatever request it receives."""

    def __init__(self, reply: StructuredReply):
        self.reply = reply
        self.requests = []

    async def stream_inference(self, req, timeout=None):
        self.requests.append(req)
        for frame in to_stream_events(self.reply, req.request_id):
            yield STREAM_EVENT_ADAPTER.validate_python(frame)  # what the real bridge does


PERSONA = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())


@pytest.mark.parametrize(
    "reply",
    [
        StructuredReply(messages_to_send=["wesh khouya", "labas?"], confidence_score=0.82, tokens_used=57),
        StructuredReply(messages_to_send=["واش راك خويا"], confidence_score=0.61, tokens_used=12),
    ],
)
async def test_reply_reaches_the_api_unchanged(reply):
    bridge = FakeBridge(reply)
    response = await generate_agent_reply(
        persona=PERSONA, payload=GenerateReplyRequest(message="salam"), bridge=bridge, timeout=5
    )
    assert response.messages_to_send == reply.messages_to_send
    assert isinstance(response.messages_to_send, list) and all(isinstance(m, str) for m in response.messages_to_send)
    assert response.confidence_score == reply.confidence_score
    assert response.escalated is False and response.escalation_reason is None
    assert response.tokens_used == reply.tokens_used
    assert response.request_id == bridge.requests[0].request_id


async def test_escalation_reaches_the_api_unchanged():
    reply = StructuredReply(confidence_score=0.21, escalate=True, escalation_reason="model handed over: asks for money")
    response = await generate_agent_reply(
        persona=PERSONA, payload=GenerateReplyRequest(message="sallefni 5000"), bridge=FakeBridge(reply), timeout=5
    )
    assert response.escalated is True
    assert response.escalation_reason == "model handed over: asks for money"
    assert response.confidence_score == 0.21
    assert response.messages_to_send == []


def _report(passed: bool) -> VerificationReport:
    return VerificationReport(
        persona_name="Sami",
        passed=passed,
        status="ready" if passed else "failed",
        indexed_examples=40,
        answer_ratio=1.0 if passed else 0.5,
        failures=[] if passed else ["style-arabic-greeting: uses MSA instead of Darija: ماذا"],
        probes=[],
    )


@pytest.mark.parametrize(("passed", "expected"), [(True, PersonaStatus.ready), (False, PersonaStatus.failed)])
async def test_pipeline_report_drives_persona_status(session_factory, make_persona, passed, expected):
    user_id, persona_id = await make_persona()
    result = AgentVerificationResult.model_validate(_report(passed).model_dump(mode="json"))
    async with session_factory() as session:
        persona = await apply_verification(session, user_id=user_id, persona_id=persona_id, result=result)
    assert persona.status is expected
