from zenml import pipeline

from kifi_knwolegde_pipeline.steps.chunk import chunk_messages
from kifi_knwolegde_pipeline.steps.clean import clean_messages
from kifi_knwolegde_pipeline.steps.embed import embed_chunks
from kifi_knwolegde_pipeline.steps.load import load_to_vector_db

# TODO(data-warehouse ticket): this step does not exist yet in this repo.
from kifi_knwolegde_pipeline.steps.query_data_warehouse import query_data_warehouse


@pipeline
def feature_engineering(
    user_name: str,
    user_id: str,
    persona_id: str,
    source_platform: str,
    wait_for: str | list[str] | None = None,
) -> list[str]:
    """Raw chats -> cleaned -> anchor/reply chunks -> embeddings -> Qdrant.

    ``user_name`` is the owner's display name in the export (used to recognise
    their replies); ``user_id`` / ``persona_id`` / ``source_platform`` are the
    backend ids stamped on every vector for tenant isolation.
    """
    raw_messages = query_data_warehouse([user_name])
    cleaned_documents = clean_messages(raw_messages)
    chunks = chunk_messages(
        cleaned_documents,
        owner_name=user_name,
        user_id=user_id,
        persona_id=persona_id,
        source_platform=source_platform,
    )
    embedded_chunks = embed_chunks(chunks)
    return load_to_vector_db(embedded_chunks)
