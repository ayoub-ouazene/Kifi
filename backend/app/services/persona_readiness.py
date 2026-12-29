"""Gate a persona's ``ready`` status on its pre-deployment verification.

``PersonaStatus.ready`` is what lets an agent answer (``developer_inference``
refuses any other status). The only way to reach it is
:func:`apply_verification` with a result that passed; a failed result sets
``failed`` instead, so a failed verification can never leave or make an
agent ready.
"""

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.verification import AgentVerificationResult
from app.services.persona_service import get_persona
from db.models import Persona, PersonaStatus

logger = logging.getLogger(__name__)


async def apply_verification(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    result: AgentVerificationResult,
) -> Persona:
    """Set the persona to ``ready`` if *result* passed, otherwise to ``failed``.

    Args:
        session: Active async database session.
        user_id: Owner of the persona.
        persona_id: Persona that was verified.
        result: Verification outcome reported by the knowledge pipeline.

    Returns:
        The updated :class:`~db.models.Persona`.

    Raises:
        PersonaNotFoundError: If the persona is missing or owned by another user.
    """
    persona = await get_persona(session, user_id, persona_id)
    previous = persona.status
    persona.status = PersonaStatus.ready if result.passed else PersonaStatus.failed
    await session.commit()
    await session.refresh(persona)
    if result.passed:
        logger.info("Persona %s verified and marked ready", persona_id)
    else:
        logger.warning(
            "Persona %s failed verification (%s -> failed): %s",
            persona_id,
            previous.value,
            "; ".join(result.failures),
        )
    return persona
