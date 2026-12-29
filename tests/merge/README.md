# Merge tests: backend ⇄ knowledge_pipeline ⇄ Qdrant

Integration tests for the seam between `dev` (backend ingestion, data warehouse,
RAG bridge) and the vector-store branch (chunk → embed → load into Qdrant).
Each side has its own unit tests; these check that the two fit together.

## Run

```bash
tests/merge/run.sh
```

This uses the backend's uv env, adds `qdrant-client` (same version as
`knowledge_pipeline/uv.lock`) and `loguru`, and runs pytest with this folder's
own `pytest.ini`.

- Live tests need Qdrant: `docker compose up -d qdrant`. If nothing answers,
  they're skipped. Point them at another server with
  `KIFI_MERGE_QDRANT_URL=...` (and `KIFI_QDRANT_API_KEY` if it needs one).
- Hermetic run only: `tests/merge/run.sh -m 'not live'`
- One test: `tests/merge/run.sh -k isolation`

No network or model download: the embedding model is a hash-based fake, the
warehouse is in-memory SQLite, and the non-live tests use in-memory Qdrant.

## What's covered

| File | What it checks |
|---|---|
| `test_contract.py` | Platform enums are equal on both sides; backend UUIDs build a pipeline `Tenant`; `InferenceRequest` has the `user_id`/`persona_id` fields the vector filter uses; `.env.example` lists every `KIFI_*` setting; `docker-compose.yml` runs Qdrant for the api. |
| `test_backend_to_vector_store.py` | Real backend code (`clean_documents_for_pipeline` → `save_cleaned_to_data_warehouse` → `update_conversation_selection` → `push_selected_to_rag`) feeding the real `chunk_messages` / `embed_chunks` / `load_to_vector_db` steps. Checks: chunks are searchable, users and personas are isolated (including after deleting a persona), deselected chats aren't indexed, re-indexing doesn't duplicate, PII is redacted before Qdrant, and a mixed-tenant batch is refused. |
| `test_structured_reply_contract.py` | The pipeline's `to_stream_events()` frames pass the backend's `rag_bridge` validation, and the real `generate_agent_reply()` returns the same `messages_to_send`, `confidence_score`, `escalated` and `escalation_reason`. A pipeline `VerificationReport` is accepted by `AgentVerificationResult`; only a passing one sets the persona to `ready`. |
| `test_group_digest_contract.py` | A 240-message group chat goes through the backend's real `generate_agent_reply()` in `mode="summarize"` (debounce included). The pipeline's `summarize_group_chat()` runs on that exact `InferenceRequest`, and the response's `messages_to_send` is the 3–5 bullet digest, with every key item cited. |
| `test_rag_security_contract.py` | Injection attempts go through the backend's real `generate_agent_reply()` to the pipeline's real prompt assembly and `generate_reply()`, using a compromised model that dumps its instructions. The API response is escalated and has no canary, system-prompt text or persona description. Reserved metadata (`system_prompt`, tenant ids) is dropped. An ordinary request still gets its reply. |
| `test_live_qdrant.py` (`live`) | On a real server: all payload indexes exist, `user_id` is the tenant index, HNSW is per tenant (`payload_m=16`, `m=0`), `ensure_collection` is idempotent and refuses a new vector size, and tenant isolation holds. |

## Known gaps

- **No backend → pipeline adapter yet.** `push_selected_to_rag()` returns dicts
  (`metadata` + `messages`), but `chunk_messages()` wants `MessagesDocument`-like
  objects with `id` and `participant_name`, plus one call per
  tenant/platform/owner. `merge_helpers.warehouse_payloads_to_documents` stands
  in for it. `test_push_selected_to_rag_output_feeds_chunk_messages_directly` is
  a strict xfail: once a real adapter lands it will XPASS and fail the run. Then
  switch `index()` to the real adapter and delete that test.
- **`clean_messages()` drops conversations with fewer than 100 messages.** The
  fixtures pad every chat with 100 old filler messages for this reason. In
  production, short chats silently never reach Qdrant.
