"""Qdrant collection schema for message chunks.

Design
------
* **One shared collection, partitioned by tenant** (Qdrant's recommended
  multitenancy setup) rather than one collection per user: collections are
  heavyweight in Qdrant (own HNSW graph, segments, WAL), so thousands of tiny
  per-user collections waste memory and slow the cluster. ``user_id`` gets a
  keyword index with ``is_tenant=True`` so Qdrant co-locates each tenant's
  points and builds per-tenant HNSW sub-graphs; every read goes through
  :class:`~kifi_knwolegde_pipeline.vector_db.store.TenantScope`, which always
  filters on ``user_id`` *and* ``persona_id``.
* **Vector size comes from the embedding model** (passed in at collection
  creation, never hard-coded); distance is cosine, which is what the
  sentence-transformers family is trained for.
* **Deterministic point ids**: re-running ingestion on the same export updates
  the same points instead of duplicating them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from qdrant_client import models

from kifi_knwolegde_pipeline.domain.chunks import EmbeddedChunk, Tenant

SCHEMA_VERSION = 1

# Fixed namespace for uuid5 point ids. Never change it: it would orphan every point.
POINT_ID_NAMESPACE = uuid.UUID("6f3c2a7e-4b1d-5e8f-9a0b-1c2d3e4f5a6b")


class PayloadField:
    USER_ID = "user_id"
    PERSONA_ID = "persona_id"
    SOURCE_PLATFORM = "source_platform"
    DOCUMENT_ID = "document_id"
    PARTICIPANT_NAME = "participant_name"
    ANCHOR_SENDER = "anchor_sender"
    ANCHOR_TEXT = "anchor_text"
    ANCHOR_TIMESTAMP_MS = "anchor_timestamp_ms"
    REPLY_TEXT = "reply_text"
    REPLY_TIMESTAMP_MS = "reply_timestamp_ms"
    CONTEXT_BEFORE = "context_before"
    CONTEXT_AFTER = "context_after"
    EMBEDDING_MODEL_ID = "embedding_model_id"
    SCHEMA_VERSION = "schema_version"


# Fields every point must carry for isolation to hold.
TENANT_FIELDS = (PayloadField.USER_ID, PayloadField.PERSONA_ID, PayloadField.SOURCE_PLATFORM)

PAYLOAD_INDEXES: dict[str, models.PayloadSchemaParams | models.PayloadSchemaType] = {
    PayloadField.USER_ID: models.KeywordIndexParams(
        type=models.KeywordIndexType.KEYWORD, is_tenant=True
    ),
    PayloadField.PERSONA_ID: models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD),
    PayloadField.SOURCE_PLATFORM: models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD),
    PayloadField.DOCUMENT_ID: models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD),
    PayloadField.ANCHOR_TIMESTAMP_MS: models.IntegerIndexParams(
        type=models.IntegerIndexType.INTEGER, lookup=False, range=True
    ),
}


@dataclass(frozen=True)
class CollectionSpec:
    name: str
    vector_size: int
    distance: models.Distance = models.Distance.COSINE

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("collection name must not be empty")
        if self.vector_size <= 0:
            raise ValueError(f"vector_size must be > 0, got {self.vector_size}")

    def vectors_config(self) -> models.VectorParams:
        return models.VectorParams(size=self.vector_size, distance=self.distance)

    def hnsw_config(self) -> models.HnswConfigDiff:
        # payload_m builds per-tenant graphs; m=0 skips the (useless) global graph,
        # since no query is ever allowed to run across tenants.
        return models.HnswConfigDiff(payload_m=16, m=0)


def chunk_point_id(
    tenant: Tenant, participant_name: str, anchor_sender: str, anchor_timestamp_ms: int
) -> str:
    """Stable id for an anchor: same tenant + conversation + anchor => same point.

    The anchor *text* is deliberately left out, so improving the cleaning rules
    and re-ingesting overwrites the old point instead of leaving a stale twin.
    """
    key = "|".join(
        (
            f"v{SCHEMA_VERSION}",
            tenant.user_id,
            tenant.persona_id,
            tenant.source_platform.value,
            participant_name,
            anchor_sender,
            str(int(anchor_timestamp_ms)),
        )
    )
    return str(uuid.uuid5(POINT_ID_NAMESPACE, key))


def to_payload(embedded: EmbeddedChunk) -> dict:
    chunk = embedded.chunk
    return {
        PayloadField.USER_ID: chunk.tenant.user_id,
        PayloadField.PERSONA_ID: chunk.tenant.persona_id,
        PayloadField.SOURCE_PLATFORM: chunk.tenant.source_platform.value,
        PayloadField.DOCUMENT_ID: chunk.document_id,
        PayloadField.PARTICIPANT_NAME: chunk.participant_name,
        PayloadField.ANCHOR_SENDER: chunk.anchor_sender,
        PayloadField.ANCHOR_TEXT: chunk.anchor_text,
        PayloadField.ANCHOR_TIMESTAMP_MS: chunk.anchor_timestamp_ms,
        PayloadField.REPLY_TEXT: chunk.reply_text,
        PayloadField.REPLY_TIMESTAMP_MS: chunk.reply_timestamp_ms,
        PayloadField.CONTEXT_BEFORE: [m.model_dump() for m in chunk.context_before],
        PayloadField.CONTEXT_AFTER: [m.model_dump() for m in chunk.context_after],
        PayloadField.EMBEDDING_MODEL_ID: embedded.embedding_model_id,
        PayloadField.SCHEMA_VERSION: SCHEMA_VERSION,
    }
