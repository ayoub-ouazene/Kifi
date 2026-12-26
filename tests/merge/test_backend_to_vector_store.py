"""End to end: backend ingestion -> data_warehouse -> chunk/embed/load -> Qdrant search.

Real code on both sides: the backend's ``clean_documents_for_pipeline`` (which
runs knowledge_pipeline's ``clean_messages``), ``save_cleaned_to_data_warehouse``,
``update_conversation_selection`` and ``push_selected_to_rag`` on SQLite, then
the pipeline's ``chunk_messages`` / ``embed_chunks`` / ``load_to_vector_db``
steps into an in-memory Qdrant. Only the embedding model is faked.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.ingestion_bridge import (
    clean_documents_for_pipeline,
    push_selected_to_rag,
    save_cleaned_to_data_warehouse,
    update_conversation_selection,
)
from conftest import conversation
from db.models import SourcePlatform
from kifi_knwolegde_pipeline.vector_db import PayloadField, TenantScope
from merge_helpers import warehouse_payloads_to_documents

OWNER = "Moncef"

CHAT_KARIM = [
    ("friend", "salam khouya, wach rak lyoum?"),
    ("owner", "labas hamdoullah, w nta?"),
    ("friend", "rak jay l match ghodwa?"),
    ("owner", "ih inchallah, nji m3a l3asr"),
]
CHAT_SARAH = [
    ("friend", "did you finish the slides for the demo?"),
    ("owner", "almost, sending them tonight"),
]


async def ingest(session_factory, user_id, persona_id, chats, *, platform=SourcePlatform.telegram, owner=OWNER):
    """Backend half: clean + store conversations, as the ingestion endpoints do."""
    docs, metas = [], []
    for conv_id, (friend, turns) in chats.items():
        docs.append(conversation(owner, friend, turns))
        metas.append(
            {
                "user_id": str(user_id),
                "persona_id": str(persona_id),
                "platform": platform.value,
                "conversation_id": conv_id,
            }
        )
    bundles = clean_documents_for_pipeline(docs, metas)
    async with session_factory() as session:
        return await save_cleaned_to_data_warehouse(
            session,
            user_id=user_id,
            persona_id=persona_id,
            platform=platform,
            acc_name=owner,
            owner_name=owner,
            cleaned_bundles=bundles,
        )


async def index(session_factory, steps, user_id, persona_id) -> list[str]:
    """Pipeline half: selected warehouse conversations -> Qdrant points."""
    async with session_factory() as session:
        payloads = await push_selected_to_rag(session, user_id=user_id, persona_id=persona_id)
    point_ids: list[str] = []
    for (uid, pid, platform, owner), docs in warehouse_payloads_to_documents(payloads).items():
        chunks = steps["chunk"].chunk_messages(docs, owner, uid, pid, platform)
        embedded = steps["embed"].embed_chunks(chunks)
        point_ids += steps["load"].load_to_vector_db(embedded)
    return point_ids


def scope(user_id, persona_id) -> TenantScope:
    return TenantScope(user_id=str(user_id), persona_id=str(persona_id))


async def test_warehouse_conversations_become_searchable_chunks(
    session_factory, make_persona, steps, wire_pipeline, embedder
):
    store = wire_pipeline
    user_id, persona_id = await make_persona()
    saved = await ingest(session_factory, user_id, persona_id, {"555": ("Karim", CHAT_KARIM), "777": ("Sarah", CHAT_SARAH)})
    assert saved["conversations_saved"] == 2

    point_ids = await index(session_factory, steps, user_id, persona_id)

    # 2 anchors with Karim + 1 with Sarah
    assert len(point_ids) == 3
    assert store.count(scope(user_id, persona_id)) == 3

    hits = store.search(embedder.embed_query("rak jay l match ghodwa?"), scope(user_id, persona_id), limit=1)
    payload = hits[0].payload
    assert payload[PayloadField.ANCHOR_TEXT] == "rak jay l match ghodwa?"
    assert payload[PayloadField.REPLY_TEXT] == "ih inchallah, nji m3a l3asr"
    assert payload[PayloadField.SOURCE_PLATFORM] == "telegram"
    assert payload[PayloadField.USER_ID] == str(user_id)
    assert payload[PayloadField.PERSONA_ID] == str(persona_id)


async def test_users_and_personas_never_see_each_others_chunks(
    session_factory, make_persona, steps, wire_pipeline, embedder
):
    store = wire_pipeline
    user_a, persona_a = await make_persona(name="A")
    user_b, persona_b = await make_persona(name="B")
    # Same user, second persona.
    async with session_factory() as session:
        from db.models import Persona

        second = Persona(user_id=user_a, name="A-work")
        session.add(second)
        await session.commit()
        persona_a2 = second.id

    # Identical conversations everywhere: only metadata tells them apart.
    for uid, pid in ((user_a, persona_a), (user_b, persona_b), (user_a, persona_a2)):
        await ingest(session_factory, uid, pid, {"555": ("Karim", CHAT_KARIM)})
        await index(session_factory, steps, uid, pid)

    query = embedder.embed_query("salam khouya, wach rak lyoum?")
    for uid, pid in ((user_a, persona_a), (user_b, persona_b), (user_a, persona_a2)):
        s = scope(uid, pid)
        assert store.count(s) == 2
        hits = store.search(query, s, limit=10)
        assert hits and all(
            h.payload[PayloadField.USER_ID] == str(uid) and h.payload[PayloadField.PERSONA_ID] == str(pid)
            for h in hits
        )

    # Deleting one persona leaves the others untouched.
    store.delete_scope(scope(user_a, persona_a))
    assert store.count(scope(user_a, persona_a)) == 0
    assert store.count(scope(user_a, persona_a2)) == 2
    assert store.count(scope(user_b, persona_b)) == 2


async def test_deselected_conversations_are_not_indexed(session_factory, make_persona, steps, wire_pipeline):
    store = wire_pipeline
    user_id, persona_id = await make_persona()
    await ingest(session_factory, user_id, persona_id, {"555": ("Karim", CHAT_KARIM), "777": ("Sarah", CHAT_SARAH)})
    async with session_factory() as session:
        await update_conversation_selection(
            session, user_id=user_id, persona_id=persona_id, conversation_ids=["555"], is_selected=False
        )

    await index(session_factory, steps, user_id, persona_id)

    hits = store.search([1.0] * 8, scope(user_id, persona_id), limit=10)
    assert {h.payload[PayloadField.PARTICIPANT_NAME] for h in hits} == {"Sarah"}


async def test_reindexing_is_idempotent(session_factory, make_persona, steps, wire_pipeline):
    store = wire_pipeline
    user_id, persona_id = await make_persona()
    await ingest(session_factory, user_id, persona_id, {"555": ("Karim", CHAT_KARIM)})

    first = await index(session_factory, steps, user_id, persona_id)
    # Re-import the same chat (the backend deletes + re-inserts the rows), then re-index.
    await ingest(session_factory, user_id, persona_id, {"555": ("Karim", CHAT_KARIM)})
    second = await index(session_factory, steps, user_id, persona_id)

    assert sorted(first) == sorted(second)
    assert store.count(scope(user_id, persona_id)) == 2


async def test_pii_is_redacted_before_it_reaches_qdrant(
    session_factory, make_persona, steps, wire_pipeline, qdrant_memory
):
    store = wire_pipeline
    user_id, persona_id = await make_persona()
    chat = [
        ("friend", "send me your email please, I'll forward the contract"),
        ("owner", "sure it's moncef.secret@example.com, thanks"),
        ("friend", "and your phone number?"),
        ("owner", "call me on +213 555 12 34 56 tonight"),
    ]
    await ingest(session_factory, user_id, persona_id, {"555": ("Karim", chat)})
    await index(session_factory, steps, user_id, persona_id)

    points, _ = qdrant_memory.scroll(store.collection_name, limit=100, with_payload=True)
    assert points, "nothing was indexed"
    replies = [p.payload[PayloadField.REPLY_TEXT] for p in points]
    # The messages were redacted, not dropped: the replies are there, minus the PII.
    assert any(r.startswith("sure it's") for r in replies), replies
    assert any(r.startswith("call me on") for r in replies), replies
    dumped = repr([p.payload for p in points])
    assert "moncef.secret@example.com" not in dumped
    assert "555 12 34 56" not in dumped


@pytest.mark.xfail(
    strict=True,
    raises=AttributeError,
    reason=(
        "No backend adapter yet: push_selected_to_rag() returns dicts without id/participant_name, "
        "chunk_messages() needs MessagesDocument-like objects. tests/merge/merge_helpers.py "
        "::warehouse_payloads_to_documents is the stand-in. When a real adapter lands, use it in "
        "index() above and delete this test."
    ),
)
async def test_push_selected_to_rag_output_feeds_chunk_messages_directly(
    session_factory, make_persona, steps
):
    user_id, persona_id = await make_persona()
    await ingest(session_factory, user_id, persona_id, {"555": ("Karim", CHAT_KARIM)})
    async with session_factory() as session:
        payloads = await push_selected_to_rag(session, user_id=user_id, persona_id=persona_id)

    docs = [SimpleNamespace(**p) for p in payloads]
    steps["chunk"].chunk_messages(docs, OWNER, str(user_id), str(persona_id), "telegram")


async def test_mixed_tenant_batch_is_refused(session_factory, make_persona, steps):
    user_a, persona_a = await make_persona()
    user_b, persona_b = await make_persona()
    await ingest(session_factory, user_a, persona_a, {"555": ("Karim", CHAT_KARIM)})
    async with session_factory() as session:
        payloads = await push_selected_to_rag(session, user_id=user_a, persona_id=persona_a)
    (docs,) = warehouse_payloads_to_documents(payloads).values()

    with pytest.raises(ValueError, match="refusing to mix tenants"):
        steps["chunk"].chunk_messages(docs, OWNER, str(user_b), str(persona_b), "telegram")
