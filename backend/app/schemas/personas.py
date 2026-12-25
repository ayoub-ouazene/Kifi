"""Pydantic schemas for Persona CRUD and behavioral-rule storage routes."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from db.models import BehavioralRuleType, PersonaStatus


def _strip_required_text(value: str) -> str:
    """Trim surrounding whitespace and reject blank text values.

    Args:
        value: Raw string supplied by the caller.

    Returns:
        Trimmed non-empty string.

    Raises:
        ValueError: If the string contains only whitespace.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be blank")
    return cleaned


class BehavioralRuleCreate(BaseModel):
    """Request payload for creating a behavioral rule or negative constraint."""

    rule_type: BehavioralRuleType = Field(
        default=BehavioralRuleType.negative_constraint,
        validation_alias=AliasChoices("rule_type", "type", "kind"),
        description="Rule category (negative_constraint or hardcoded_rule).",
    )
    content: str = Field(
        min_length=1,
        max_length=4000,
        validation_alias=AliasChoices("content", "text", "rule", "rule_text"),
        description="Rule text enforced during persona inference.",
    )
    priority: int = Field(
        default=0,
        ge=0,
        le=10000,
        description="Ordering weight; lower values are evaluated first.",
    )
    is_active: bool = Field(
        default=True,
        description="Whether this rule is currently active.",
    )

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        """Trim and validate rule content."""
        return _strip_required_text(value)


class BehavioralRuleUpdate(BaseModel):
    """Request payload for updating a persona's behavioral rule."""

    rule_type: BehavioralRuleType | None = None
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    priority: int | None = Field(default=None, ge=0, le=10000)
    is_active: bool | None = None

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str | None) -> str | None:
        """Trim and validate rule content when supplied."""
        if value is None:
            return None
        return _strip_required_text(value)

    @model_validator(mode="after")
    def reject_explicit_null_content(self) -> "BehavioralRuleUpdate":
        """Reject an explicit ``null`` content value on PATCH."""
        if "content" in self.model_fields_set and self.content is None:
            raise ValueError("Behavioral rule content must not be null")
        return self


class BehavioralRuleResponse(BaseModel):
    """Serialized behavioral rule attached to a persona."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    persona_id: uuid.UUID
    rule_type: BehavioralRuleType
    content: str
    priority: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class PersonaCreateRequest(BaseModel):
    """Request payload for ``POST /personas``."""

    name: str = Field(
        min_length=1,
        max_length=255,
        description="Human-readable persona name (unique per user).",
    )
    description: str | None = Field(
        default=None,
        max_length=4000,
        description="Optional free-text description of the persona.",
    )
    limit_balance: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description=(
            "Optional hard spending cap for this persona (DZD); 0.00 means uncapped."
        ),
    )
    behavioral_rules: list[BehavioralRuleCreate | str] = Field(
        default_factory=list,
        description="Optional structured rules and/or raw negative constraints.",
    )
    negative_constraints: list[str] = Field(
        default_factory=list,
        description="Shorthand list of negative constraint strings.",
    )
    hardcoded_rules: list[str] = Field(
        default_factory=list,
        description="Shorthand list of hardcoded prompt rule strings.",
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Trim and validate the persona name."""
        return _strip_required_text(value)

    @field_validator("behavioral_rules")
    @classmethod
    def validate_behavioral_rules(
        cls,
        values: list[BehavioralRuleCreate | str],
    ) -> list[BehavioralRuleCreate | str]:
        """Trim raw rule strings and reject blank shorthand entries."""
        cleaned: list[BehavioralRuleCreate | str] = []
        for item in values:
            if isinstance(item, str):
                cleaned.append(_strip_required_text(item))
            else:
                cleaned.append(item)
        return cleaned

    @field_validator("negative_constraints", "hardcoded_rules")
    @classmethod
    def validate_rule_strings(cls, values: list[str]) -> list[str]:
        """Trim every shorthand rule string and reject blanks."""
        return [_strip_required_text(value) for value in values]


class PersonaUpdateRequest(BaseModel):
    """Request payload for ``PATCH /personas/{persona_id}``."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    limit_balance: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description=(
            "Optional hard spending cap for this persona (DZD); 0.00 means uncapped."
        ),
    )
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Trim and validate a supplied persona name."""
        if value is None:
            return None
        return _strip_required_text(value)

    @model_validator(mode="after")
    def reject_explicit_null_name(self) -> "PersonaUpdateRequest":
        """Reject an explicit ``null`` name value on PATCH."""
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("Persona name must not be null")
        return self


class PersonaResponse(BaseModel):
    """Serialized persona returned by the Persona CRUD endpoints.

    Never exposes ``api_key_hash``.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    description: str | None
    status: PersonaStatus
    limit_balance: Decimal
    consumption: Decimal
    is_active: bool
    created_at: datetime
    updated_at: datetime
    behavioral_rules: list[BehavioralRuleResponse] = Field(default_factory=list)
