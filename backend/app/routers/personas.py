"""Authenticated Persona CRUD and behavioral-rule storage routes."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, get_db
from app.schemas.personas import (
    BehavioralRuleCreate,
    BehavioralRuleResponse,
    BehavioralRuleUpdate,
    PersonaCreateRequest,
    PersonaResponse,
    PersonaUpdateRequest,
)
from app.services.persona_service import (
    BehavioralRuleNotFoundError,
    InvalidPersonaError,
    PersonaAlreadyExistsError,
    PersonaNotFoundError,
    create_behavioral_rule,
    create_persona,
    delete_behavioral_rule,
    delete_persona,
    get_persona,
    list_behavioral_rules,
    list_personas,
    update_behavioral_rule,
    update_persona,
)
from db.models import BehavioralRule, BehavioralRuleType, User

router = APIRouter(prefix="/personas", tags=["personas"])


def _build_rule_models(payload: PersonaCreateRequest) -> list[BehavioralRule]:
    """Convert persona creation payload rule fields into ORM rule objects.

    Args:
        payload: Validated ``POST /personas`` request body.

    Returns:
        Unsaved :class:`~db.models.BehavioralRule` instances ready to attach.
    """
    rules: list[BehavioralRule] = []
    for item in payload.behavioral_rules:
        if isinstance(item, BehavioralRuleCreate):
            rules.append(
                BehavioralRule(
                    rule_type=item.rule_type,
                    content=item.content,
                    priority=item.priority,
                    is_active=item.is_active,
                )
            )
        else:
            rules.append(
                BehavioralRule(
                    rule_type=BehavioralRuleType.negative_constraint,
                    content=item.strip(),
                )
            )
    for constraint in payload.negative_constraints:
        rules.append(
            BehavioralRule(
                rule_type=BehavioralRuleType.negative_constraint,
                content=constraint,
            )
        )
    for hardcoded in payload.hardcoded_rules:
        rules.append(
            BehavioralRule(
                rule_type=BehavioralRuleType.hardcoded_rule,
                content=hardcoded,
            )
        )
    return rules


def _persona_not_found(exc: Exception) -> HTTPException:
    """Build a 404 HTTP exception for a missing or unowned persona."""
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=str(exc),
    )


def _rule_not_found(exc: Exception) -> HTTPException:
    """Build a 404 HTTP exception for a missing behavioral rule."""
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=str(exc),
    )


@router.post(
    "",
    response_model=PersonaResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_persona_route(
    payload: PersonaCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> PersonaResponse:
    """Create a persona owned by the authenticated user.

    Optionally accepts structured ``behavioral_rules`` or shorthand
    ``negative_constraints`` / ``hardcoded_rules`` arrays in the same request.
    """
    rules = _build_rule_models(payload)
    try:
        persona = await create_persona(
            session,
            current_user.id,
            name=payload.name,
            description=payload.description,
            limit_balance=payload.limit_balance,
            behavioral_rules=rules,
        )
    except PersonaAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except InvalidPersonaError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return PersonaResponse.model_validate(persona)


@router.get("", response_model=list[PersonaResponse])
async def list_personas_route(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> list[PersonaResponse]:
    """List all personas owned by the authenticated user."""
    personas = await list_personas(session, current_user.id)
    return [PersonaResponse.model_validate(persona) for persona in personas]


@router.get("/{persona_id}", response_model=PersonaResponse)
async def get_persona_route(
    persona_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> PersonaResponse:
    """Fetch a single persona owned by the authenticated user."""
    try:
        persona = await get_persona(session, current_user.id, persona_id)
    except PersonaNotFoundError as exc:
        raise _persona_not_found(exc) from exc
    return PersonaResponse.model_validate(persona)


@router.patch("/{persona_id}", response_model=PersonaResponse)
async def update_persona_route(
    persona_id: uuid.UUID,
    payload: PersonaUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> PersonaResponse:
    """Partially update a persona owned by the authenticated user."""
    changes = payload.model_dump(exclude_unset=True)
    try:
        persona = await update_persona(
            session,
            current_user.id,
            persona_id,
            changes,
        )
    except PersonaNotFoundError as exc:
        raise _persona_not_found(exc) from exc
    except PersonaAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except InvalidPersonaError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return PersonaResponse.model_validate(persona)


async def _delete_persona_for_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
) -> Response:
    """Delete *persona_id* for *user_id* and return an empty 204 response."""
    try:
        await delete_persona(session, user_id, persona_id)
    except PersonaNotFoundError as exc:
        raise _persona_not_found(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{persona_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_persona_route(
    persona_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Delete a persona owned by the authenticated user (cascades rules)."""
    return await _delete_persona_for_user(session, current_user.id, persona_id)


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    include_in_schema=False,
)
async def delete_persona_query_route(
    persona_id: Annotated[uuid.UUID, Query(description="Persona UUID to delete.")],
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Delete a persona via ``DELETE /personas?persona_id=<uuid>`` alias."""
    return await _delete_persona_for_user(session, current_user.id, persona_id)


@router.get(
    "/{persona_id}/rules",
    response_model=list[BehavioralRuleResponse],
)
@router.get(
    "/{persona_id}/behavioral-rules",
    response_model=list[BehavioralRuleResponse],
    include_in_schema=False,
)
async def list_behavioral_rules_route(
    persona_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> list[BehavioralRuleResponse]:
    """List behavioral rules attached to a user-owned persona."""
    try:
        rules = await list_behavioral_rules(session, current_user.id, persona_id)
    except PersonaNotFoundError as exc:
        raise _persona_not_found(exc) from exc
    return [BehavioralRuleResponse.model_validate(rule) for rule in rules]


@router.post(
    "/{persona_id}/rules",
    response_model=BehavioralRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
@router.post(
    "/{persona_id}/behavioral-rules",
    response_model=BehavioralRuleResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def create_behavioral_rule_route(
    persona_id: uuid.UUID,
    payload: BehavioralRuleCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> BehavioralRuleResponse:
    """Create a behavioral rule or negative constraint on a user-owned persona."""
    try:
        rule = await create_behavioral_rule(
            session,
            current_user.id,
            persona_id,
            rule_type=payload.rule_type,
            content=payload.content,
            priority=payload.priority,
            is_active=payload.is_active,
        )
    except PersonaNotFoundError as exc:
        raise _persona_not_found(exc) from exc
    except InvalidPersonaError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return BehavioralRuleResponse.model_validate(rule)


@router.patch(
    "/{persona_id}/rules/{rule_id}",
    response_model=BehavioralRuleResponse,
)
@router.patch(
    "/{persona_id}/behavioral-rules/{rule_id}",
    response_model=BehavioralRuleResponse,
    include_in_schema=False,
)
async def update_behavioral_rule_route(
    persona_id: uuid.UUID,
    rule_id: uuid.UUID,
    payload: BehavioralRuleUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> BehavioralRuleResponse:
    """Partially update a behavioral rule on a user-owned persona."""
    try:
        rule = await update_behavioral_rule(
            session,
            current_user.id,
            persona_id,
            rule_id,
            payload.model_dump(exclude_unset=True),
        )
    except PersonaNotFoundError as exc:
        raise _persona_not_found(exc) from exc
    except BehavioralRuleNotFoundError as exc:
        raise _rule_not_found(exc) from exc
    except InvalidPersonaError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return BehavioralRuleResponse.model_validate(rule)


@router.delete(
    "/{persona_id}/rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
@router.delete(
    "/{persona_id}/behavioral-rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    include_in_schema=False,
)
async def delete_behavioral_rule_route(
    persona_id: uuid.UUID,
    rule_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Delete a behavioral rule attached to a user-owned persona."""
    try:
        await delete_behavioral_rule(
            session,
            current_user.id,
            persona_id,
            rule_id,
        )
    except PersonaNotFoundError as exc:
        raise _persona_not_found(exc) from exc
    except BehavioralRuleNotFoundError as exc:
        raise _rule_not_found(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
