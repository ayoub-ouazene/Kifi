"""Find the persona's past exchanges closest to the incoming message.

llm_twin's ``Retrieval_Repository`` embeds the incoming message and searches
the whole collection (one owner). Kifi has many users, so the search always
goes through a :class:`~kifi_knwolegde_pipeline.vector_db.TenantScope`
(``user_id`` + ``persona_id``); there is no unscoped path.
"""

from __future__ import annotations

from collections.abc import Sequence

from kifi_knwolegde_pipeline.embeddings import Embedder
from kifi_knwolegde_pipeline.vector_db import QdrantVectorStore, TenantScope

# Fetch more than the prompt shows: select_examples() drops duplicates and
# examples that break the persona's rules.
OVERFETCH = 3


def retrieve_examples(
    *,
    store: QdrantVectorStore,
    embedder: Embedder,
    scope: TenantScope,
    incoming: Sequence[str],
    limit: int = 5,
):
    """Scored points for the incoming message(s), within one persona only."""
    query = "\n".join(t.strip() for t in incoming if t and t.strip())
    if not query:
        return []
    return store.search(embedder.embed_query(query), scope, limit=limit * OVERFETCH)
