"""Text embedding behind a small interface.

The production implementation uses fastembed (ONNX runtime, no torch), installed
with the optional extra::

    uv sync --extra embeddings

It is imported lazily, so the rest of the pipeline (and the tests) work without
it. Swapping to sentence-transformers or a hosted API later means writing one
class that satisfies :class:`Embedder`.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import Protocol, runtime_checkable

from loguru import logger

from kifi_knwolegde_pipeline.settings import Settings, get_settings


@runtime_checkable
class Embedder(Protocol):
    model_id: str

    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    def __init__(self, model_id: str, batch_size: int = 64, cache_dir: str | None = None) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:  # pragma: no cover - depends on the extra
            raise ImportError(
                "fastembed is not installed; run `uv sync --extra embeddings`"
            ) from exc

        self.model_id = model_id
        self.batch_size = batch_size
        logger.info(f"Loading embedding model {model_id!r}")
        self._model = TextEmbedding(model_name=model_id, cache_dir=cache_dir)
        self._dimension = self._lookup_dimension(TextEmbedding, model_id)

    def _lookup_dimension(self, text_embedding_cls, model_id: str) -> int:
        for description in text_embedding_cls.list_supported_models():
            if description.get("model") == model_id and description.get("dim"):
                return int(description["dim"])
        return len(self.embed_query("dimension probe"))

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        return [vector.tolist() for vector in self._model.embed(list(texts), batch_size=self.batch_size)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()


@lru_cache(maxsize=4)
def _cached_embedder(model_id: str, batch_size: int, cache_dir: str | None) -> FastEmbedEmbedder:
    return FastEmbedEmbedder(model_id, batch_size=batch_size, cache_dir=cache_dir)


def get_embedder(settings: Settings | None = None) -> Embedder:
    """Process-wide embedder for the configured model (loaded once)."""
    settings = settings or get_settings()
    return _cached_embedder(
        settings.embedding_model_id, settings.embedding_batch_size, settings.embedding_cache_dir
    )
