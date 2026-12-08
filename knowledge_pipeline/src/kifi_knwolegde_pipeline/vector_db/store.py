"""Tenant-isolated access to the message-chunk collection.

Isolation rules enforced here:

* Every read/delete/count takes a :class:`TenantScope`; there is no method that
  queries the collection without one, and the scope always filters on both
  ``user_id`` and ``persona_id``.
* Search results are re-checked against the scope before being returned
  (defence in depth: a bad filter must fail loudly, not leak data).
* The collection is never recreated: an existing collection with a different
  vector size or distance raises instead of being wiped.
"""

from __future__ import annotations

from collections.abc import Sequence

from loguru import logger
from pydantic import BaseModel, ConfigDict, field_validator
from qdrant_client import QdrantClient, models

from kifi_knwolegde_pipeline.domain.chunks import EmbeddedChunk, SourcePlatform
from kifi_knwolegde_pipeline.settings import Settings, get_settings
from kifi_knwolegde_pipeline.vector_db.schema import (
    PAYLOAD_INDEXES,
    CollectionSpec,
    PayloadField,
    chunk_point_id,
    to_payload,
)


class CollectionSchemaMismatch(RuntimeError):
    """The live collection does not match the embedding model in use."""


class TenantIsolationError(RuntimeError):
    """A point outside the requested tenant scope was about to be returned."""


class TenantScope(BaseModel):
    """The only way to read from the store: one user's one persona."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    persona_id: str
    source_platform: SourcePlatform | None = None

    @field_validator("user_id", "persona_id", mode="before")
    @classmethod
    def _non_blank(cls, value, info):
        value = "" if value is None else str(value).strip()
        if not value:
            raise ValueError(f"{info.field_name} is required to scope a vector query")
        return value

    def to_filter(self) -> models.Filter:
        must: list[models.Condition] = [
            models.FieldCondition(key=PayloadField.USER_ID, match=models.MatchValue(value=self.user_id)),
            models.FieldCondition(
                key=PayloadField.PERSONA_ID, match=models.MatchValue(value=self.persona_id)
            ),
        ]
        if self.source_platform is not None:
            must.append(
                models.FieldCondition(
                    key=PayloadField.SOURCE_PLATFORM,
                    match=models.MatchValue(value=self.source_platform.value),
                )
            )
        return models.Filter(must=must)

    def contains(self, payload: dict | None) -> bool:
        payload = payload or {}
        if payload.get(PayloadField.USER_ID) != self.user_id:
            return False
        if payload.get(PayloadField.PERSONA_ID) != self.persona_id:
            return False
        if self.source_platform is not None:
            return payload.get(PayloadField.SOURCE_PLATFORM) == self.source_platform.value
        return True


class QdrantVectorStore:
    def __init__(self, client: QdrantClient, collection_name: str) -> None:
        self.client = client
        self.collection_name = collection_name
        self._vector_size: int | None = None

    # -- collection management ---------------------------------------------
    def ensure_collection(self, vector_size: int) -> CollectionSpec:
        """Create the collection + payload indexes if needed; validate otherwise."""
        spec = CollectionSpec(name=self.collection_name, vector_size=vector_size)

        if not self.client.collection_exists(spec.name):
            logger.info(f"Creating Qdrant collection {spec.name!r} (size={spec.vector_size}, {spec.distance})")
            self.client.create_collection(
                collection_name=spec.name,
                vectors_config=spec.vectors_config(),
                hnsw_config=spec.hnsw_config(),
            )
        else:
            self._check_existing(spec)

        for field, schema in PAYLOAD_INDEXES.items():
            # Idempotent on a server; a no-op (with a warning) in local/in-memory mode.
            self.client.create_payload_index(
                collection_name=spec.name, field_name=field, field_schema=schema, wait=True
            )

        self._vector_size = spec.vector_size
        return spec

    def _check_existing(self, spec: CollectionSpec) -> None:
        params = self.client.get_collection(spec.name).config.params.vectors
        if not isinstance(params, models.VectorParams):
            raise CollectionSchemaMismatch(
                f"Collection {spec.name!r} uses named vectors; expected a single unnamed vector"
            )
        if params.size != spec.vector_size or params.distance != spec.distance:
            raise CollectionSchemaMismatch(
                f"Collection {spec.name!r} has size={params.size}, distance={params.distance}; "
                f"the embedding model needs size={spec.vector_size}, distance={spec.distance}. "
                "Use a new collection name (KIFI_QDRANT_COLLECTION) for a new model."
            )

    # -- writes --------------------------------------------------------------
    def upsert(self, embedded_chunks: Sequence[EmbeddedChunk], batch_size: int = 128) -> list[str]:
        if not embedded_chunks:
            return []
        if self._vector_size is None:
            raise RuntimeError("call ensure_collection() before upsert()")

        points: list[models.PointStruct] = []
        for embedded in embedded_chunks:
            chunk = embedded.chunk
            if len(embedded.vector) != self._vector_size:
                raise ValueError(
                    f"chunk {chunk.chunk_id}: vector has {len(embedded.vector)} dims, "
                    f"collection expects {self._vector_size}"
                )
            expected_id = chunk_point_id(
                chunk.tenant, chunk.participant_name, chunk.anchor_sender, chunk.anchor_timestamp_ms
            )
            if chunk.chunk_id != expected_id:
                raise ValueError(f"chunk {chunk.chunk_id}: id is not the deterministic id {expected_id}")
            points.append(
                models.PointStruct(id=chunk.chunk_id, vector=list(embedded.vector), payload=to_payload(embedded))
            )

        for start in range(0, len(points), batch_size):
            self.client.upsert(
                collection_name=self.collection_name, points=points[start : start + batch_size], wait=True
            )
        logger.info(f"Upserted {len(points)} point(s) into {self.collection_name!r}")
        return [str(p.id) for p in points]

    def delete_scope(self, scope: TenantScope) -> None:
        """Remove every point of one persona (account deletion, full re-ingest)."""
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(filter=scope.to_filter()),
            wait=True,
        )

    # -- reads ---------------------------------------------------------------
    def search(
        self, query_vector: Sequence[float], scope: TenantScope, limit: int = 5
    ) -> list[models.ScoredPoint]:
        if not isinstance(scope, TenantScope):
            raise TypeError("search() requires a TenantScope")
        points = self.client.query_points(
            collection_name=self.collection_name,
            query=list(query_vector),
            query_filter=scope.to_filter(),
            limit=limit,
            with_payload=True,
        ).points
        for point in points:
            if not scope.contains(point.payload):
                raise TenantIsolationError(f"point {point.id} is outside {scope!r}")
        return points

    def count(self, scope: TenantScope) -> int:
        return self.client.count(
            collection_name=self.collection_name, count_filter=scope.to_filter(), exact=True
        ).count


def get_qdrant_client(settings: Settings | None = None) -> QdrantClient:
    settings = settings or get_settings()
    if settings.qdrant_url == ":memory:":
        return QdrantClient(location=":memory:")
    return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=60)


def get_vector_store(settings: Settings | None = None) -> QdrantVectorStore:
    settings = settings or get_settings()
    return QdrantVectorStore(get_qdrant_client(settings), settings.qdrant_collection)
