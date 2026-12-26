"""``load_to_vector_db``: idempotent upsert of embedded chunks into Qdrant."""

from __future__ import annotations

from typing import Annotated

from loguru import logger
from zenml import get_step_context, step

from kifi_knwolegde_pipeline import settings as settings_module
from kifi_knwolegde_pipeline import vector_db
from kifi_knwolegde_pipeline.domain.chunks import EmbeddedChunk


@step
def load_to_vector_db(
    embedded_chunks: list[EmbeddedChunk],
) -> Annotated[list[str], "upserted_point_ids"]:
    if not embedded_chunks:
        logger.info("No embedded chunks to load.")
        return []

    model_ids = {c.embedding_model_id for c in embedded_chunks}
    sizes = {len(c.vector) for c in embedded_chunks}
    if len(model_ids) != 1 or len(sizes) != 1:
        raise ValueError(f"mixed embedding models/sizes in one load: {model_ids}, {sizes}")

    settings = settings_module.get_settings()
    store = vector_db.get_vector_store(settings)
    spec = store.ensure_collection(vector_size=sizes.pop())
    point_ids = store.upsert(embedded_chunks, batch_size=settings.qdrant_upsert_batch_size)

    try:
        get_step_context().add_output_metadata(
            output_name="upserted_point_ids",
            metadata={
                "num_points": len(point_ids),
                "qdrant_collection": spec.name,
                "vector_dimension": spec.vector_size,
                "embedding_model_id": model_ids.pop(),
            },
        )
    except Exception as e:
        logger.warning(f"Failed to add step metadata: {e}")
    return point_ids
