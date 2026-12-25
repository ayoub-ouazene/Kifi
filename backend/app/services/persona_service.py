"""Persistence helpers for user-owned personas and their behavioral rules."""

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import BehavioralRule, BehavioralRuleType, Persona, PersonaStatus


class PersonaAlreadyExistsError(Exception):
    """Raised when a user already owns a persona with the same name."""


class PersonaNotFoundError(Exception):
    """Raised when a persona does not exist or belongs to another user."""


class BehavioralRuleNotFoundError(Exception):
    """Raised when a behavioral rule does not exist for the target persona."""


class InvalidPersonaError(Exception):
    """Raised when a persona payload contains an invalid empty value."""


def _persona_query():
    """Return a base Persona select eager-loading behavioral rules."""
    return select(Persona).options(selectinload(Persona.behavioral_rules))


async def create_persona(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    name: str,
    description: str | None = None,
    limit_balance: Decimal | None = None,
    behavioral_rules: Sequence[BehavioralRule] | None = None,
) -> Persona:
    """Create a persona owned by *user_id* with optional behavioral rules.

    Args:
        session: Active async database session.
        user_id: UUID of the owning user.
        name: Unique-per-user persona name.
        description: Optional free-text description.
        limit_balance: Optional spending cap; defaults to ``0.00``.
        behavioral_rules: Optional unsaved rule ORM objects to cascade-save.

    Returns:
        Newly persisted :class:`~db.models.Persona` with rules loaded.

    Raises:
        InvalidPersonaError: If *name* is blank.
        PersonaAlreadyExistsError: If the user already has a persona named *name*.
    """
    cleaned_name = name.strip()
    if not cleaned_name:
        raise InvalidPersonaError("Persona name must not be blank")

    existing = await session.scalar(
        select(Persona.id).where(
            Persona.user_id == user_id,
            Persona.name == cleaned_name,
        )
    )
    if existing is not None:
        raise PersonaAlreadyExistsError(
            f"Persona named {cleaned_name!r} already exists"
        )

    persona = Persona(
        user_id=user_id,
        name=cleaned_name,
        description=description,
        limit_balance=(limit_balance if limit_balance is not None else Decimal("0.00")),
        status=PersonaStatus.pending,
    )
    persona.behavioral_rules = list(behavioral_rules or [])
    session.add(persona)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise PersonaAlreadyExistsError(
            f"Persona named {cleaned_name!r} already exists"
        ) from exc

    return await get_persona(session, user_id, persona.id)


async def list_personas(session: AsyncSession, user_id: uuid.UUID) -> list[Persona]:
    """List all personas owned by *user_id* with behavioral rules loaded.

    Args:
        session: Active async database session.
        user_id: UUID of the owning user.

    Returns:
        Personas ordered by creation time (newest first), then name.
    """
    result = await session.scalars(
        _persona_query()
        .where(Persona.user_id == user_id)
        .order_by(Persona.created_at.desc(), Persona.name.asc())
    )
    return list(result.unique().all())


async def get_persona(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> Persona:
    """Fetch a single user-owned persona with behavioral rules loaded.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Target persona UUID.

    Returns:
        Matching :class:`~db.models.Persona`.

    Raises:
        PersonaNotFoundError: If missing or owned by another user.
    """
    persona = await session.scalar(
        _persona_query().where(
            Persona.id == persona_id,
            Persona.user_id == user_id,
        )
    )
    if persona is None:
        raise PersonaNotFoundError(f"Persona {persona_id} was not found")
    return persona


async def update_persona(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    changes: dict[str, Any],
) -> Persona:
    """Apply partial updates to a user-owned persona.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Target persona UUID.
        changes: Mapping of validated column names to new values.

    Returns:
        Updated :class:`~db.models.Persona`.

    Raises:
        PersonaNotFoundError: If the persona is missing or not owned by *user_id*.
        InvalidPersonaError: If a new name is blank or a new limit is below
            the persona's current consumption.
        PersonaAlreadyExistsError: If renaming collides with another persona.
    """
    persona = await get_persona(session, user_id, persona_id)
    allowed_fields = {
        "name",
        "description",
        "limit_balance",
        "is_active",
    }
    for field, value in changes.items():
        if field not in allowed_fields:
            continue
        if field == "name":
            if value is None:
                raise InvalidPersonaError("Persona name must not be null")
            cleaned = str(value).strip()
            if not cleaned:
                raise InvalidPersonaError("Persona name must not be blank")
            if cleaned != persona.name:
                existing = await session.scalar(
                    select(Persona.id).where(
                        Persona.user_id == user_id,
                        Persona.name == cleaned,
                        Persona.id != persona_id,
                    )
                )
                if existing is not None:
                    raise PersonaAlreadyExistsError(
                        f"Persona named {cleaned!r} already exists"
                    )
            persona.name = cleaned
            continue
        if field == "description" and value is None:
            persona.description = None
            continue
        if value is None:
            raise InvalidPersonaError(f"Persona {field} must not be null")
        if field == "limit_balance":
            if value < 0:
                raise InvalidPersonaError("Persona limit_balance must not be negative")
            if value > 0 and persona.consumption > value:
                raise InvalidPersonaError(
                    "Persona limit_balance cannot be lower than current consumption"
                )
        setattr(persona, field, value)

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise PersonaAlreadyExistsError(
            f"Persona named {persona.name!r} already exists"
        ) from exc

    return await get_persona(session, user_id, persona_id)


async def delete_persona(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> None:
    """Delete a user-owned persona and cascade its rules/accounts/messages.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Target persona UUID.

    Raises:
        PersonaNotFoundError: If the persona is missing or not owned by *user_id*.
    """
    persona = await get_persona(session, user_id, persona_id)
    await session.delete(persona)
    await session.commit()


async def list_behavioral_rules(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> list[BehavioralRule]:
    """List behavioral rules for a user-owned persona.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Target persona UUID.

    Returns:
        Rules ordered by priority, then creation time.

    Raises:
        PersonaNotFoundError: If the persona is missing or not owned by *user_id*.
    """
    persona = await get_persona(session, user_id, persona_id)
    return sorted(
        persona.behavioral_rules,
        key=lambda rule: (rule.priority, rule.created_at),
    )


async def create_behavioral_rule(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    *,
    rule_type: BehavioralRuleType,
    content: str,
    priority: int = 0,
    is_active: bool = True,
) -> BehavioralRule:
    """Create a behavioral rule for a user-owned persona.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Target persona UUID.
        rule_type: Rule category enum value.
        content: Rule instruction text.
        priority: Ordering weight (lower values first).
        is_active: Whether the rule is active.

    Returns:
        Persisted :class:`~db.models.BehavioralRule`.

    Raises:
        PersonaNotFoundError: If the persona is missing or not owned by *user_id*.
        InvalidPersonaError: If *content* is blank.
    """
    persona = await get_persona(session, user_id, persona_id)
    cleaned = content.strip()
    if not cleaned:
        raise InvalidPersonaError("Behavioral rule content must not be blank")

    rule = BehavioralRule(
        persona_id=persona.id,
        rule_type=rule_type,
        content=cleaned,
        priority=priority,
        is_active=is_active,
    )
    session.add(rule)
    await session.commit()
    await session.refresh(rule)
    return rule


async def update_behavioral_rule(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    rule_id: uuid.UUID,
    changes: dict[str, Any],
) -> BehavioralRule:
    """Apply partial updates to a behavioral rule on a user-owned persona.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Target persona UUID.
        rule_id: Target behavioral rule UUID.
        changes: Mapping of validated column names to new values.

    Returns:
        Updated :class:`~db.models.BehavioralRule`.

    Raises:
        PersonaNotFoundError: If the persona is missing or not owned by *user_id*.
        BehavioralRuleNotFoundError: If the rule is not attached to *persona_id*.
        InvalidPersonaError: If a supplied content value is blank.
    """
    persona = await get_persona(session, user_id, persona_id)
    rule = await session.scalar(
        select(BehavioralRule).where(
            BehavioralRule.id == rule_id,
            BehavioralRule.persona_id == persona.id,
        )
    )
    if rule is None:
        raise BehavioralRuleNotFoundError(f"Behavioral rule {rule_id} was not found")

    for field, value in changes.items():
        if field not in {"rule_type", "content", "priority", "is_active"}:
            continue
        if field == "content":
            if value is None:
                raise InvalidPersonaError("Behavioral rule content must not be null")
            cleaned = str(value).strip()
            if not cleaned:
                raise InvalidPersonaError("Behavioral rule content must not be blank")
            rule.content = cleaned
            continue
        if value is None:
            raise InvalidPersonaError(f"Behavioral rule {field} must not be null")
        setattr(rule, field, value)

    await session.commit()
    await session.refresh(rule)
    return rule


async def delete_behavioral_rule(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    rule_id: uuid.UUID,
) -> None:
    """Delete a behavioral rule attached to a user-owned persona.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Target persona UUID.
        rule_id: Target behavioral rule UUID.

    Raises:
        PersonaNotFoundError: If the persona is missing or not owned by *user_id*.
        BehavioralRuleNotFoundError: If the rule is not attached to *persona_id*.
    """
    persona = await get_persona(session, user_id, persona_id)
    rule = await session.scalar(
        select(BehavioralRule).where(
            BehavioralRule.id == rule_id,
            BehavioralRule.persona_id == persona.id,
        )
    )
    if rule is None:
        raise BehavioralRuleNotFoundError(f"Behavioral rule {rule_id} was not found")
    await session.delete(rule)
    await session.commit()
