"""Self-contained router for persona privacy settings and ordered rules."""

import uuid
from typing import Annotated

from db.models import BehavioralRule, Persona, PersonaPrivacySettings, User
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, get_db
from app.schemas.persona_privacy import (
    PersonaPrivacySettingsResponse,
    PersonaPrivacySettingsUpdate,
    PersonaRuleCreate,
    PersonaRuleReorderRequest,
    PersonaRuleResponse,
    PersonaRuleUpdate,
)

router = APIRouter(prefix="/api/v1/personas", tags=["persona-privacy"])


async def _get_owned_persona(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> Persona:
    """Return *persona_id* if owned by *user_id*, else raise HTTP 404.

    Returns 404 for both non-existent and unowned personas so existence
    is never leaked across tenants.
    """
    persona = await session.scalar(
        select(Persona).where(
            Persona.id == persona_id,
            Persona.user_id == user_id,
        )
    )
    if persona is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Persona not found",
        )
    return persona


async def _get_owned_rule(
    session: AsyncSession,
    persona_id: uuid.UUID,
    rule_id: uuid.UUID,
) -> BehavioralRule:
    """Return *rule_id* attached to *persona_id*, else raise HTTP 404."""
    rule = await session.scalar(
        select(BehavioralRule).where(
            BehavioralRule.id == rule_id,
            BehavioralRule.persona_id == persona_id,
        )
    )
    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Persona rule not found",
        )
    return rule


@router.get(
    "/{persona_id}/privacy",
    response_model=PersonaPrivacySettingsResponse,
)
async def get_persona_privacy(
    persona_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> PersonaPrivacySettingsResponse:
    """Return privacy settings for a persona, creating default row if absent."""
    await _get_owned_persona(session, current_user.id, persona_id)

    settings_row = await session.scalar(
        select(PersonaPrivacySettings).where(
            PersonaPrivacySettings.persona_id == persona_id
        )
    )
    if settings_row is None:
        settings_row = PersonaPrivacySettings(persona_id=persona_id)
        session.add(settings_row)
        await session.commit()
        await session.refresh(settings_row)

    return PersonaPrivacySettingsResponse.model_validate(settings_row)


@router.put(
    "/{persona_id}/privacy",
    response_model=PersonaPrivacySettingsResponse,
)
async def upsert_persona_privacy(
    persona_id: uuid.UUID,
    payload: PersonaPrivacySettingsUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> PersonaPrivacySettingsResponse:
    """Create or update privacy settings for a user-owned persona."""
    await _get_owned_persona(session, current_user.id, persona_id)

    settings_row = await session.scalar(
        select(PersonaPrivacySettings).where(
            PersonaPrivacySettings.persona_id == persona_id
        )
    )
    if settings_row is None:
        settings_row = PersonaPrivacySettings(
            persona_id=persona_id,
            never_mention_legal_name=payload.never_mention_legal_name,
            never_share_location=payload.never_share_location,
            never_share_phone_numbers=payload.never_share_phone_numbers,
            never_share_links=payload.never_share_links,
        )
        session.add(settings_row)
    else:
        settings_row.never_mention_legal_name = payload.never_mention_legal_name
        settings_row.never_share_location = payload.never_share_location
        settings_row.never_share_phone_numbers = payload.never_share_phone_numbers
        settings_row.never_share_links = payload.never_share_links

    await session.commit()
    await session.refresh(settings_row)
    return PersonaPrivacySettingsResponse.model_validate(settings_row)


@router.get(
    "/{persona_id}/rules",
    response_model=list[PersonaRuleResponse],
)
async def list_persona_rules(
    persona_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> list[PersonaRuleResponse]:
    """List all behavioral rules for a persona ordered by ``position``."""
    await _get_owned_persona(session, current_user.id, persona_id)

    rules = (
        await session.scalars(
            select(BehavioralRule)
            .where(BehavioralRule.persona_id == persona_id)
            .order_by(BehavioralRule.priority.asc(), BehavioralRule.created_at.asc())
        )
    ).all()
    return [PersonaRuleResponse.from_orm_rule(rule) for rule in rules]


@router.post(
    "/{persona_id}/rules",
    response_model=PersonaRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_persona_rule(
    persona_id: uuid.UUID,
    payload: PersonaRuleCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> PersonaRuleResponse:
    """Create a new behavioral rule on a user-owned persona."""
    await _get_owned_persona(session, current_user.id, persona_id)

    position = payload.position
    if position is None:
        max_pos = await session.scalar(
            select(func.max(BehavioralRule.priority)).where(
                BehavioralRule.persona_id == persona_id
            )
        )
        position = 0 if max_pos is None else int(max_pos) + 1

    rule = BehavioralRule(
        persona_id=persona_id,
        rule_type=payload.rule_type,
        content=payload.rule_text,
        priority=position,
        is_active=payload.is_active,
    )
    session.add(rule)
    await session.commit()
    await session.refresh(rule)
    return PersonaRuleResponse.from_orm_rule(rule)


@router.put(
    "/{persona_id}/rules/order",
    response_model=list[PersonaRuleResponse],
)
async def reorder_persona_rules(
    persona_id: uuid.UUID,
    payload: PersonaRuleReorderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> list[PersonaRuleResponse]:
    """Bulk-update rule ``position`` values according to ``payload.rule_ids``."""
    await _get_owned_persona(session, current_user.id, persona_id)

    existing_rules = (
        await session.scalars(
            select(BehavioralRule).where(BehavioralRule.persona_id == persona_id)
        )
    ).all()
    by_id = {rule.id: rule for rule in existing_rules}

    if set(payload.rule_ids) != set(by_id.keys()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="rule_ids must match the complete set of rules for this persona",
        )

    for idx, rule_id in enumerate(payload.rule_ids):
        by_id[rule_id].priority = idx

    await session.commit()

    ordered = [by_id[rule_id] for rule_id in payload.rule_ids]
    for rule in ordered:
        await session.refresh(rule)
    return [PersonaRuleResponse.from_orm_rule(rule) for rule in ordered]


@router.patch(
    "/{persona_id}/rules/{rule_id}",
    response_model=PersonaRuleResponse,
)
async def update_persona_rule(
    persona_id: uuid.UUID,
    rule_id: uuid.UUID,
    payload: PersonaRuleUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> PersonaRuleResponse:
    """Partially update an existing behavioral rule on a user-owned persona."""
    await _get_owned_persona(session, current_user.id, persona_id)
    rule = await _get_owned_rule(session, persona_id, rule_id)

    changes = payload.model_dump(exclude_unset=True)
    if "rule_text" in changes:
        rule.content = changes["rule_text"]
    if "rule_type" in changes:
        rule.rule_type = changes["rule_type"]
    if "position" in changes:
        rule.priority = changes["position"]
    if "is_active" in changes:
        rule.is_active = changes["is_active"]

    await session.commit()
    await session.refresh(rule)
    return PersonaRuleResponse.from_orm_rule(rule)


@router.delete(
    "/{persona_id}/rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_persona_rule(
    persona_id: uuid.UUID,
    rule_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Delete a behavioral rule attached to a user-owned persona."""
    await _get_owned_persona(session, current_user.id, persona_id)
    rule = await _get_owned_rule(session, persona_id, rule_id)

    await session.delete(rule)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
