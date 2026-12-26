"""Against a real Qdrant server (the docker-compose ``qdrant`` service).

The in-memory client skips payload indexes and HNSW settings, so this is the
only place the tenant index and the per-tenant graph config are checked.
Skipped automatically when no server answers at ``KIFI_MERGE_QDRANT_URL``
(default ``http://localhost:6333``).
"""

from __future__ import annotations

import uuid

import pytest

from kifi_knwolegde_pipeline import embeddings, settings as settings_module, vector_db
from kifi_knwolegde_pipeline.vector_db import (
    PAYLOAD_INDEXES,
    CollectionSchemaMismatch,
    PayloadField,
    QdrantVectorStore,
    TenantScope,
)
from merge_helpers import warehouse_payloads_to_documents

pytestmark = pytest.mark.live

VECTOR_SIZE = 8


@pytest.fixture
def live_store(live_qdrant):
    client, created = live_qdrant
    name = f"kifi_merge_test_{uuid.uuid4().hex[:8]}"
    created.append(name)
    store = QdrantVectorStore(client, name)
    store.ensure_collection(VECTOR_SIZE)
    return store


def test_collection_has_tenant_indexes_and_per_tenant_hnsw(live_store):
    info = live_store.client.get_collection(live_store.collection_name)

    assert set(info.payload_schema) == set(PAYLOAD_INDEXES)
    assert info.payload_schema[PayloadField.USER_ID].params.is_tenant is True
    assert info.config.hnsw_config.payload_m == 16
    assert info.config.hnsw_config.m == 0
    assert info.config.params.vectors.size == VECTOR_SIZE


def test_ensure_collection_is_idempotent_and_refuses_a_new_vector_size(live_store):
    live_store.ensure_collection(VECTOR_SIZE)  # second call: no error, nothing recreated
    with pytest.raises(CollectionSchemaMismatch):
        live_store.ensure_collection(VECTOR_SIZE * 2)


def _payload(user_id, persona_id, conv_id, friend, turns, t0=1_764_583_200_000):
    return {
        "metadata": {"user_id": user_id, "persona_id": persona_id, "platform": "telegram", "conversation_id": conv_id},
        "messages": [
            {
                "sender_name": "Moncef" if who == "owner" else friend,
                "is_from_user": who == "owner",
                "content": text,
                "timestamp_ms": t0 + i * 300_000,
            }
            for i, (who, text) in enumerate(turns)
        ],
    }


def test_pipeline_into_live_qdrant_keeps_tenants_apart(live_store, steps, embedder, monkeypatch):
    monkeypatch.setattr(embeddings, "get_embedder", lambda settings=None: embedder)
    monkeypatch.setattr(vector_db, "get_vector_store", lambda settings=None: live_store)
    monkeypatch.setattr(
        settings_module, "get_settings", lambda: settings_module.Settings(qdrant_collection=live_store.collection_name)
    )
    turns = [("friend", "salam, wach rak?"), ("owner", "labas hamdoullah"), ("friend", "nji ghodwa?"), ("owner", "ih")]
    tenants = [(str(uuid.uuid4()), str(uuid.uuid4())) for _ in range(2)]

    for uid, pid in tenants:
        payloads = [_payload(uid, pid, "555", "Karim", turns)]
        for (u, p, platform, owner), docs in warehouse_payloads_to_documents(payloads).items():
            chunks = steps["chunk"].chunk_messages(docs, owner, u, p, platform)
            steps["load"].load_to_vector_db(steps["embed"].embed_chunks(chunks))

    query = embedder.embed_query("salam, wach rak?")
    for uid, pid in tenants:
        scope = TenantScope(user_id=uid, persona_id=pid)
        assert live_store.count(scope) == 2
        hits = live_store.search(query, scope, limit=10)
        assert {h.payload[PayloadField.USER_ID] for h in hits} == {uid}

    other_user = TenantScope(user_id=tenants[0][0], persona_id=tenants[1][1])
    assert live_store.count(other_user) == 0
