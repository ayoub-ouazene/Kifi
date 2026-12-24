# RAG Engineer Integration Guide (Moncef)

> **⚠️ PERMANENT CHANGE — REDDIT REMOVED:** Reddit has been permanently dropped from Kifi. Remove any Reddit dataset, style-conditioning, or metadata references. Active platforms are strictly **`telegram`**, **`instagram`**, **`messenger`**, and **`whatsapp`**.

> Living reference for consuming extracted social messages from `integrations/` and implementing the `/ws/inference` server consumed by `rag_bridge/`. Keep appending new pipeline/inference contracts here as sprints progress.

---

## 1. Ingestion Contracts (`backend/integrations/` -> `clean_messages` -> `data_warehouse` -> RAG)

All extracted messages (ZIP uploads and Telegram) pass through `clean_messages()` first, are stored as cleaned rows in PostgreSQL `data_warehouse` for user conversation selection (`is_selected=True`), and the selected conversations are then pushed to your chunking and Qdrant/Milvus vector indexing pipeline.

### Exact Payloads Emitted by `integrations/`

#### A. Telegram (`fetch_telegram_history`)

Returns `list[dict]` (up to `limit` most recent non-empty text messages, newest-first; `clean_messages` sorts chronologically by `timestamp_ms`):

```json
{
  "id": 421,
  "sender_id": 123456789,
  "is_me": false,
  "text": "Salam khoya, wach rak?",
  "timestamp": "2026-12-06T08:15:00+00:00"
}
```

### Mapping into `MessagesDocument` (`knowledge_pipeline/steps/clean.py`)

`clean_messages` expects `MessagesDocument(participant_name=..., messages=[...])` where each message item has `sender_name: str`, `timestamp_ms: int` (milliseconds), and `content: str`.

```python
from datetime import datetime


def telegram_to_messages_document(
    dialog_name: str,
    owner_name: str,
    raw_messages: list[dict],
) -> dict:
    """Adapt fetch_telegram_history() output for clean_messages()."""
    converted = []
    for msg in raw_messages:
        ts_str = msg.get("timestamp")
        if not ts_str or not msg.get("text"):
            continue
        ts_ms = int(datetime.fromisoformat(ts_str).timestamp() * 1000)
        sender = owner_name if msg["is_me"] else (dialog_name or str(msg.get("sender_id") or "unknown"))
        converted.append({"sender_name": sender, "timestamp_ms": ts_ms, "content": msg["text"]})
    return {"participant_name": dialog_name, "messages": converted}
```

### Important Pipeline Alignment Notes

1. **1-on-1 vs. Group chats (`clean.py` Step 1):** `clean_messages` skips documents with `> 2` unique `sender_name` values. Only send `is_user=True` Telegram dialogs (`list_telegram_dialogs`) into persona style indexing; route `is_group=True` dialogs to the Group Chat Summarizer.
2. **Minimum message count (`clean.py` Step 2):** `clean_messages` currently drops documents with `< 100` raw messages. Shorter Telegram chats may have fewer than 100 messages per thread—consider a source-aware threshold or per-persona aggregation.
3. **Burst debouncing & PII:** `timestamp_ms` must be integer milliseconds for the `120_000` ms burst merger. Extractors return raw text—always pass through PII/profanity filtering before embedding.
4. **Vector DB metadata isolation:** Tag every indexed chunk with `{"user_id": str(user_id), "persona_id": str(persona_id), "platform": "telegram" | "instagram" | "messenger" | "whatsapp"}` (plus `"chat_id"` or `"conversation_id"`).

---

## 2. RAG Inference WebSocket Server Contract (`backend/rag_bridge/`)

The FastAPI backend connects to your RAG server via `RAGWebSocketBridge` (`backend/rag_bridge/client.py`).

### Endpoint & Handshake Authentication

- **WebSocket endpoint path:** `/ws/inference` (default local URL: `ws://localhost:8001/ws/inference`)
- **Required handshake header:**
  ```http
  Authorization: Bearer <RAG_WS_API_KEY>
  ```
  Validate this header before accepting the WebSocket upgrade; reject missing or invalid tokens with HTTP `401 Unauthorized`.
- **Multiplexing & `request_id` echo:** Multiple concurrent requests share the same WebSocket connection. Process each incoming request asynchronously (e.g., `asyncio.create_task`) and **always echo the exact `request_id`** on every emitted event frame.

### Incoming Request Schema (`InferenceRequest`)

Your `/ws/inference` handler receives JSON text frames with this exact structure:

```json
{
  "request_id": "7f3c9d14-2d1a-4c8b-9f1a-8d7c6b5a4e32",
  "user_id": "user-9f1c2e3b",
  "persona_id": "persona-a1b2c3d4",
  "contact_id": "contact-5566",
  "mode": "live_reply",
  "conversation_history": [
    {
      "sender": "Karim",
      "text": "Salam khoya, wach rak?",
      "timestamp": "2026-12-06T08:15:00Z"
    }
  ],
  "metadata": {
    "platform": "telegram"
  }
}
```

- `mode`: `"playground"` | `"live_reply"` | `"summarize"`
- `contact_id`: `str | null`

### Outgoing Event Schemas (`StreamEvent`, discriminated on `"type"`)

Emit JSON text frames matching one of these 5 shapes, always echoing the originating `request_id`:

#### 1. `token` (incremental streaming chunk)

```json
{
  "type": "token",
  "request_id": "7f3c9d14-2d1a-4c8b-9f1a-8d7c6b5a4e32",
  "chunk": "Wlh rani "
}
```

#### 2. `message_part` (split natural texting bubble)

```json
{
  "type": "message_part",
  "request_id": "7f3c9d14-2d1a-4c8b-9f1a-8d7c6b5a4e32",
  "text": "Wlh rani chweya m9iyo9 doka",
  "part_index": 0
}
```

#### 3. `done` (terminal success event)

```json
{
  "type": "done",
  "request_id": "7f3c9d14-2d1a-4c8b-9f1a-8d7c6b5a4e32",
  "tokens_used": 148,
  "confidence": 0.94
}
```

_(Note: `confidence` is optional and may be `null`.)_

#### 4. `escalate` (terminal human-in-the-loop escalation event)

```json
{
  "type": "escalate",
  "request_id": "7f3c9d14-2d1a-4c8b-9f1a-8d7c6b5a4e32",
  "reason": "Low retrieval confidence (< 0.60) on financial request",
  "confidence": 0.42
}
```

#### 5. `error` (terminal per-request error event)

```json
{
  "type": "error",
  "request_id": "7f3c9d14-2d1a-4c8b-9f1a-8d7c6b5a4e32",
  "code": "PERSONA_INDEX_NOT_READY",
  "message": "Vector collection for persona-a1b2c3d4 is still indexing"
}
```

> **Terminal guarantee:** Every request must end with exactly one terminal event (`done`, `escalate`, or `error`) so the backend bridge releases the per-`request_id` queue cleanly.

---

## 3. How `EscalateEvent` Maps to the Telegram Escalation Bot (`backend/telegram_bot/`)

When your RAG server emits an `escalate` event, the backend creates an escalation record and delivers an interactive card to the owner's linked Telegram chat via `TelegramEscalationBot.send_escalation_alert()`.

| RAG `EscalateEvent` Field | Telegram Alert UI | Notes |
|---|---|---|
| `reason` | **Reason:** line on the alert card | Plain text (truncated cleanly and HTML-escaped before delivery; `<`, `>`, `&`, `_`, `*`, backticks, emojis are all safe) |
| `confidence` | **Confidence:** percentage (`round(confidence * 100)%`) | Float strictly in `[0.0, 1.0]` |
| `suggested_draft` *(optional extension)* | **Suggested draft:** blockquote + **`✅ Approve`** button | **When omitted / `null` / blank:** the **`✅ Approve`** button is automatically hidden, leaving only **`✏️ Edit Reply`** and **`🛑 Take Over`**. *(Note: current `rag_bridge.schemas.EscalateEvent` does not yet declare `suggested_draft`; add it as `str | None = None` when your server starts emitting escalation drafts.)* |

### Auto-Reply Pause Behavior (Before Calling `/ws/inference`)

- **Upstream gating (nothing to build in RAG):** Global (`global_paused`), per-platform (`platform_auto_reply_settings`), and per-contact-on-platform (`(workspace_id, platform, contact_id)`) pause/resume controls are enforced **upstream** by the backend via `AutoReplyControlStore.can_auto_reply()` **before** `RAGWebSocketBridge.stream_inference()` is called.
- You do **not** need to store or check pause/resume state inside the RAG service.
- If the owner clicks **`🛑 Take Over`**, taps **`⏸️ Stop Auto-Reply`**, or runs `/pause_all`, `/pause <platform>`, or pauses a contact in `/contacts`, incoming DMs for that scope will simply stop invoking `/ws/inference` until resumed.

---

## 4. Live Adapter Debounced `InferenceRequest` Contract (`backend/live_adapters/`)

`LiveMessagePipeline` merges rapid consecutive messages from the same contact (via `BurstDebouncer`, default `SlidingWindowDebouncer` with `LIVE_DEBOUNCE_SECONDS=3.0` and `LIVE_MAX_BURST_MESSAGES=10`) and sends:

```json
{
  "request_id": "uuid-v4",
  "user_id": "<workspace_id>",
  "persona_id": "<persona_id>",
  "contact_id": "<platform_contact_id>",
  "mode": "live_reply",
  "conversation_history": [
    {"sender": "Ayoub", "text": "Mrahba", "timestamp": "2026-12-23T10:00:00+00:00"},
    {"sender": "Ahmed", "text": "slm\ncv?\nwin rak", "timestamp": "2026-12-23T10:00:04+00:00"}
  ],
  "metadata": {
    "platform": "instagram",
    "account_id": "ig-1",
    "contact_name": "Ahmed",
    "burst_size": 3
  }
}
```

- **Ordering:** `conversation_history` contains up to 20 recent turns oldest → newest, followed by the newly flushed debounced burst turn.
- **Swapping debouncer:** You can drop in your own debouncer implementation by conforming to `BurstDebouncer` (`submit(event, flush_cb)` + `shutdown()`) in `backend/live_adapters/interfaces.py`.
- **Escalation routing:** When your server emits `EscalateEvent` (with optional future `suggested_draft`), the pipeline does **not** send any message to the end contact — it routes an `EscalationAlert` straight to the owner's linked Telegram bot. On `ErrorEvent` or bridge errors, the pipeline fails closed and sends nothing to the contact.
- **Active platform constraints:** Supported live platforms are strictly `telegram` (**4,096 UTF-16 unit** auto-split), `instagram` (**1,000-byte UTF-8** cap, auto-split), `messenger`, and `whatsapp` (**4,096-character** limit, auto-split, BSUID-compatible). Prefer short natural bubbles on all platforms.
- **Telegram webhook transport:** Switching both Telegram bots from polling to webhook transport (`backend/telegram_bot/webhook.py`) does **not** change `InferenceRequest` or `RAGWebSocketBridge` contracts.

> *For business rules, console setup, legal/App Review, secret rotation, and launch cutover steps, see `PRODUCTION_LAUNCH_GUIDE.md`.*
