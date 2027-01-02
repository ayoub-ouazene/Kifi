"""Pydantic v2 schemas for persona privacy settings and behavioral rules."""

import uuid
from datetime import datetime

from db.models import BehavioralRule, BehavioralRuleType
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


def _strip_required_rule_text(value: str) -> str:
    """Trim surrounding whitespace and reject blank rule text.

    Args:
        value: Raw rule text supplied by the caller.

    Returns:
        Trimmed non-empty rule string (up to 500 characters).

    Raises:
        ValueError: If the string is empty after stripping or exceeds 500 chars.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Rule text must not be blank")
    if len(cleaned) > 500:
        raise ValueError("Rule text must be at most 500 characters")
    return cleaned


class PersonaPrivacySettingsUpdate(BaseModel):
    """Request payload for ``PUT /api/v1/personas/{persona_id}/privacy``."""

    never_mention_legal_name: bool
    never_share_location: bool
    never_share_phone_numbers: bool
    never_share_links: bool


class PersonaPrivacySettingsResponse(BaseModel):
    """Serialized one-to-one privacy settings for a persona."""

    model_config = ConfigDict(from_attributes=True)

    persona_id: uuid.UUID
    never_mention_legal_name: bool
    never_share_location: bool
    never_share_phone_numbers: bool
    never_share_links: bool
    created_at: datetime
    updated_at: datetime


class PersonaRuleCreate(BaseModel):
    """Request payload for ``POST /api/v1/personas/{persona_id}/rules``."""

    rule_text: str = Field(
        min_length=1,
        max_length=500,
        validation_alias=AliasChoices("rule_text", "content", "text"),
        description="Rule instruction or negative constraint (1-500 chars).",
    )
    rule_type: BehavioralRuleType = Field(
        default=BehavioralRuleType.negative_constraint,
        validation_alias=AliasChoices("rule_type", "type"),
        description="Rule category (negative_constraint or hardcoded_rule).",
    )
    position: int | None = Field(
        default=None,
        ge=0,
        le=10000,
        description="Optional explicit ordering position; appended when omitted.",
    )
    is_active: bool = Field(
        default=True,
        description="Whether this rule is enabled.",
    )

    @field_validator("rule_text")
    @classmethod
    def validate_rule_text(cls, value: str) -> str:
        """Trim whitespace and enforce non-empty <= 500 char rule text."""
        return _strip_required_rule_text(value)


class PersonaRuleUpdate(BaseModel):
    """Request payload for ``PATCH /api/v1/personas/{persona_id}/rules/{rule_id}``."""

    rule_text: str | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        validation_alias=AliasChoices("rule_text", "content", "text"),
    )
    rule_type: BehavioralRuleType | None = None
    position: int | None = Field(default=None, ge=0, le=10000)
    is_active: bool | None = None

    @field_validator("rule_text")
    @classmethod
    def validate_rule_text(cls, value: str | None) -> str | None:
        """Trim whitespace and validate rule text when supplied."""
        if value is None:
            return None
        return _strip_required_rule_text(value)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "PersonaRuleUpdate":
        """Reject explicit ``null`` values for non-nullable rule fields."""
        for field_name in ("rule_text", "rule_type", "position", "is_active"):
            if (
                field_name in self.model_fields_set
                and getattr(self, field_name) is None
            ):
                raise ValueError(f"{field_name} must not be null")
        return self


class PersonaRuleReorderRequest(BaseModel):
    """Request payload for ``PUT /api/v1/personas/{persona_id}/rules/order``."""

    rule_ids: list[uuid.UUID] = Field(
        min_length=1,
        description="Complete ordered list of rule UUIDs for the persona.",
    )

    @field_validator("rule_ids")
    @classmethod
    def reject_duplicate_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        """Ensure every rule ID in the reorder payload is unique."""
        if len(set(value)) != len(value):
            raise ValueError("rule_ids must not contain duplicates")
        return value


class PersonaRuleResponse(BaseModel):
    """Serialized persona rule backed by ``BehavioralRule``."""

    id: uuid.UUID
    persona_id: uuid.UUID
    rule_type: BehavioralRuleType
    rule_text: str
    position: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_orm_rule(cls, rule: BehavioralRule) -> "PersonaRuleResponse":
        """Build a response model from a :class:`~db.models.BehavioralRule`.

        Args:
            rule: Persisted ORM rule instance.

        Returns:
            Serialized :class:`PersonaRuleResponse`.
        """
        return cls(
            id=rule.id,
            persona_id=rule.persona_id,
            rule_type=rule.rule_type,
            rule_text=rule.content,
            position=rule.priority,
            is_active=rule.is_active,
            created_at=rule.created_at,
            updated_at=rule.updated_at,
        )
