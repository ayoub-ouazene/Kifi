"""Runtime configuration for the vector store and the embedding model.

Everything is read from environment variables (prefix ``KIFI_``) so that no
secret ever lives in the repository. See ``knowledge_pipeline/.env.example``.

=============================  ==========================================================
Variable                       Meaning
=============================  ==========================================================
KIFI_QDRANT_URL                Qdrant endpoint, e.g. ``http://localhost:6333``.
                               ``:memory:`` gives an in-process store (tests, demos).
KIFI_QDRANT_API_KEY            Qdrant Cloud API key (optional for a local Qdrant).
KIFI_QDRANT_COLLECTION         Collection holding the message chunks.
KIFI_QDRANT_UPSERT_BATCH_SIZE  Points per upsert request.
KIFI_EMBEDDING_MODEL_ID        Hugging Face encoder id (mean-pooled). Changing it can change
                               the vector size, so it also needs a new collection name.
KIFI_EMBEDDING_BATCH_SIZE      Texts per embedding batch.
KIFI_EMBEDDING_CACHE_DIR       Where model weights are cached (optional; default is the
                               Hugging Face cache, ~/.cache/huggingface).
=============================  ==========================================================
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

ENV_PREFIX = "KIFI_"

DEFAULT_QDRANT_URL = "http://localhost:6333"
DEFAULT_COLLECTION = "kifi_message_chunks"
# DeBERTa-v2 trained on Algerian dialect (Darija, Arabic and Latin script), 512-d,
# ~0.23 GB. Same model as the llm_twin reference.
DEFAULT_EMBEDDING_MODEL_ID = "81melody/algerianDeBERTa"


def _positive_int(name: str, raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{ENV_PREFIX}{name} must be an integer, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{ENV_PREFIX}{name} must be > 0, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    qdrant_url: str = DEFAULT_QDRANT_URL
    qdrant_api_key: str | None = None
    qdrant_collection: str = DEFAULT_COLLECTION
    qdrant_upsert_batch_size: int = 128
    embedding_model_id: str = DEFAULT_EMBEDDING_MODEL_ID
    embedding_batch_size: int = 64
    embedding_cache_dir: str | None = None

    def __repr__(self) -> str:  # never print the API key in logs
        key = "***" if self.qdrant_api_key else None
        return (
            f"Settings(qdrant_url={self.qdrant_url!r}, qdrant_api_key={key!r}, "
            f"qdrant_collection={self.qdrant_collection!r}, "
            f"embedding_model_id={self.embedding_model_id!r})"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def get(name: str) -> str | None:
            value = env.get(ENV_PREFIX + name)
            return value.strip() if value and value.strip() else None

        kwargs: dict = {}
        for name, field in (
            ("QDRANT_URL", "qdrant_url"),
            ("QDRANT_API_KEY", "qdrant_api_key"),
            ("QDRANT_COLLECTION", "qdrant_collection"),
            ("EMBEDDING_MODEL_ID", "embedding_model_id"),
            ("EMBEDDING_CACHE_DIR", "embedding_cache_dir"),
        ):
            if (value := get(name)) is not None:
                kwargs[field] = value
        for name, field in (
            ("QDRANT_UPSERT_BATCH_SIZE", "qdrant_upsert_batch_size"),
            ("EMBEDDING_BATCH_SIZE", "embedding_batch_size"),
        ):
            if (value := get(name)) is not None:
                kwargs[field] = _positive_int(name, value)
        return cls(**kwargs)


def get_settings() -> Settings:
    """Settings for the current process (re-read each call: cheap, and test friendly)."""
    return Settings.from_env()
