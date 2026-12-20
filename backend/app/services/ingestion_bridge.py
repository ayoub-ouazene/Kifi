"""Adapters and background bridge from Telegram/Reddit extractors to the RAG pipeline."""

import copy
import hashlib
import importlib.util
import json
import logging
import sys
import types
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from integrations import fetch_reddit_pms, fetch_telegram_history

logger = logging.getLogger(__name__)

_CLEAN_PY_PATH = (
    Path(__file__).resolve().parents[3]
    / "knowledge_pipeline"
    / "src"
    / "kifi_knwolegde_pipeline"
    / "steps"
    / "clean.py"
)


class PipelineMessagesDocument:
    """In-memory document matching ``llm_twin.domain.documents.MessagesDocument``.

    Used to pass adapted Telegram/Reddit conversations into ``clean_messages``
    without duplicating cleaning logic or writing message bodies to PostgreSQL.
    """

    def __init__(
        self,
        *,
        participant_name: str,
        messages: list[dict[str, Any]],
        id: str | None = None,
    ) -> None:
        """Initialize a messages document for the cleaning pipeline."""
        self.id = id
        self.participant_name = participant_name
        self.messages = messages

    def set_composite_id(self) -> None:
        """Compute a deterministic hash ID from ``participant_name`` and ``messages``."""
        payload = json.dumps(
            [self.participant_name, self.messages],
            sort_keys=True,
            ensure_ascii=False,
        )
        self.id = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _load_clean_messages_fn() -> Callable[[list[Any]], list[Any]] | None:
    """Load ``clean_messages`` from ``knowledge_pipeline`` if available on disk."""
    if not _CLEAN_PY_PATH.exists():
        return None

    try:
        from knowledge_pipeline.src.kifi_knwolegde_pipeline.steps.clean import (  # type: ignore[import-not-found]
            clean_messages,
        )

        return clean_messages
    except ImportError:
        pass

    # Load clean.py cleanly even when zenml / loguru / llm_twin are not installed.
    loguru_mod = types.ModuleType("loguru")
    loguru_mod.logger = MagicMock(name="loguru_logger")  # type: ignore[attr-defined]

    zenml_mod = types.ModuleType("zenml")

    def _step(
        fn: Callable[..., Any] | None = None, **_kwargs: Any
    ) -> Callable[..., Any]:
        return (lambda f: f) if fn is None else fn

    def _get_step_context() -> None:
        raise RuntimeError("Outside ZenML step execution")

    zenml_mod.step = _step  # type: ignore[attr-defined]
    zenml_mod.get_step_context = _get_step_context  # type: ignore[attr-defined]

    llm_twin_mod = types.ModuleType("llm_twin")
    domain_mod = types.ModuleType("llm_twin.domain")
    documents_mod = types.ModuleType("llm_twin.domain.documents")
    documents_mod.MessagesDocument = PipelineMessagesDocument  # type: ignore[attr-defined]
    llm_twin_mod.domain = domain_mod  # type: ignore[attr-defined]
    domain_mod.documents = documents_mod  # type: ignore[attr-defined]

    fakes = {
        "loguru": loguru_mod,
        "zenml": zenml_mod,
        "llm_twin": llm_twin_mod,
        "llm_twin.domain": domain_mod,
        "llm_twin.domain.documents": documents_mod,
    }
    saved = {name: sys.modules.get(name) for name in fakes}
    try:
        sys.modules.update(fakes)
        spec = importlib.util.spec_from_file_location(
            "kifi_knowledge_clean", _CLEAN_PY_PATH
        )
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.clean_messages
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def telegram_to_messages_document(
    dialog_name: str,
    owner_name: str,
    raw_messages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Adapt ``fetch_telegram_history()`` output into ``MessagesDocument`` payload.

    Args:
        dialog_name: Display name of the Telegram dialog/contact.
        owner_name: Display name or username of the authenticated user.
        raw_messages: List of normalized messages from ``fetch_telegram_history``.

    Returns:
        Dictionary with ``participant_name`` and ``messages`` formatted for
        ``clean_messages``.
    """
    converted: list[dict[str, Any]] = []
    for msg in raw_messages:
        ts_str = msg.get("timestamp")
        text = msg.get("text")
        if not ts_str or not text:
            continue
        ts_ms = int(datetime.fromisoformat(ts_str).timestamp() * 1000)
        sender = (
            owner_name
            if msg.get("is_me")
            else (dialog_name or str(msg.get("sender_id") or "unknown"))
        )
        converted.append(
            {
                "sender_name": sender,
                "timestamp_ms": ts_ms,
                "content": text,
            }
        )
    return {"participant_name": dialog_name, "messages": converted}


def reddit_pms_to_messages_documents(
    owner_username: str,
    raw_pms: list[dict[str, Any]],
) -> list[tuple[str, dict[str, Any]]]:
    """Group ``fetch_reddit_pms()`` output by ``thread_id`` for ``clean_messages``.

    Args:
        owner_username: Reddit username of the authenticated user.
        raw_pms: List of normalized PM dicts returned by ``fetch_reddit_pms``.

    Returns:
        List of ``(thread_id, document_dict)`` pairs ready for ``clean_messages``.
    """
    by_thread: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pm in raw_pms:
        by_thread[pm["thread_id"]].append(pm)

    docs: list[tuple[str, dict[str, Any]]] = []
    for thread_id, thread_messages in by_thread.items():
        participant = next(
            (
                (pm["dest"] if pm["is_me"] else pm["author"])
                for pm in thread_messages
                if (pm["dest"] if pm["is_me"] else pm["author"])
            ),
            "unknown",
        )
        converted = [
            {
                "sender_name": pm["author"]
                or (owner_username if pm["is_me"] else participant),
                "timestamp_ms": int(pm["created_utc"] * 1000),
                "content": pm["body"],
            }
            for pm in thread_messages
            if pm.get("body")
        ]
        docs.append(
            (thread_id, {"participant_name": participant, "messages": converted})
        )
    return docs


def forward_to_rag_pipeline(
    documents: list[dict[str, Any]],
    metadata_list: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Run ``knowledge_pipeline`` cleaning/debouncing and prepare chunks for vector indexing.

    No extracted message bodies are ever stored in PostgreSQL.

    Args:
        documents: Adapted ``MessagesDocument`` dictionaries.
        metadata_list: Per-document metadata dicts containing ``user_id``,
            ``persona_id``, ``platform``, and ``chat_id``/``thread_id``.

    Returns:
        List of cleaned document + metadata bundles ready for downstream
        chunking and vector DB embedding.
    """
    if not documents:
        return []

    clean_fn = _load_clean_messages_fn()
    doc_objects = [
        PipelineMessagesDocument(
            participant_name=doc["participant_name"],
            messages=copy.deepcopy(doc["messages"]),
        )
        for doc in documents
    ]

    if clean_fn is not None:
        cleaned_objects = clean_fn(doc_objects)
    else:
        logger.warning(
            "knowledge_pipeline clean_messages module not found; skipping clean step"
        )
        cleaned_objects = doc_objects

    # Map cleaned docs back to metadata using participant_name order; clean_messages
    # may filter out documents with >2 senders or <100 messages.
    meta_by_participant: dict[str, list[dict[str, str]]] = defaultdict(list)
    for doc, meta in zip(documents, metadata_list, strict=False):
        meta_by_participant[doc["participant_name"]].append(meta)

    prepared: list[dict[str, Any]] = []
    for cleaned in cleaned_objects:
        candidates = meta_by_participant.get(cleaned.participant_name) or [{}]
        meta = candidates.pop(0) if candidates else {}
        prepared.append(
            {
                "id": cleaned.id,
                "participant_name": cleaned.participant_name,
                "messages": cleaned.messages,
                "metadata": meta,
            }
        )

    logger.info(
        "Forwarded %d cleaned document(s) out of %d raw document(s) to RAG pipeline",
        len(prepared),
        len(documents),
    )
    return prepared


async def ingest_telegram_dialogs(
    *,
    session_string: str,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    owner_name: str,
    dialogs: list[dict[str, Any]],
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Extract Telegram dialog histories and forward them to the RAG pipeline."""
    documents: list[dict[str, Any]] = []
    metadata_list: list[dict[str, str]] = []

    for dialog in dialogs:
        if dialog.get("is_group") and not dialog.get("is_user", False):
            # Per integrations/README.md, group chats go to Group Chat Summarizer,
            # not the 1-on-1 persona style-training pipeline.
            logger.info(
                "Skipping group dialog %s for 1-on-1 style ingestion", dialog["chat_id"]
            )
            continue

        raw_messages = await fetch_telegram_history(
            session_string=session_string,
            chat_id=int(dialog["chat_id"]),
            limit=limit,
        )
        doc = telegram_to_messages_document(
            dialog_name=str(dialog["name"]),
            owner_name=owner_name,
            raw_messages=raw_messages,
        )
        if not doc["messages"]:
            continue

        documents.append(doc)
        metadata_list.append(
            {
                "user_id": str(user_id),
                "persona_id": str(persona_id),
                "platform": "telegram",
                "chat_id": str(dialog["chat_id"]),
            }
        )

    return forward_to_rag_pipeline(documents, metadata_list)


async def ingest_reddit_pms(
    *,
    access_token: str,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    owner_username: str,
    max_pages: int = 10,
) -> list[dict[str, Any]]:
    """Extract Reddit PM threads and forward them to the RAG pipeline."""
    raw_pms = await fetch_reddit_pms(access_token=access_token, max_pages=max_pages)
    grouped = reddit_pms_to_messages_documents(
        owner_username=owner_username, raw_pms=raw_pms
    )

    documents: list[dict[str, Any]] = []
    metadata_list: list[dict[str, str]] = []
    for thread_id, doc in grouped:
        if not doc["messages"]:
            continue
        documents.append(doc)
        metadata_list.append(
            {
                "user_id": str(user_id),
                "persona_id": str(persona_id),
                "platform": "reddit",
                "thread_id": thread_id,
            }
        )

    return forward_to_rag_pipeline(documents, metadata_list)
