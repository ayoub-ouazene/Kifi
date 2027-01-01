"""Adapters and background bridge from Telegram/Reddit/ZIP to data_warehouse and RAG."""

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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from sqlalchemy import Integer, cast, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import Account, Message, Persona, SourcePlatform
from db.session import AsyncSessionLocal
from ingestion.zip_parser import extract_zip_messages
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


class PersonaNotFoundError(Exception):
    """Raised when the target persona does not exist or does not belong to the user."""


class PipelineMessagesDocument:
    """In-memory document matching ``llm_twin.domain.documents.MessagesDocument``.

    Carries per-document ``metadata`` directly on the object so mojibake
    repairs inside ``clean_messages()`` never break metadata association.
    """

    def __init__(
        self,
        *,
        participant_name: str,
        messages: list[dict[str, Any]],
        id: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> None:
        """Initialize a messages document for the cleaning pipeline."""
        self.id = id
        self.participant_name = participant_name
        self.messages = messages
        self.metadata: dict[str, str] = metadata or {}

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


def _fix_mojibake_local(text: str) -> str:
    """Repair latin-1/cp1252-over-UTF-8 mojibake for owner matching."""
    for encoding in ("cp1252", "latin-1"):
        try:
            return text.encode(encoding).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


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


def clean_documents_for_pipeline(
    documents: list[dict[str, Any]],
    metadata_list: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Run ``knowledge_pipeline.steps.clean.clean_messages`` while preserving metadata.

    Args:
        documents: Adapted ``MessagesDocument`` dictionaries.
        metadata_list: Per-document metadata dicts containing ``user_id``,
            ``persona_id``, ``platform``, and ``conversation_id`` / ``chat_id`` / ``thread_id``.

    Returns:
        List of cleaned document + metadata bundles.
    """
    if not documents:
        return []

    clean_fn = _load_clean_messages_fn()
    doc_objects = [
        PipelineMessagesDocument(
            participant_name=doc["participant_name"],
            messages=copy.deepcopy(doc["messages"]),
            metadata=dict(meta),
        )
        for doc, meta in zip(documents, metadata_list, strict=True)
    ]

    if clean_fn is not None:
        cleaned_objects = clean_fn(doc_objects)
    else:
        logger.warning(
            "knowledge_pipeline clean_messages module not found; skipping clean step"
        )
        cleaned_objects = doc_objects

    return [
        {
            "id": cleaned.id,
            "participant_name": cleaned.participant_name,
            "messages": cleaned.messages,
            "metadata": getattr(cleaned, "metadata", {}),
        }
        for cleaned in cleaned_objects
    ]


def forward_to_rag_pipeline(
    documents: list[dict[str, Any]],
    metadata_list: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Clean documents via ``clean_messages()`` and prepare bundles for RAG indexing.

    Args:
        documents: Adapted ``MessagesDocument`` dictionaries.
        metadata_list: Per-document metadata dicts.

    Returns:
        List of cleaned document + metadata bundles ready for chunking/embedding.
    """
    prepared = clean_documents_for_pipeline(documents, metadata_list)
    logger.info(
        "Prepared %d cleaned document(s) out of %d raw document(s) for RAG",
        len(prepared),
        len(documents),
    )
    return prepared


async def verify_persona_ownership(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> Persona:
    """Ensure *persona_id* exists and belongs to *user_id*.

    Raises:
        PersonaNotFoundError: If missing or owned by another user.
    """
    persona = await session.scalar(
        select(Persona).where(Persona.id == persona_id, Persona.user_id == user_id)
    )
    if persona is None:
        raise PersonaNotFoundError("Persona not found for this user")
    return persona


async def save_cleaned_to_data_warehouse(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    platform: SourcePlatform,
    acc_name: str,
    owner_name: str,
    cleaned_bundles: list[dict[str, Any]],
    is_selected_default: bool = True,
) -> dict[str, Any]:
    """Persist cleaned messages into PostgreSQL ``data_warehouse`` (``Message``).

    Args:
        session: Active async SQLAlchemy session.
        user_id: Owner user UUID.
        persona_id: Target persona UUID.
        platform: Source platform enum.
        acc_name: Account label for the ``Account`` row.
        owner_name: Sender display name representing the Kifi user.
        cleaned_bundles: Cleaned documents produced by ``clean_documents_for_pipeline``.
        is_selected_default: Default ``is_selected`` flag for new rows.

    Returns:
        Summary dictionary with ``account_id``, ``conversations_saved``, and
        ``messages_saved``.
    """
    await verify_persona_ownership(session, user_id, persona_id)

    account = await session.scalar(
        select(Account).where(
            Account.persona_id == persona_id,
            Account.source == platform,
            Account.acc_name == acc_name,
        )
    )
    if account is None:
        account = Account(
            persona_id=persona_id,
            source=platform,
            acc_name=acc_name,
        )
        session.add(account)
        await session.flush()

    repaired_owner = _fix_mojibake_local(owner_name)
    conversations_saved = 0
    messages_saved = 0

    for bundle in cleaned_bundles:
        meta = bundle.get("metadata") or {}
        conversation_id = str(
            meta.get("conversation_id")
            or meta.get("chat_id")
            or meta.get("thread_id")
            or bundle.get("participant_name")
            or "default"
        )
        await session.execute(
            delete(Message).where(
                Message.acc_id == account.acc_id,
                Message.conversation_id == conversation_id,
            )
        )

        rows: list[Message] = []
        for msg in bundle.get("messages", []):
            sender_name = str(msg.get("sender_name") or "unknown")
            ts_ms = int(msg["timestamp_ms"])
            rows.append(
                Message(
                    acc_id=account.acc_id,
                    conversation_id=conversation_id,
                    sender_name=sender_name,
                    is_from_user=(sender_name == repaired_owner),
                    message=str(msg["content"]),
                    sent_at=datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC),
                    is_selected=is_selected_default,
                )
            )
        if rows:
            session.add_all(rows)
            conversations_saved += 1
            messages_saved += len(rows)

    await session.commit()
    return {
        "account_id": str(account.acc_id),
        "conversations_saved": conversations_saved,
        "messages_saved": messages_saved,
    }


async def list_warehouse_conversations(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """List cleaned conversations stored in ``data_warehouse`` for user selection."""
    await verify_persona_ownership(session, user_id, persona_id)

    stmt = (
        select(
            Account.source,
            Message.conversation_id,
            func.count(Message.message_id).label("message_count"),
            func.min(cast(Message.is_selected, Integer)).label("all_selected"),
            func.min(Message.sent_at).label("first_message_at"),
            func.max(Message.sent_at).label("last_message_at"),
        )
        .join(Account, Message.acc_id == Account.acc_id)
        .join(Persona, Account.persona_id == Persona.id)
        .where(Persona.user_id == user_id, Persona.id == persona_id)
        .group_by(Account.source, Message.conversation_id)
        .order_by(func.max(Message.sent_at).desc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        {
            "platform": row.source.value
            if isinstance(row.source, SourcePlatform)
            else str(row.source),
            "conversation_id": row.conversation_id,
            "message_count": int(row.message_count),
            "is_selected": bool(row.all_selected),
            "first_message_at": row.first_message_at,
            "last_message_at": row.last_message_at,
        }
        for row in rows
    ]


async def update_conversation_selection(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    conversation_ids: list[str],
    is_selected: bool,
) -> int:
    """Update ``Message.is_selected`` for specific conversations in ``data_warehouse``."""
    await verify_persona_ownership(session, user_id, persona_id)
    if not conversation_ids:
        return 0

    acc_ids_stmt = select(Account.acc_id).where(Account.persona_id == persona_id)
    acc_ids = list((await session.scalars(acc_ids_stmt)).all())
    if not acc_ids:
        return 0

    stmt = select(Message).where(
        Message.acc_id.in_(acc_ids),
        Message.conversation_id.in_(conversation_ids),
    )
    rows = (await session.scalars(stmt)).all()
    for row in rows:
        row.is_selected = is_selected
    await session.commit()
    return len(rows)


async def push_selected_to_rag(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """Load only ``is_selected=True`` cleaned conversations and forward to RAG."""
    await verify_persona_ownership(session, user_id, persona_id)

    stmt = (
        select(Account.source, Message)
        .join(Account, Message.acc_id == Account.acc_id)
        .join(Persona, Account.persona_id == Persona.id)
        .where(
            Persona.user_id == user_id,
            Persona.id == persona_id,
            Message.is_selected.is_(True),
        )
        .order_by(Message.sent_at.asc(), Message.message_id.asc())
    )
    results = (await session.execute(stmt)).all()

    grouped: dict[tuple[str, str], list[Message]] = defaultdict(list)
    for source, msg in results:
        platform = source.value if isinstance(source, SourcePlatform) else str(source)
        grouped[(platform, msg.conversation_id)].append(msg)

    rag_payloads: list[dict[str, Any]] = []
    for (platform, conv_id), msgs in grouped.items():
        rag_payloads.append(
            {
                "metadata": {
                    "user_id": str(user_id),
                    "persona_id": str(persona_id),
                    "platform": platform,
                    "conversation_id": conv_id,
                },
                "messages": [
                    {
                        "sender_name": m.sender_name,
                        "is_from_user": m.is_from_user,
                        "content": m.message,
                        "timestamp_ms": int(
                            (
                                m.sent_at.replace(tzinfo=UTC)
                                if m.sent_at.tzinfo is None
                                else m.sent_at
                            ).timestamp()
                            * 1000
                        ),
                    }
                    for m in msgs
                ],
            }
        )

    logger.info(
        "Forwarded %d selected conversation(s) for persona %s to RAG pipeline",
        len(rag_payloads),
        persona_id,
    )
    return rag_payloads


async def index_selected_conversations(
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
) -> dict[str, int]:
    """Build the selected-conversation RAG indexing payload in a worker session.

    Args:
        user_id: UUID of the persona owner.
        persona_id: UUID of the persona whose selected conversations are indexed.
        session_factory: Async session factory for the background worker.

    Returns:
        Dictionary with ``conversations_indexed`` and ``messages_indexed``.
    """
    async with session_factory() as session:
        bundles = await push_selected_to_rag(
            session,
            user_id=user_id,
            persona_id=persona_id,
        )

    total_messages = sum(len(bundle["messages"]) for bundle in bundles)
    logger.info(
        "Indexed %d conversation(s) (%d messages) for persona %s",
        len(bundles),
        total_messages,
        persona_id,
    )
    return {
        "conversations_indexed": len(bundles),
        "messages_indexed": total_messages,
    }


async def ingest_telegram_dialogs(
    *,
    session_string: str,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    owner_name: str,
    dialogs: list[dict[str, Any]],
    limit: int = 500,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
) -> dict[str, Any]:
    """Extract 1-on-1 Telegram chats, clean them, and save to ``data_warehouse``."""
    documents: list[dict[str, Any]] = []
    metadata_list: list[dict[str, str]] = []

    for dialog in dialogs:
        if not dialog.get("is_user", False):
            # Skip group chats and broadcast channels for 1-on-1 persona style training.
            logger.info(
                "Skipping non-user Telegram dialog %s for 1-on-1 style ingestion",
                dialog["chat_id"],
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
                "conversation_id": str(dialog["chat_id"]),
                "chat_id": str(dialog["chat_id"]),
            }
        )

    cleaned_bundles = clean_documents_for_pipeline(documents, metadata_list)
    if not cleaned_bundles:
        return {"account_id": None, "conversations_saved": 0, "messages_saved": 0}

    async with session_factory() as session:
        return await save_cleaned_to_data_warehouse(
            session,
            user_id=user_id,
            persona_id=persona_id,
            platform=SourcePlatform.telegram,
            acc_name=owner_name,
            owner_name=owner_name,
            cleaned_bundles=cleaned_bundles,
        )


async def ingest_reddit_pms(
    *,
    access_token: str,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    owner_username: str,
    max_pages: int = 10,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
) -> dict[str, Any]:
    """Extract Reddit PM threads, clean them, and save to ``data_warehouse``."""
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
                "conversation_id": thread_id,
                "thread_id": thread_id,
            }
        )

    cleaned_bundles = clean_documents_for_pipeline(documents, metadata_list)
    if not cleaned_bundles:
        return {"account_id": None, "conversations_saved": 0, "messages_saved": 0}

    async with session_factory() as session:
        return await save_cleaned_to_data_warehouse(
            session,
            user_id=user_id,
            persona_id=persona_id,
            platform=SourcePlatform.reddit,
            acc_name=owner_username,
            owner_name=owner_username,
            cleaned_bundles=cleaned_bundles,
        )


async def ingest_zip_archive(
    session: AsyncSession,
    *,
    zip_bytes: bytes,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    owner_name: str,
    acc_name: str | None = None,
) -> dict[str, Any]:
    """Extract ZIP messages, clean via ``clean_messages()``, and store in ``data_warehouse``."""
    await verify_persona_ownership(session, user_id, persona_id)
    platform_str, extracted, warnings = extract_zip_messages(zip_bytes)
    platform = SourcePlatform(platform_str)

    documents: list[dict[str, Any]] = []
    metadata_list: list[dict[str, str]] = []
    for conv in extracted:
        documents.append({"participant_name": conv.title, "messages": conv.messages})
        metadata_list.append(
            {
                "user_id": str(user_id),
                "persona_id": str(persona_id),
                "platform": platform_str,
                "conversation_id": conv.conversation_id,
            }
        )

    cleaned_bundles = clean_documents_for_pipeline(documents, metadata_list)
    if not cleaned_bundles:
        return {
            "platform": platform_str,
            "account_id": None,
            "conversations_saved": 0,
            "messages_saved": 0,
            "warnings": warnings,
        }

    saved = await save_cleaned_to_data_warehouse(
        session,
        user_id=user_id,
        persona_id=persona_id,
        platform=platform,
        acc_name=acc_name or owner_name,
        owner_name=owner_name,
        cleaned_bundles=cleaned_bundles,
    )
    return {
        "platform": platform_str,
        **saved,
        "warnings": warnings,
    }
