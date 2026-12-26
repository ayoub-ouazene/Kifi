"""Unit tests for the vector-storage stage: settings, Qdrant schema/store,
and the ``chunk_messages`` / ``embed_chunks`` / ``load_to_vector_db`` steps.

Run from ``knowledge_pipeline/``::

    uv run --with pytest pytest src/kifi_knwolegde_pipeline/testing -q

Hermetic by design
------------------
* Qdrant runs **in-process** (``QdrantClient(":memory:")``): no server, no network.
* The embedding model is replaced by :class:`FakeEmbedder` (hash-based vectors),
  so nothing is downloaded and torch/transformers do not need to be installed.
* The step modules import ``zenml`` and ``llm_twin``; like ``test_clean.py``
  they are imported by path with tiny fakes in ``sys.modules`` *only during the
  import* (``sys.modules`` is restored afterwards).
"""

from __future__ import annotations

import hashlib
import importlib.util
import math
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError
from qdrant_client import QdrantClient, models

# Modules without zenml/llm_twin imports are imported normally *before* the
# step modules, so both share the same class objects.
from kifi_knwolegde_pipeline import embeddings, vector_db
from kifi_knwolegde_pipeline import settings as settings_module
from kifi_knwolegde_pipeline.domain.chunks import (
    ContextMessage,
    EmbeddedChunk,
    MessageChunk,
    SourcePlatform,
    Tenant,
)
from kifi_knwolegde_pipeline.settings import DEFAULT_EMBEDDING_MODEL_ID, Settings
from kifi_knwolegde_pipeline.vector_db import (
    PAYLOAD_INDEXES,
    CollectionSchemaMismatch,
    CollectionSpec,
    PayloadField,
    QdrantVectorStore,
    TenantIsolationError,
    TenantScope,
    chunk_point_id,
    to_payload,
)

STEPS_DIR = Path(__file__).resolve().parents[1] / "steps"

# Expected: the in-memory Qdrant ignores payload indexes (a real server builds them).
pytestmark = pytest.mark.filterwarnings("ignore:Payload indexes have no effect:UserWarning")

OWNER = "Moncef"
FRIEND = "Ayoub"
MIN = 60_000
T0 = 1_700_000_000_000

USER_A, USER_B = "user-a", "user-b"
PERSONA_A, PERSONA_B = "persona-a", "persona-b"


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
class FakeMessagesDocument:
    """The surface of ``MessagesDocument`` the chunk step reads."""

    def __init__(self, *, id, participant_name, messages, user_id=None):
        self.id = id
        self.participant_name = participant_name
        self.messages = messages
        if user_id is not None:
            self.user_id = user_id


class FakeEmbedder:
    """Deterministic unit vectors from a hash of the text (same text -> same vector)."""

    def __init__(self, dimension: int = 8, model_id: str = "fake/model"):
        self.model_id = model_id
        self._dimension = dimension
        self.calls: list[list[str]] = []

    @property
    def dimension(self) -> int:
        return self._dimension

    def _vec(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode()).digest()
        raw = [b - 127.5 for b in digest[: self._dimension]]
        norm = math.sqrt(sum(x * x for x in raw))
        return [x / norm for x in raw]

    def embed_documents(self, texts):
        self.calls.append(list(texts))
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


def _load_step(name: str) -> types.ModuleType:
    loguru = types.ModuleType("loguru")
    loguru.logger = MagicMock(name="logger")

    zenml = types.ModuleType("zenml")
    zenml.step = lambda fn=None, **_kw: (lambda f: f) if fn is None else fn

    def get_step_context():
        raise RuntimeError("get_step_context() can only be called inside a step.")

    zenml.get_step_context = get_step_context

    llm_twin = types.ModuleType("llm_twin")
    domain = types.ModuleType("llm_twin.domain")
    documents = types.ModuleType("llm_twin.domain.documents")
    documents.MessagesDocument = FakeMessagesDocument
    llm_twin.domain, domain.documents = domain, documents

    fakes = {
        "loguru": loguru,
        "zenml": zenml,
        "llm_twin": llm_twin,
        "llm_twin.domain": domain,
        "llm_twin.domain.documents": documents,
    }
    spec = importlib.util.spec_from_file_location(f"_kifi_test_step_{name}", STEPS_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, fakes):
        spec.loader.exec_module(module)
    return module


chunk_step = _load_step("chunk")
embed_step = _load_step("embed")
load_step = _load_step("load")


# ---------------------------------------------------------------------------
# Builders / fixtures
# ---------------------------------------------------------------------------
def tenant(user=USER_A, persona=PERSONA_A, platform=SourcePlatform.instagram) -> Tenant:
    return Tenant(user_id=user, persona_id=persona, source_platform=platform)


def msg(sender, minute, content):
    return {"sender_name": sender, "timestamp_ms": T0 + minute * MIN, "content": content, "participant_name": FRIEND}


def make_chunk(t: Tenant | None = None, anchor="salam, wach rak?", reply="labas hamdoullah", minute=0) -> MessageChunk:
    t = t or tenant()
    ts = T0 + minute * MIN
    return MessageChunk(
        chunk_id=chunk_point_id(t, FRIEND, FRIEND, ts),
        tenant=t,
        document_id="doc-1",
        participant_name=FRIEND,
        anchor_sender=FRIEND,
        anchor_text=anchor,
        anchor_timestamp_ms=ts,
        reply_text=reply,
        reply_timestamp_ms=ts + MIN,
    )


def embed(chunks, embedder=None) -> list[EmbeddedChunk]:
    embedder = embedder or FakeEmbedder()
    return [
        EmbeddedChunk(chunk=c, vector=embedder.embed_query(c.anchor_text), embedding_model_id=embedder.model_id)
        for c in chunks
    ]


def run_chunk(docs, *, owner=OWNER, user=USER_A, persona=PERSONA_A, platform="instagram"):
    return chunk_step.chunk_messages(docs, owner, user, persona, platform)


@pytest.fixture
def client():
    c = QdrantClient(location=":memory:")
    yield c
    c.close()


@pytest.fixture
def store(client):
    s = QdrantVectorStore(client, "test_chunks")
    s.ensure_collection(vector_size=8)
    return s


@pytest.fixture
def fake_embedder(monkeypatch):
    embedder = FakeEmbedder()
    monkeypatch.setattr(embeddings, "get_embedder", lambda settings=None: embedder)
    return embedder


@pytest.fixture
def patched_store(monkeypatch, store):
    monkeypatch.setattr(vector_db, "get_vector_store", lambda settings=None: store)
    monkeypatch.setattr(settings_module, "get_settings", lambda: Settings(qdrant_url=":memory:"))
    return store


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
class TestSettings:
    def test_defaults(self):
        s = Settings.from_env({})
        assert s.qdrant_url == "http://localhost:6333"
        assert s.qdrant_api_key is None
        assert s.qdrant_collection == "kifi_message_chunks"
        assert s.embedding_model_id == DEFAULT_EMBEDDING_MODEL_ID

    def test_env_overrides(self):
        s = Settings.from_env(
            {
                "KIFI_QDRANT_URL": "https://x.cloud.qdrant.io",
                "KIFI_QDRANT_API_KEY": "secret",
                "KIFI_QDRANT_COLLECTION": "c2",
                "KIFI_EMBEDDING_MODEL_ID": "intfloat/multilingual-e5-large",
                "KIFI_EMBEDDING_BATCH_SIZE": "16",
                "KIFI_QDRANT_UPSERT_BATCH_SIZE": "32",
            }
        )
        assert (s.qdrant_url, s.qdrant_api_key, s.qdrant_collection) == ("https://x.cloud.qdrant.io", "secret", "c2")
        assert (s.embedding_model_id, s.embedding_batch_size, s.qdrant_upsert_batch_size) == (
            "intfloat/multilingual-e5-large",
            16,
            32,
        )

    def test_blank_values_mean_unset(self):
        assert Settings.from_env({"KIFI_QDRANT_API_KEY": "  ", "KIFI_QDRANT_URL": ""}) == Settings()

    @pytest.mark.parametrize("raw", ["abc", "0", "-3"])
    def test_bad_ints_raise(self, raw):
        with pytest.raises(ValueError, match="KIFI_EMBEDDING_BATCH_SIZE"):
            Settings.from_env({"KIFI_EMBEDDING_BATCH_SIZE": raw})

    def test_repr_hides_api_key(self):
        assert "secret" not in repr(Settings(qdrant_api_key="secret"))


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
class TestSchema:
    def test_point_id_is_deterministic_uuid(self):
        a = chunk_point_id(tenant(), FRIEND, FRIEND, T0)
        assert a == chunk_point_id(tenant(), FRIEND, FRIEND, T0)
        assert str(__import__("uuid").UUID(a)) == a

    @pytest.mark.parametrize(
        "other",
        [
            lambda: chunk_point_id(tenant(user=USER_B), FRIEND, FRIEND, T0),
            lambda: chunk_point_id(tenant(persona=PERSONA_B), FRIEND, FRIEND, T0),
            lambda: chunk_point_id(tenant(platform=SourcePlatform.whatsapp), FRIEND, FRIEND, T0),
            lambda: chunk_point_id(tenant(), "Someone", FRIEND, T0),
            lambda: chunk_point_id(tenant(), FRIEND, "Someone", T0),
            lambda: chunk_point_id(tenant(), FRIEND, FRIEND, T0 + 1),
        ],
    )
    def test_point_id_changes_with_identity(self, other):
        assert other() != chunk_point_id(tenant(), FRIEND, FRIEND, T0)

    def test_collection_spec_validation(self):
        assert CollectionSpec("c", 384).distance == models.Distance.COSINE
        with pytest.raises(ValueError):
            CollectionSpec("c", 0)
        with pytest.raises(ValueError):
            CollectionSpec("", 384)

    def test_payload_carries_tenant_and_content(self):
        (e,) = embed([make_chunk()])
        p = to_payload(e)
        assert p[PayloadField.USER_ID] == USER_A
        assert p[PayloadField.PERSONA_ID] == PERSONA_A
        assert p[PayloadField.SOURCE_PLATFORM] == "instagram"
        assert p[PayloadField.ANCHOR_TEXT] == "salam, wach rak?"
        assert p[PayloadField.REPLY_TEXT] == "labas hamdoullah"
        assert p[PayloadField.EMBEDDING_MODEL_ID] == "fake/model"

    def test_user_id_is_the_tenant_index(self):
        user_index = PAYLOAD_INDEXES[PayloadField.USER_ID]
        assert user_index.is_tenant is True
        assert {PayloadField.PERSONA_ID, PayloadField.SOURCE_PLATFORM} <= PAYLOAD_INDEXES.keys()

    @pytest.mark.parametrize("field", ["user_id", "persona_id"])
    @pytest.mark.parametrize("value", ["", "   "])
    def test_tenant_rejects_blank_ids(self, field, value):
        kwargs = {"user_id": USER_A, "persona_id": PERSONA_A, "source_platform": "instagram", field: value}
        with pytest.raises(ValidationError):
            Tenant(**kwargs)

    def test_tenant_rejects_unknown_platform(self):
        with pytest.raises(ValidationError):
            Tenant(user_id=USER_A, persona_id=PERSONA_A, source_platform="myspace")


# ---------------------------------------------------------------------------
# Collection management
# ---------------------------------------------------------------------------
class TestEnsureCollection:
    def test_creates_with_model_size_and_cosine(self, client):
        QdrantVectorStore(client, "c").ensure_collection(vector_size=384)
        params = client.get_collection("c").config.params.vectors
        assert (params.size, params.distance) == (384, models.Distance.COSINE)

    def test_creates_every_payload_index(self, client):
        s = QdrantVectorStore(client, "c")
        with patch.object(client, "create_payload_index", wraps=client.create_payload_index) as spy:
            s.ensure_collection(vector_size=8)
        created = {call.kwargs["field_name"]: call.kwargs["field_schema"] for call in spy.call_args_list}
        assert created == PAYLOAD_INDEXES

    def test_is_idempotent_and_never_wipes_data(self, store):
        store.upsert(embed([make_chunk()]))
        store.ensure_collection(vector_size=8)
        assert store.count(TenantScope(user_id=USER_A, persona_id=PERSONA_A)) == 1

    def test_size_mismatch_raises_instead_of_recreating(self, store):
        store.upsert(embed([make_chunk()]))
        with pytest.raises(CollectionSchemaMismatch, match="new collection"):
            store.ensure_collection(vector_size=384)
        assert store.count(TenantScope(user_id=USER_A, persona_id=PERSONA_A)) == 1

    def test_distance_mismatch_raises(self, client):
        client.create_collection("c", vectors_config=models.VectorParams(size=8, distance=models.Distance.DOT))
        with pytest.raises(CollectionSchemaMismatch):
            QdrantVectorStore(client, "c").ensure_collection(vector_size=8)


# ---------------------------------------------------------------------------
# Upsert
# ---------------------------------------------------------------------------
class TestUpsert:
    def test_upsert_is_idempotent(self, store):
        chunks = embed([make_chunk(minute=i) for i in range(5)])
        ids1 = store.upsert(chunks, batch_size=2)
        ids2 = store.upsert(chunks, batch_size=2)
        assert ids1 == ids2 == [c.chunk.chunk_id for c in chunks]
        assert store.count(TenantScope(user_id=USER_A, persona_id=PERSONA_A)) == 5

    def test_reingesting_changed_text_overwrites(self, store, client):
        store.upsert(embed([make_chunk(anchor="old text")]))
        store.upsert(embed([make_chunk(anchor="new text")]))
        (point,) = client.scroll("test_chunks", with_payload=True)[0]
        assert point.payload[PayloadField.ANCHOR_TEXT] == "new text"

    def test_requires_ensure_collection(self, client):
        with pytest.raises(RuntimeError, match="ensure_collection"):
            QdrantVectorStore(client, "x").upsert(embed([make_chunk()]))

    def test_rejects_wrong_dimension(self, store):
        with pytest.raises(ValueError, match="dims"):
            store.upsert(embed([make_chunk()], FakeEmbedder(dimension=4)))

    def test_rejects_non_deterministic_id(self, store):
        bad = make_chunk().model_copy(update={"chunk_id": "00000000-0000-0000-0000-000000000000"})
        with pytest.raises(ValueError, match="deterministic"):
            store.upsert(embed([bad]))

    def test_empty_is_noop(self, client):
        assert QdrantVectorStore(client, "never-created").upsert([]) == []


# ---------------------------------------------------------------------------
# Metadata isolation
# ---------------------------------------------------------------------------
class TestIsolation:
    @pytest.fixture
    def two_tenants(self, store):
        # Same text and timestamps for both users: only the tenant tells them apart.
        a = [make_chunk(tenant(USER_A, PERSONA_A), reply=f"A reply {i}", minute=i) for i in range(3)]
        b = [make_chunk(tenant(USER_B, PERSONA_B), reply=f"B reply {i}", minute=i) for i in range(3)]
        a2 = [make_chunk(tenant(USER_A, PERSONA_B, SourcePlatform.whatsapp), reply="A wa", minute=0)]
        store.upsert(embed(a + b + a2))
        return store

    def test_search_returns_only_own_points(self, two_tenants):
        query = FakeEmbedder().embed_query("salam, wach rak?")
        hits = two_tenants.search(query, TenantScope(user_id=USER_B, persona_id=PERSONA_B), limit=10)
        assert len(hits) == 3
        assert {h.payload[PayloadField.USER_ID] for h in hits} == {USER_B}
        assert all(h.payload[PayloadField.REPLY_TEXT].startswith("B reply") for h in hits)

    def test_persona_scope_separates_one_users_personas(self, two_tenants):
        query = FakeEmbedder().embed_query("salam, wach rak?")
        hits = two_tenants.search(query, TenantScope(user_id=USER_A, persona_id=PERSONA_B), limit=10)
        assert [h.payload[PayloadField.REPLY_TEXT] for h in hits] == ["A wa"]

    def test_user_id_alone_is_not_enough(self, two_tenants):
        # persona B exists, but for user B: user A asking for it gets nothing of B's.
        hits = two_tenants.search([0.1] * 8, TenantScope(user_id=USER_A, persona_id=PERSONA_B), limit=10)
        assert {h.payload[PayloadField.USER_ID] for h in hits} == {USER_A}

    def test_platform_filter(self, two_tenants):
        scope = TenantScope(user_id=USER_A, persona_id=PERSONA_B, source_platform="instagram")
        assert two_tenants.search([0.1] * 8, scope) == []

    def test_unknown_tenant_gets_nothing(self, two_tenants):
        assert two_tenants.search([0.1] * 8, TenantScope(user_id="nobody", persona_id=PERSONA_A)) == []

    def test_count_and_delete_are_scoped(self, two_tenants):
        a, b = TenantScope(user_id=USER_A, persona_id=PERSONA_A), TenantScope(user_id=USER_B, persona_id=PERSONA_B)
        assert (two_tenants.count(a), two_tenants.count(b)) == (3, 3)
        two_tenants.delete_scope(a)
        assert (two_tenants.count(a), two_tenants.count(b)) == (0, 3)
        assert two_tenants.count(TenantScope(user_id=USER_A, persona_id=PERSONA_B)) == 1

    @pytest.mark.parametrize("kwargs", [{"user_id": "", "persona_id": "p"}, {"user_id": "u", "persona_id": None}, {}])
    def test_scope_requires_user_and_persona(self, kwargs):
        with pytest.raises(ValidationError):
            TenantScope(**kwargs)

    def test_search_requires_a_scope_object(self, store):
        with pytest.raises(TypeError):
            store.search([0.1] * 8, {"user_id": USER_A, "persona_id": PERSONA_A})

    def test_filter_always_has_user_and_persona(self):
        conditions = TenantScope(user_id=USER_A, persona_id=PERSONA_A).to_filter().must
        assert {c.key for c in conditions} == {PayloadField.USER_ID, PayloadField.PERSONA_ID}

    def test_leaked_point_is_caught(self):
        client = MagicMock()
        leaked = models.ScoredPoint(id=1, version=0, score=1.0, payload={"user_id": USER_B, "persona_id": PERSONA_A})
        client.query_points.return_value = types.SimpleNamespace(points=[leaked])
        with pytest.raises(TenantIsolationError):
            QdrantVectorStore(client, "c").search([0.1], TenantScope(user_id=USER_A, persona_id=PERSONA_A))


# ---------------------------------------------------------------------------
# chunk_messages
# ---------------------------------------------------------------------------
def doc(messages, id="doc-1", participant=FRIEND, user_id=None):
    return FakeMessagesDocument(id=id, participant_name=participant, messages=messages, user_id=user_id)


class TestChunkMessages:
    def test_anchor_reply_pair(self):
        (c,) = run_chunk([doc([msg(FRIEND, 0, "salam"), msg(OWNER, 5, "wa alaykoum salam")])])
        assert (c.anchor_sender, c.anchor_text, c.reply_text) == (FRIEND, "salam", "wa alaykoum salam")
        assert c.tenant == tenant()
        assert c.document_id == "doc-1"
        assert c.chunk_id == chunk_point_id(tenant(), FRIEND, FRIEND, T0)

    def test_owner_messages_are_never_anchors(self):
        assert run_chunk([doc([msg(OWNER, 0, "a"), msg(OWNER, 1, "b"), msg(FRIEND, 2, "c")])]) == []

    def test_anchor_needs_an_owner_reply_next(self):
        assert run_chunk([doc([msg(FRIEND, 0, "a"), msg("Other", 1, "b"), msg(OWNER, 2, "c")])]) != []
        assert run_chunk([doc([msg(FRIEND, 0, "a"), msg(FRIEND, 1, "b")])]) == []

    @pytest.mark.parametrize("gap, kept", [(45, True), (46, False)])
    def test_reply_window(self, gap, kept):
        chunks = run_chunk([doc([msg(FRIEND, 0, "q"), msg(OWNER, gap, "r")])])
        assert bool(chunks) is kept

    def test_monologue_anchor_dropped(self):
        burst = [msg(FRIEND, i * 5, f"m{i}") for i in range(5)]  # 4 preceding, 20 min
        assert run_chunk([doc(burst + [msg(OWNER, 21, "reply")])]) == []

    def test_slow_run_is_not_a_monologue(self):
        slow = [msg(FRIEND, i * 30, f"m{i}") for i in range(5)]  # 4 preceding over 2h
        (c,) = run_chunk([doc(slow + [msg(OWNER, 121, "reply")])])
        assert c.anchor_text == "m4"

    def test_three_preceding_is_still_fine(self):
        burst = [msg(FRIEND, i, f"m{i}") for i in range(4)]
        assert len(run_chunk([doc(burst + [msg(OWNER, 5, "reply")])])) == 1

    def test_context_window(self):
        messages = [
            msg(OWNER, 0, "too far"),  # 50 min before the anchor
            msg(OWNER, 20, "b1"),
            msg(FRIEND, 30, "b2"),
            msg(FRIEND, 50, "anchor"),
            msg(OWNER, 51, "reply"),
            msg(FRIEND, 60, "a1"),
            msg(OWNER, 70, "a2"),
            msg(FRIEND, 80, "a3 (third)"),
        ]
        chunks = {c.anchor_text: c for c in run_chunk([doc(messages)])}
        c = chunks["anchor"]
        assert [m.content for m in c.context_before] == ["b1", "b2"]
        assert [m.content for m in c.context_after] == ["a1", "a2"]
        assert all(isinstance(m, ContextMessage) for m in c.context_before)

    def test_context_respects_45_minutes(self):
        (c,) = run_chunk([doc([msg(OWNER, 0, "old"), msg(FRIEND, 46, "q"), msg(OWNER, 47, "r"), msg(FRIEND, 92, "late")])])
        assert c.context_before == [] and c.context_after == []

    def test_unsorted_input_is_sorted(self):
        (c,) = run_chunk([doc([msg(OWNER, 5, "r"), msg(FRIEND, 0, "q")])])
        assert (c.anchor_text, c.reply_text) == ("q", "r")

    def test_bad_messages_are_skipped(self):
        messages = [
            {"sender_name": FRIEND, "timestamp_ms": None, "content": "x"},
            {"sender_name": FRIEND, "timestamp_ms": T0, "content": ""},
            {"sender_name": None, "timestamp_ms": T0, "content": "x"},
            {"sender_name": FRIEND, "timestamp_ms": True, "content": "x"},
            msg(FRIEND, 1, "q"),
            msg(OWNER, 2, "r"),
        ]
        assert [c.anchor_text for c in run_chunk([doc(messages)])] == ["q"]

    def test_deterministic_and_deduplicated(self):
        messages = [msg(FRIEND, 0, "q"), msg(OWNER, 1, "r")]
        first = run_chunk([doc(messages, id="d1"), doc(list(messages), id="d2")])
        assert len(first) == 1
        assert [c.chunk_id for c in run_chunk([doc(messages)])] == [first[0].chunk_id]

    def test_tenant_is_stamped_from_run_parameters(self):
        (c,) = run_chunk([doc([msg(FRIEND, 0, "q"), msg(OWNER, 1, "r")])], user=USER_B, persona=PERSONA_B, platform="whatsapp")
        assert c.tenant == tenant(USER_B, PERSONA_B, SourcePlatform.whatsapp)

    def test_document_of_another_user_is_refused(self):
        with pytest.raises(ValueError, match="refusing to mix tenants"):
            run_chunk([doc([msg(FRIEND, 0, "q"), msg(OWNER, 1, "r")], user_id=USER_B)])

    def test_document_of_same_user_is_accepted(self):
        assert len(run_chunk([doc([msg(FRIEND, 0, "q"), msg(OWNER, 1, "r")], user_id=USER_A)])) == 1

    @pytest.mark.parametrize("kwargs", [{"user": ""}, {"persona": " "}, {"platform": "myspace"}])
    def test_bad_tenant_parameters_raise(self, kwargs):
        with pytest.raises(ValueError):
            run_chunk([], **kwargs)

    def test_blank_owner_raises(self):
        with pytest.raises(ValueError, match="owner_name"):
            run_chunk([], owner="  ")

    def test_no_documents(self):
        assert run_chunk([]) == []


# ---------------------------------------------------------------------------
# embed_chunks
# ---------------------------------------------------------------------------
class TestEmbedChunks:
    def test_embeds_anchor_text(self, fake_embedder):
        chunks = [make_chunk(anchor="one", minute=0), make_chunk(anchor="two", minute=1)]
        out = embed_step.embed_chunks(chunks)
        assert fake_embedder.calls == [["one", "two"]]
        assert [e.chunk for e in out] == chunks
        assert out[0].vector == fake_embedder.embed_query("one")
        assert {e.embedding_model_id for e in out} == {"fake/model"}

    def test_empty_does_not_load_model(self, monkeypatch):
        monkeypatch.setattr(embeddings, "get_embedder", MagicMock(side_effect=AssertionError("loaded")))
        assert embed_step.embed_chunks([]) == []

    def test_wrong_count_raises(self, fake_embedder, monkeypatch):
        monkeypatch.setattr(fake_embedder, "embed_documents", lambda texts: [])
        with pytest.raises(RuntimeError, match="vectors for"):
            embed_step.embed_chunks([make_chunk()])

    def test_wrong_dimension_raises(self, fake_embedder, monkeypatch):
        monkeypatch.setattr(fake_embedder, "embed_documents", lambda texts: [[0.0, 1.0]])
        with pytest.raises(RuntimeError, match="expected 8"):
            embed_step.embed_chunks([make_chunk()])


# ---------------------------------------------------------------------------
# load_to_vector_db
# ---------------------------------------------------------------------------
class TestLoadToVectorDb:
    def test_loads_and_is_idempotent(self, patched_store):
        chunks = embed([make_chunk(minute=i) for i in range(3)])
        ids = load_step.load_to_vector_db(chunks)
        assert ids == [c.chunk.chunk_id for c in chunks]
        assert load_step.load_to_vector_db(chunks) == ids
        assert patched_store.count(TenantScope(user_id=USER_A, persona_id=PERSONA_A)) == 3

    def test_mixed_models_raise(self, patched_store):
        mixed = embed([make_chunk(minute=0)]) + embed([make_chunk(minute=1)], FakeEmbedder(model_id="other"))
        with pytest.raises(ValueError, match="mixed"):
            load_step.load_to_vector_db(mixed)

    def test_empty_does_not_touch_qdrant(self, monkeypatch):
        monkeypatch.setattr(vector_db, "get_vector_store", MagicMock(side_effect=AssertionError("connected")))
        assert load_step.load_to_vector_db([]) == []

    def test_creates_collection_sized_from_vectors(self, monkeypatch, client):
        store = QdrantVectorStore(client, "fresh")
        monkeypatch.setattr(vector_db, "get_vector_store", lambda settings=None: store)
        load_step.load_to_vector_db(embed([make_chunk()], FakeEmbedder(dimension=16)))
        assert client.get_collection("fresh").config.params.vectors.size == 16


# ---------------------------------------------------------------------------
# End to end: cleaned docs -> chunks -> vectors -> Qdrant -> scoped retrieval
# ---------------------------------------------------------------------------
class TestEndToEnd:
    def test_two_users_round_trip(self, fake_embedder, patched_store):
        convo_a = [msg(FRIEND, 0, "chhal sa3a?"), msg(OWNER, 2, "[PHONE] 3ayatli"), msg(FRIEND, 3, "ok")]
        convo_b = [msg("Sara", 0, "chhal sa3a?"), msg("Lina", 1, "la3chiya")]

        for docs, owner, user, persona in (
            ([doc(convo_a)], OWNER, USER_A, PERSONA_A),
            ([doc(convo_b, participant="Sara")], "Lina", USER_B, PERSONA_B),
        ):
            chunks = run_chunk(docs, owner=owner, user=user, persona=persona)
            load_step.load_to_vector_db(embed_step.embed_chunks(chunks))

        query = fake_embedder.embed_query("chhal sa3a?")
        hits_a = patched_store.search(query, TenantScope(user_id=USER_A, persona_id=PERSONA_A))
        hits_b = patched_store.search(query, TenantScope(user_id=USER_B, persona_id=PERSONA_B))
        assert [h.payload[PayloadField.REPLY_TEXT] for h in hits_a] == ["[PHONE] 3ayatli"]
        assert [h.payload[PayloadField.REPLY_TEXT] for h in hits_b] == ["la3chiya"]
        assert hits_a[0].score == pytest.approx(1.0)
