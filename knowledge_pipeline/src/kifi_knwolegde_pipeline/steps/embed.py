"""``embed_chunks``: attach a vector to every chunk (the anchor text is embedded)."""

from __future__ import annotations

from typing import Annotated

from loguru import logger
from zenml import get_step_context, step

from kifi_knwolegde_pipeline import embeddings
from kifi_knwolegde_pipeline.domain.chunks import EmbeddedChunk, MessageChunk


@step
def embed_chunks(chunks: list[MessageChunk]) -> Annotated[list[EmbeddedChunk], "embedded_chunks"]:
    if not chunks:
        logger.info("No chunks to embed.")
        return []

    embedder = embeddings.get_embedder()
    vectors = embedder.embed_documents([c.text_to_embed for c in chunks])
    if len(vectors) != len(chunks):
        raise RuntimeError(f"embedder returned {len(vectors)} vectors for {len(chunks)} chunks")
    for vector in vectors:
        if len(vector) != embedder.dimension:
            raise RuntimeError(f"embedder returned a {len(vector)}-d vector, expected {embedder.dimension}")

    embedded = [
        EmbeddedChunk(chunk=chunk, vector=[float(x) for x in vector], embedding_model_id=embedder.model_id)
        for chunk, vector in zip(chunks, vectors, strict=True)
    ]
    try:
        get_step_context().add_output_metadata(
            output_name="embedded_chunks",
            metadata={
                "num_embedded": len(embedded),
                "embedding_model_id": embedder.model_id,
                "vector_dimension": embedder.dimension,
            },
        )
    except Exception as e:
        logger.warning(f"Failed to add step metadata: {e}")
    return embedded
