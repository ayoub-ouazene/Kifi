"""Models that flow between the chunk, embed and load steps.

A ``MessageChunk`` is one *anchor/reply capsule*: a message someone sent the
owner (the anchor, which is what gets embedded), the owner's reply, and up to
two messages of context on each side. At answer time the twin embeds the
incoming message, finds similar anchors, and uses the stored replies as style
examples.

Every chunk carries its tenant (``user_id``, ``persona_id``,
``source_platform``) so that isolation is enforced by the data itself, not by
whichever code happens to call the vector store.
"""

from __future__ import annotations

import enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SourcePlatform(str, enum.Enum):
    """Same values as ``backend/db/models.py::SourcePlatform``."""

    instagram = "instagram"
    facebook = "facebook"
    telegram = "telegram"
    whatsapp = "whatsapp"
    reddit = "reddit"


def _non_blank(value: str, field: str) -> str:
    value = str(value).strip()
    if not value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


class Tenant(BaseModel):
    """Who a chunk belongs to. ``user_id``/``persona_id`` are the backend UUIDs."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    persona_id: str
    source_platform: SourcePlatform

    @field_validator("user_id", "persona_id", mode="before")
    @classmethod
    def _ids_non_blank(cls, value, info):
        return _non_blank(value, info.field_name)


class ContextMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    sender_name: str
    content: str
    timestamp_ms: int


class MessageChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: str
    tenant: Tenant
    document_id: str
    participant_name: str
    anchor_sender: str
    anchor_text: str
    anchor_timestamp_ms: int
    reply_text: str
    reply_timestamp_ms: int
    context_before: list[ContextMessage] = Field(default_factory=list)
    context_after: list[ContextMessage] = Field(default_factory=list)

    @property
    def text_to_embed(self) -> str:
        return self.anchor_text


class EmbeddedChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk: MessageChunk
    vector: list[float]
    embedding_model_id: str

    @field_validator("vector")
    @classmethod
    def _vector_non_empty(cls, value):
        if not value:
            raise ValueError("vector must not be empty")
        return value
