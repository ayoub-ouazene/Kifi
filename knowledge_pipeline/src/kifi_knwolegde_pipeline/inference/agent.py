"""One reply end to end: retrieve -> assemble prompt -> generate a structured reply.

The same steps as llm_twin's ``Orchestrator.process`` (minus session and
chat-history storage, which the backend owns), always scoped to one tenant.
The pre-deployment check (:mod:`~kifi_knwolegde_pipeline.inference.verification`)
uses this exact path, so it tests what users will get.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from kifi_knwolegde_pipeline.embeddings import Embedder
from kifi_knwolegde_pipeline.inference.persona import PersonaProfile
from kifi_knwolegde_pipeline.inference.prompt import (
    AssembledPrompt,
    assemble_prompt,
    split_history,
)
from kifi_knwolegde_pipeline.inference.reply import (
    MAX_ATTEMPTS,
    MIN_CONFIDENCE,
    LLMCall,
    StructuredReply,
    generate_reply,
)
from kifi_knwolegde_pipeline.inference.retrieval import retrieve_examples
from kifi_knwolegde_pipeline.vector_db import QdrantVectorStore, TenantScope
from pydantic import BaseModel, ConfigDict


class AgentAnswer(BaseModel):
    """The reply plus the prompt it came from (examples, script, rules used)."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    prompt: AssembledPrompt
    reply: StructuredReply


class PersonaAgent:
    """A persona's reply pipeline for one tenant."""

    def __init__(
        self,
        *,
        persona: PersonaProfile,
        scope: TenantScope,
        store: QdrantVectorStore,
        embedder: Embedder,
        llm: LLMCall,
        max_examples: int = 5,
        max_attempts: int = MAX_ATTEMPTS,
        min_confidence: float = MIN_CONFIDENCE,
    ) -> None:
        """Bind the persona to its tenant scope, vector store, embedder and LLM."""
        self.persona = persona
        self.scope = scope
        self.store = store
        self.embedder = embedder
        self.llm = llm
        self.max_examples = max_examples
        self.max_attempts = max_attempts
        self.min_confidence = min_confidence

    def indexed_examples(self) -> int:
        """How many chunks this persona has in the vector store."""
        return self.store.count(self.scope)

    async def answer(
        self, conversation_history: Sequence[Mapping[str, Any]], *, requested_script: Any = None
    ) -> AgentAnswer:
        """Reply to the latest contact message(s) in *conversation_history*."""
        _, incoming = split_history(conversation_history, self.persona)
        points = retrieve_examples(
            store=self.store, embedder=self.embedder, scope=self.scope, incoming=incoming, limit=self.max_examples
        )
        prompt = assemble_prompt(
            persona=self.persona,
            conversation_history=conversation_history,
            retrieved=points,
            requested_script=requested_script,
            max_examples=self.max_examples,
            scope=self.scope,
        )
        reply = await generate_reply(
            prompt, self.llm, max_attempts=self.max_attempts, min_confidence=self.min_confidence
        )
        return AgentAnswer(prompt=prompt, reply=reply)
