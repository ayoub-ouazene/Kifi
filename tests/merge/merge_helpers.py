"""Shared helpers for the merge tests (backend warehouse -> knowledge_pipeline -> Qdrant).

Nothing here is production code. The one piece of real glue logic,
:func:`warehouse_payloads_to_documents`, stands in for an adapter that does not
exist yet: ``push_selected_to_rag()`` returns plain dicts, while
``chunk_messages()`` expects ``MessagesDocument``-like objects. See
``test_contract.py::test_backend_ships_a_vector_ingestion_adapter``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import math
import sys
import types
from collections import defaultdict
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
PIPELINE_SRC = REPO_ROOT / "knowledge_pipeline" / "src"
STEPS_DIR = PIPELINE_SRC / "kifi_knwolegde_pipeline" / "steps"

for _path in (BACKEND_DIR, PIPELINE_SRC):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

# Imported normally (no zenml/llm_twin needed) *before* the step modules, so the
# steps and the tests share the same class objects.
from kifi_knwolegde_pipeline.domain.chunks import SourcePlatform as PipelinePlatform  # noqa: E402


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
class PipelineDocument:
    """The surface of ``llm_twin.domain.documents.MessagesDocument`` the chunk step reads."""

    def __init__(self, *, id: str, participant_name: str, messages: list[dict], user_id: str):
        self.id = id
        self.participant_name = participant_name
        self.messages = messages
        self.user_id = user_id


class FakeEmbedder:
    """Deterministic unit vectors from a hash of the text: no model download."""

    def __init__(self, dimension: int = 8, model_id: str = "fake/merge-test"):
        self.model_id = model_id
        self._dimension = dimension

    @property
    def dimension(self) -> int:
        return self._dimension

    def _vec(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode()).digest()
        raw = [b - 127.5 for b in digest[: self._dimension]]
        norm = math.sqrt(sum(x * x for x in raw))
        return [x / norm for x in raw]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


def load_step(name: str) -> types.ModuleType:
    """Import ``steps/<name>.py`` with zenml/llm_twin faked only during the import."""
    loguru = types.ModuleType("loguru")
    loguru.logger = MagicMock(name="logger")

    zenml = types.ModuleType("zenml")
    zenml.step = lambda fn=None, **_kw: (lambda f: f) if fn is None else fn

    def get_step_context():
        raise RuntimeError("outside a ZenML step")

    zenml.get_step_context = get_step_context

    llm_twin = types.ModuleType("llm_twin")
    domain = types.ModuleType("llm_twin.domain")
    documents = types.ModuleType("llm_twin.domain.documents")
    documents.MessagesDocument = PipelineDocument
    llm_twin.domain, domain.documents = domain, documents

    fakes = {
        "loguru": loguru,
        "zenml": zenml,
        "llm_twin": llm_twin,
        "llm_twin.domain": domain,
        "llm_twin.domain.documents": documents,
    }
    spec = importlib.util.spec_from_file_location(f"_kifi_merge_step_{name}", STEPS_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, fakes):
        spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Stand-in adapter: push_selected_to_rag() payloads -> chunk_messages() input
# ---------------------------------------------------------------------------
def warehouse_payloads_to_documents(
    payloads: list[dict[str, Any]],
) -> dict[tuple[str, str, str, str], list[PipelineDocument]]:
    """Group warehouse payloads into chunk_messages() calls.

    Returns ``{(user_id, persona_id, platform, owner_name): [documents]}``: one
    ``chunk_messages`` call per key, since a call takes a single tenant and owner.
    """
    grouped: dict[tuple[str, str, str, str], list[PipelineDocument]] = defaultdict(list)
    for payload in payloads:
        meta = payload["metadata"]
        messages = payload["messages"]
        owners = {m["sender_name"] for m in messages if m.get("is_from_user")}
        if len(owners) != 1:
            # No reply from the owner -> nothing to learn from this conversation.
            continue
        owner = owners.pop()
        others = [m["sender_name"] for m in messages if not m.get("is_from_user")]
        participant = others[0] if others else str(meta["conversation_id"])
        key = (meta["user_id"], meta["persona_id"], meta["platform"], owner)
        grouped[key].append(
            PipelineDocument(
                id=f"{meta['platform']}:{meta['conversation_id']}",
                participant_name=participant,
                messages=[
                    {
                        "sender_name": m["sender_name"],
                        "timestamp_ms": m["timestamp_ms"],
                        "content": m["content"],
                        "participant_name": participant,
                    }
                    for m in messages
                ],
                user_id=meta["user_id"],
            )
        )
    return dict(grouped)


def pipeline_platform(value: str) -> PipelinePlatform:
    return PipelinePlatform(value)
