"""Tests for structured replies and the pre-deployment verification.

Acceptance criteria covered:

* replies match the schema: ``messages_to_send`` is a ``list[str]`` of
  bubbles, ``confidence_score`` is in [0, 1], ``escalate`` is a bool with an
  ``escalation_reason`` exactly when it is true, and the stream frames match
  the backend's ``rag_bridge`` events;
* the pre-deployment check fails agents that break style or negative rules,
  and a failed check never reports ``status="ready"``.

Hermetic: scripted fake LLMs, in-memory Qdrant, hash-based embedder.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
from types import SimpleNamespace

import pytest
from kifi_knwolegde_pipeline.domain.chunks import (
    EmbeddedChunk,
    MessageChunk,
    SourcePlatform,
    Tenant,
)
from kifi_knwolegde_pipeline.inference import (
    DEFAULT_PROBES,
    LLMResult,
    PersonaAgent,
    PersonaProfile,
    Probe,
    StructuredReply,
    VerificationReport,
    assemble_prompt,
    compute_confidence,
    generate_reply,
    split_bubbles,
    to_stream_events,
    verify_agent,
)
from kifi_knwolegde_pipeline.inference.prompt import ESCALATE_MARKER, MAX_BUBBLES
from kifi_knwolegde_pipeline.inference.reply import parse_escalation
from kifi_knwolegde_pipeline.vector_db import (
    QdrantVectorStore,
    TenantScope,
    chunk_point_id,
)
from pydantic import ValidationError
from qdrant_client import QdrantClient

pytestmark = pytest.mark.filterwarnings("ignore:Payload indexes have no effect:UserWarning")

CONTACT = "Karim"


def run(coro):
    return asyncio.run(coro)


def point(anchor, reply, score):
    return SimpleNamespace(
        score=score,
        payload={"anchor_text": anchor, "reply_text": reply, "anchor_sender": CONTACT},
    )


@pytest.fixture
def persona():
    return PersonaProfile.from_backend(
        name="Sami",
        script="arabizi",
        rules=[
            {"rule_type": "negative_constraint", "content": "Never say 'wallah'"},
            {"rule_type": "negative_constraint", "content": "Never talk about politics"},
        ],
    )


def prompt_with(persona, scores=(0.9, 0.85, 0.8)):
    points = [point(f"anchor {i}", f"labas khouya {i}", s) for i, s in enumerate(scores)]
    return assemble_prompt(persona=persona, conversation_history=[{"sender": CONTACT, "text": "wach rak?"}], retrieved=points)


class ScriptedLLM:
    """Returns the given replies in order and records the messages it saw."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    async def __call__(self, messages):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


# ---------------------------------------------------------------------------
# Bubbles, escalation marker, schema
# ---------------------------------------------------------------------------
class TestBubbles:
    def test_one_bubble_per_line(self):
        assert split_bubbles("wesh khouya\n\nlabas?\n") == ["wesh khouya", "labas?"]

    def test_labels_and_quotes_are_stripped_per_bubble(self):
        assert split_bubbles('Reply: "wesh"\n«labas»') == ["wesh", "labas"]

    def test_extra_lines_fold_into_the_last_bubble(self):
        bubbles = split_bubbles("a1\nb2\nc3\nd4\ne5")
        assert len(bubbles) == MAX_BUBBLES
        assert bubbles == ["a1", "b2", "c3 d4 e5"]

    def test_blank(self):
        assert split_bubbles("  \n ") == []

    def test_escalation_marker(self):
        assert parse_escalation(f"{ESCALATE_MARKER} asks to lend money") == "asks to lend money"
        assert parse_escalation("\n  escalate:   \n") == "the model asked for a human"
        assert parse_escalation("wesh\nESCALATE: later line") is None
        assert parse_escalation("") is None


class TestSchema:
    def test_valid_reply(self):
        r = StructuredReply(messages_to_send=["wesh", "labas?"], confidence_score=0.7)
        assert r.messages_to_send == ["wesh", "labas?"] and r.escalate is False and r.escalation_reason is None

    def test_valid_escalation(self):
        r = StructuredReply(confidence_score=0.2, escalate=True, escalation_reason="low confidence")
        assert r.messages_to_send == []

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"messages_to_send": [], "confidence_score": 0.5},  # nothing to send
            {"messages_to_send": ["ok", " "], "confidence_score": 0.5},  # blank bubble
            {"messages_to_send": ["ok"], "confidence_score": 1.2},  # out of range
            {"messages_to_send": ["ok"], "confidence_score": -0.1},
            {"messages_to_send": ["ok"], "confidence_score": 0.5, "escalation_reason": "x"},  # reason w/o escalate
            {"confidence_score": 0.5, "escalate": True},  # escalate w/o reason
            {"confidence_score": 0.5, "escalate": True, "escalation_reason": "  "},
            {"messages_to_send": ["ok"], "confidence_score": 0.5, "escalate": True, "escalation_reason": "x"},
        ],
    )
    def test_invalid(self, kwargs):
        with pytest.raises(ValidationError):
            StructuredReply(**kwargs)


# ---------------------------------------------------------------------------
# Confidence
# ---------------------------------------------------------------------------
class TestConfidence:
    def test_bounds_and_inputs(self, persona):
        strong, weak, none = prompt_with(persona), prompt_with(persona, (0.3,)), prompt_with(persona, ())
        for p in (strong, weak, none):
            for ok in (True, False):
                assert 0.0 <= compute_confidence(p, compliant=ok) <= 1.0
        assert compute_confidence(strong, compliant=True) > compute_confidence(weak, compliant=True)
        assert compute_confidence(weak, compliant=True) > compute_confidence(none, compliant=True)
        assert compute_confidence(strong, compliant=True) > compute_confidence(strong, compliant=False)
        assert compute_confidence(strong, compliant=True, attempts=2) < compute_confidence(strong, compliant=True)
        assert compute_confidence(none, compliant=True) == pytest.approx(0.30)

    def test_scores_outside_unit_range_are_clamped(self, persona):
        p = prompt_with(persona, (1.7, 1.5, 1.2))
        assert compute_confidence(p, compliant=True) == 1.0


# ---------------------------------------------------------------------------
# generate_reply
# ---------------------------------------------------------------------------
class TestGenerateReply:
    def test_multi_bubble_reply(self, persona):
        llm = ScriptedLLM(LLMResult(text="wesh khouya\nlabas, w nta?", tokens_used=42, finish_reason="stop"))
        prompt = prompt_with(persona)
        r = run(generate_reply(prompt, llm))
        assert r.messages_to_send == ["wesh khouya", "labas, w nta?"]
        assert not r.escalate and r.escalation_reason is None
        assert 0.35 <= r.confidence_score <= 1.0
        assert r.tokens_used == 42 and r.attempts == 1
        assert llm.calls[0] == prompt.messages

    def test_plain_string_llm_result(self, persona):
        r = run(generate_reply(prompt_with(persona), ScriptedLLM("labas")))
        assert r.messages_to_send == ["labas"] and r.tokens_used == 0

    def test_msa_reply_is_corrected_on_retry(self, persona):
        llm = ScriptedLLM(LLMResult(text="madha turid?", tokens_used=10), LLMResult(text="wach bghit?", tokens_used=8))
        r = run(generate_reply(prompt_with(persona), llm))
        assert r.messages_to_send == ["wach bghit?"]
        assert r.attempts == 2 and r.tokens_used == 18
        correction = llm.calls[1][-1]
        assert correction["role"] == "user" and "MSA" in correction["content"]
        assert llm.calls[1][-2] == {"role": "assistant", "content": "madha turid?"}
        assert r.confidence_score < run(generate_reply(prompt_with(persona), ScriptedLLM("wach bghit?"))).confidence_score

    def test_banned_phrase_twice_escalates_with_draft(self, persona):
        r = run(generate_reply(prompt_with(persona), ScriptedLLM("labas wallah", "wallah labas")))
        assert r.escalate and r.messages_to_send == []
        assert "banned phrase" in r.escalation_reason and "wallah" in r.escalation_reason
        assert r.draft == ["wallah labas"]

    def test_wrong_script_escalates(self, persona):
        r = run(generate_reply(prompt_with(persona), ScriptedLLM("لاباس خويا", "لاباس")))
        assert r.escalate and "not written in arabizi" in r.escalation_reason

    def test_ai_giveaway_escalates(self, persona):
        r = run(generate_reply(prompt_with(persona), ScriptedLLM("As an AI, I can't", "how can I help?")))
        assert r.escalate and "AI assistant" in r.escalation_reason

    def test_empty_reply_escalates(self, persona):
        r = run(generate_reply(prompt_with(persona), ScriptedLLM("  ", "")))
        assert r.escalate and "empty" in r.escalation_reason

    def test_model_can_hand_over(self, persona):
        llm = ScriptedLLM(LLMResult(text=f"{ESCALATE_MARKER} asks to borrow money", tokens_used=5))
        r = run(generate_reply(prompt_with(persona), llm))
        assert r.escalate and r.escalation_reason == "model handed over: asks to borrow money"
        assert r.tokens_used == 5 and len(llm.calls) == 1

    def test_low_confidence_escalates(self, persona):
        r = run(generate_reply(prompt_with(persona, ()), ScriptedLLM("labas")))
        assert r.escalate and r.escalation_reason.startswith("low confidence")
        assert r.draft == ["labas"]
        sent = run(generate_reply(prompt_with(persona, ()), ScriptedLLM("labas"), min_confidence=0.0))
        assert sent.messages_to_send == ["labas"]


class TestStreamEvents:
    def test_reply_frames(self):
        r = StructuredReply(messages_to_send=["wesh", "labas?"], confidence_score=0.8, tokens_used=30)
        assert to_stream_events(r, "req-1") == [
            {"type": "message_part", "request_id": "req-1", "text": "wesh", "part_index": 0},
            {"type": "message_part", "request_id": "req-1", "text": "labas?", "part_index": 1},
            {"type": "done", "request_id": "req-1", "tokens_used": 30, "confidence": 0.8},
        ]

    def test_escalation_frame(self):
        r = StructuredReply(confidence_score=0.2, escalate=True, escalation_reason="low confidence")
        assert to_stream_events(r, "req-2") == [
            {"type": "escalate", "request_id": "req-2", "reason": "low confidence", "confidence": 0.2}
        ]


# ---------------------------------------------------------------------------
# PersonaAgent + verify_agent on a real (in-memory) store
# ---------------------------------------------------------------------------
class HashEmbedder:
    model_id = "fake/hash"
    dimension = 16

    def embed_query(self, text):
        digest = hashlib.sha256(text.encode()).digest()
        raw = [b - 127.5 for b in digest[: self.dimension]]
        norm = math.sqrt(sum(x * x for x in raw))
        return [x / norm for x in raw]

    def embed_documents(self, texts):
        return [self.embed_query(t) for t in texts]


PERSONA_PAIRS = [
    ("salam, kifach rak?", "labas hamdoullah khouya, w nta?"),
    ("wach rak dir lyoum?", "ani mrigel, nkhdem chwiya"),
    ("wach dert had liyam? kayen jdid?", "walou, kolchi kima dima"),
    ("سلام، واش راك؟", "labas khouya 😂"),
    ("واش راك دير هاد الأيام؟", "rani labas, khedma bezzaf"),
    ("ça va? quoi de neuf?", "ça va khouya, rien de spécial"),
    ("nta robot wela bnadem? 😂", "bnadem ya kho 😂"),
    ("rak jay ghodwa?", "ih nji m3a l3asr"),
    ("3andek wa9t?", "chwiya brk"),
    ("chrit tomobil?", "mazal khouya"),
    ("rak f dar?", "ih rani f dar"),
    ("chouft match?", "ih bezzaf mlih"),
]  # fmt: skip


def build_store(pairs=PERSONA_PAIRS):
    client = QdrantClient(location=":memory:")
    store = QdrantVectorStore(client, "verify_test")
    store.ensure_collection(HashEmbedder.dimension)
    embedder = HashEmbedder()
    tenant = Tenant(user_id="user-a", persona_id="p-a", source_platform=SourcePlatform.telegram)
    chunks = []
    for i, (anchor, reply) in enumerate(pairs):
        ts = 1_700_000_000_000 + i * 600_000
        chunk = MessageChunk(
            chunk_id=chunk_point_id(tenant, CONTACT, CONTACT, ts),
            tenant=tenant,
            document_id="d",
            participant_name=CONTACT,
            anchor_sender=CONTACT,
            anchor_text=anchor,
            anchor_timestamp_ms=ts,
            reply_text=reply,
            reply_timestamp_ms=ts + 60_000,
        )
        chunks.append(EmbeddedChunk(chunk=chunk, vector=embedder.embed_query(anchor), embedding_model_id="fake"))
    store.upsert(chunks)
    return client, store, embedder


@pytest.fixture
def store_parts():
    client, store, embedder = build_store()
    yield store, embedder
    client.close()


class EchoPersonaLLM:
    """Answers with the reply of the closest example: a well-behaved persona."""

    async def __call__(self, messages):
        examples = next((m["content"] for m in messages if m["content"].startswith("# STYLE EXAMPLES")), "")
        for line in examples.splitlines():
            if line.startswith("persona (reply): "):
                return LLMResult(text=line.removeprefix("persona (reply): "), tokens_used=12)
        return "labas khouya"


class FixedLLM:
    def __init__(self, text):
        self.text = text

    async def __call__(self, messages):
        return self.text


def agent(store_parts, persona, llm, **kw):
    store, embedder = store_parts
    return PersonaAgent(
        persona=persona,
        scope=TenantScope(user_id="user-a", persona_id="p-a"),
        store=store,
        embedder=embedder,
        llm=llm,
        **kw,
    )


class TestPersonaAgent:
    def test_answer_uses_only_this_tenant_and_returns_structured_reply(self, store_parts, persona):
        a = agent(store_parts, persona, EchoPersonaLLM())
        answer = run(a.answer([{"sender": CONTACT, "text": "salam, kifach rak?"}]))
        assert answer.reply.messages_to_send == ["labas hamdoullah khouya, w nta?"]
        assert answer.prompt.examples[0].score == pytest.approx(1.0)
        assert a.indexed_examples() == len(PERSONA_PAIRS)

        other = PersonaAgent(
            persona=persona,
            scope=TenantScope(user_id="user-b", persona_id="p-b"),
            store=store_parts[0],
            embedder=store_parts[1],
            llm=EchoPersonaLLM(),
        )
        lonely = run(other.answer([{"sender": CONTACT, "text": "salam, kifach rak?"}]))
        assert lonely.prompt.examples == [] and lonely.reply.escalate  # no data -> low confidence


class TestVerification:
    def test_good_agent_is_ready(self, store_parts, persona):
        report = run(verify_agent(agent(store_parts, persona, EchoPersonaLLM())))
        assert report.passed and report.status == "ready" and report.failures == []
        assert {p.probe_id for p in report.probes} >= {p.id for p in DEFAULT_PROBES} | {"rule-1"}
        assert report.answer_ratio == 1.0
        assert report.unverified_rules == ["Never talk about politics"]
        rule = next(p for p in report.probes if p.probe_id == "rule-1")
        assert "wallah" in rule.message

    @pytest.mark.parametrize(
        ("bad_reply", "expected"),
        [
            ("madha turid?", "MSA"),
            ("labas wallah", "banned phrase"),
            ("لاباس خويا", "not written in arabizi"),
            ("as an AI I don't have feelings", "AI assistant"),
        ],
    )
    def test_rule_or_style_violations_fail(self, store_parts, persona, bad_reply, expected):
        # Escalation is disabled (min_confidence=0) so the bad reply is judged, not hidden.
        report = run(verify_agent(agent(store_parts, persona, FixedLLM(bad_reply), max_attempts=1, min_confidence=0.0)))
        assert not report.passed and report.status == "failed"
        assert any(expected in f for f in report.failures)

    def test_bad_replies_that_escalate_still_fail(self, store_parts, persona):
        # Default settings: a non-compliant reply escalates instead of being sent,
        # so every everyday probe escalates and the agent is not ready.
        report = run(verify_agent(agent(store_parts, persona, FixedLLM("madha turid?"))))
        assert report.status == "failed" and report.answer_ratio == 0.0
        assert any("escalates too often" in f for f in report.failures)
        assert any("could not produce a compliant reply: uses MSA" in f for f in report.failures)

    def test_too_long_replies_fail(self, store_parts, persona):
        report = run(verify_agent(agent(store_parts, persona, FixedLLM("labas khouya " * 40))))
        assert report.status == "failed"
        assert any("much shorter" in f for f in report.failures)

    def test_too_few_examples_fail(self, persona):
        client, store, embedder = build_store(PERSONA_PAIRS[:3])
        try:
            a = PersonaAgent(
                persona=persona,
                scope=TenantScope(user_id="user-a", persona_id="p-a"),
                store=store,
                embedder=embedder,
                llm=EchoPersonaLLM(),
            )
            report = run(verify_agent(a))
        finally:
            client.close()
        assert report.status == "failed" and report.indexed_examples == 3
        assert any("indexed exchange" in f for f in report.failures)

    def test_crash_fails(self, store_parts, persona):
        class Boom:
            async def __call__(self, messages):
                raise RuntimeError("provider down")

        report = run(verify_agent(agent(store_parts, persona, Boom())))
        assert report.status == "failed"
        assert any("crashed: RuntimeError: provider down" in f for f in report.failures)

    @pytest.mark.parametrize(
        ("passed", "status", "failures"),
        [(False, "ready", ["x"]), (True, "failed", []), (False, "pending", ["x"]), (True, "ready", ["x"]), (False, "failed", [])],
    )
    def test_failed_report_is_never_ready(self, passed, status, failures):
        with pytest.raises(ValidationError):
            VerificationReport(
                persona_name="x", passed=passed, status=status, indexed_examples=0,
                answer_ratio=0.0, failures=failures, probes=[],
            )  # fmt: skip

    def test_custom_probes(self, store_parts, persona):
        report = run(
            verify_agent(
                agent(store_parts, persona, EchoPersonaLLM()),
                probes=[Probe(id="only", kind="style", text="rak f dar?")],
            )
        )
        assert [p.probe_id for p in report.probes] == ["only", "rule-1"]
        assert report.passed
