"""Text embedding behind a small interface.

The production implementation follows the llm_twin reference
(``lessons/demos/llm_twin``): a Hugging Face encoder (``81melody/algerianDeBERTa``
by default, trained on Algerian dialect), run with transformers + torch, and
**mean pooling** of the last hidden state over the attention mask (padding
tokens are left out of the average). Installed with the optional extra::

    uv sync --extra embeddings

One deliberate difference from the reference: the reference L2-normalises the
query vector but not the ingested ones. Here both are normalised, so stored
and query vectors live in the same space. With the collection's cosine
distance the ranking is identical either way (Qdrant normalises cosine
vectors on insert), so this changes nothing for search.

torch/transformers are imported lazily, so the rest of the pipeline (and the
tests) work without them. Swapping models means writing one class that
satisfies :class:`Embedder`.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import Protocol, runtime_checkable

from loguru import logger

from kifi_knwolegde_pipeline.settings import Settings, get_settings

# Same truncation as the reference; algerianDeBERTa has 512 position embeddings.
MAX_LENGTH = 512


@runtime_checkable
class Embedder(Protocol):
    model_id: str

    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def mean_pooling(last_hidden_state, attention_mask):
    """Average token embeddings, counting only real (non-padding) tokens.

    Same computation as llm_twin's ``_mean_pooling``: mask out padding, sum,
    divide by the number of real tokens (clamped to avoid dividing by zero).
    """
    import torch

    mask = attention_mask.unsqueeze(-1).expand(last_hidden_state.size()).float()
    summed = torch.sum(last_hidden_state * mask, dim=1)
    counts = torch.clamp(mask.sum(dim=1), min=1e-9)
    return summed / counts


class TransformersMeanPoolingEmbedder:
    """Hugging Face encoder + attention-masked mean pooling (the llm_twin technique)."""

    def __init__(
        self,
        model_id: str,
        batch_size: int = 64,
        cache_dir: str | None = None,
        max_length: int = MAX_LENGTH,
    ) -> None:
        try:
            import torch  # noqa: F401
            from transformers import AutoModel, AutoTokenizer
        except ImportError as exc:  # pragma: no cover - depends on the extra
            raise ImportError(
                "torch/transformers are not installed; run `uv sync --extra embeddings`"
            ) from exc

        self.model_id = model_id
        self.batch_size = batch_size
        self.max_length = max_length
        logger.info(f"Loading tokenizer and model {model_id!r}")
        self._tokenizer = AutoTokenizer.from_pretrained(model_id, cache_dir=cache_dir)
        self._model = AutoModel.from_pretrained(model_id, cache_dir=cache_dir)
        self._model.eval()
        # The pooled vector has one value per hidden unit (512 for algerianDeBERTa).
        self._dimension = int(self._model.config.hidden_size)

    @property
    def dimension(self) -> int:
        return self._dimension

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        import torch
        import torch.nn.functional as F

        encoded = self._tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=self.max_length,
            return_tensors="pt",
        )
        with torch.no_grad():
            output = self._model(**encoded)
        pooled = mean_pooling(output.last_hidden_state, encoded["attention_mask"])
        return F.normalize(pooled, p=2, dim=1).tolist()

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        texts = list(texts)
        if not texts:
            return []
        vectors: list[list[float]] = []
        num_batches = (len(texts) + self.batch_size - 1) // self.batch_size
        for start in range(0, len(texts), self.batch_size):
            logger.info(f"Embedding batch {start // self.batch_size + 1}/{num_batches}")
            vectors.extend(self._embed_batch(texts[start : start + self.batch_size]))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed_batch([text])[0]


@lru_cache(maxsize=4)
def _cached_embedder(model_id: str, batch_size: int, cache_dir: str | None) -> TransformersMeanPoolingEmbedder:
    return TransformersMeanPoolingEmbedder(model_id, batch_size=batch_size, cache_dir=cache_dir)


def get_embedder(settings: Settings | None = None) -> Embedder:
    """Process-wide embedder for the configured model (loaded once)."""
    settings = settings or get_settings()
    return _cached_embedder(
        settings.embedding_model_id, settings.embedding_batch_size, settings.embedding_cache_dir
    )
