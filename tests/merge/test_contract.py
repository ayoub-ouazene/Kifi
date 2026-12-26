"""Contract checks: backend and knowledge_pipeline agree on names, enums and config.

These are cheap and catch the breakages a merge usually causes: someone renames
an enum value, a metadata key, or an env var on one side only.
"""

from __future__ import annotations

import re
import uuid

import merge_helpers
from db.models import SourcePlatform as BackendPlatform
from kifi_knwolegde_pipeline.domain.chunks import SourcePlatform as PipelinePlatform, Tenant
from kifi_knwolegde_pipeline.settings import ENV_PREFIX, Settings
from kifi_knwolegde_pipeline.vector_db import PayloadField, TenantScope
from rag_bridge.schemas import InferenceRequest

REPO = merge_helpers.REPO_ROOT


def test_source_platform_enums_match():
    assert {p.value for p in BackendPlatform} == {p.value for p in PipelinePlatform}


def test_backend_ids_build_a_pipeline_tenant():
    user_id, persona_id = uuid.uuid4(), uuid.uuid4()
    # push_selected_to_rag() stringifies the UUIDs in its metadata.
    tenant = Tenant(user_id=str(user_id), persona_id=str(persona_id), source_platform=BackendPlatform.telegram.value)
    assert tenant.user_id == str(user_id)
    assert tenant.source_platform is PipelinePlatform.telegram


def test_inference_request_maps_onto_a_tenant_scope():
    """The RAG server builds its TenantScope straight from the backend's InferenceRequest."""
    fields = InferenceRequest.model_fields
    assert PayloadField.USER_ID in fields
    assert PayloadField.PERSONA_ID in fields
    scope = TenantScope(user_id=str(uuid.uuid4()), persona_id=str(uuid.uuid4()))
    assert {c.key for c in scope.to_filter().must} == {PayloadField.USER_ID, PayloadField.PERSONA_ID}


def test_env_example_lists_every_setting():
    text = (REPO / "knowledge_pipeline" / ".env.example").read_text()
    documented = set(re.findall(rf"^{ENV_PREFIX}(\w+)=", text, flags=re.M))
    expected = {name.upper() for name in Settings.__dataclass_fields__}
    assert documented == expected


def test_docker_compose_runs_qdrant_for_the_api():
    text = (REPO / "docker-compose.yml").read_text()
    assert re.search(r"^  qdrant:\n", text, flags=re.M), "no qdrant service"
    assert "image: qdrant/qdrant" in text
    assert "KIFI_QDRANT_URL: http://qdrant:6333" in text, "api is not pointed at the qdrant service"
    assert re.search(r"^  qdrantdata:", text, flags=re.M), "qdrant storage is not persisted"
