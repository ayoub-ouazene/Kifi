"""ORM tests for PersonaPrivacySettings and BehavioralRule (SCRUM-19)."""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from db.models import (
    AuthProvider,
    BehavioralRule,
    BehavioralRuleType,
    Persona,
    PersonaPrivacySettings,
    User,
)


async def _make_user_and_persona(
    session, email: str, name: str
) -> tuple[User, Persona]:
    """Create and flush a User and owned Persona."""
    user = User(auth_provider=AuthProvider.local, email=email)
    session.add(user)
    await session.flush()
    persona = Persona(user_id=user.id, name=name)
    session.add(persona)
    await session.flush()
    return user, persona


async def test_persona_privacy_settings_defaults_and_one_to_one(db_session):
    """PersonaPrivacySettings defaults all flags to True and enforces 1:1 per persona."""
    _, persona = await _make_user_and_persona(
        db_session, "priv-default@example.com", "DefaultBot"
    )

    settings = PersonaPrivacySettings(persona_id=persona.id)
    db_session.add(settings)
    await db_session.commit()

    assert settings.never_mention_legal_name is True
    assert settings.never_share_location is True
    assert settings.never_share_phone_numbers is True
    assert settings.never_share_links is True
    assert "PersonaPrivacySettings" in repr(settings)

    dup = PersonaPrivacySettings(persona_id=persona.id)
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_persona_privacy_and_rules_cascade_delete(db_session):
    """Deleting a Persona or User cascades to privacy settings and rules."""
    _, p1 = await _make_user_and_persona(db_session, "priv1@example.com", "P1")
    db_session.add(PersonaPrivacySettings(persona_id=p1.id))
    r1 = BehavioralRule(
        persona_id=p1.id,
        rule_type=BehavioralRuleType.negative_constraint,
        content="Never share phone numbers",
        priority=0,
    )
    db_session.add(r1)
    await db_session.commit()
    p1_id, r1_id = p1.id, r1.id

    await db_session.delete(p1)
    await db_session.commit()
    db_session.expire_all()

    assert await db_session.get(PersonaPrivacySettings, p1_id) is None
    assert await db_session.get(BehavioralRule, r1_id) is None

    u2, p2 = await _make_user_and_persona(db_session, "priv2@example.com", "P2")
    db_session.add(PersonaPrivacySettings(persona_id=p2.id))
    r2 = BehavioralRule(
        persona_id=p2.id,
        rule_type=BehavioralRuleType.hardcoded_rule,
        content="Always greet in Darija",
        priority=1,
    )
    db_session.add(r2)
    await db_session.commit()
    p2_id, r2_id = p2.id, r2.id

    await db_session.delete(u2)
    await db_session.commit()
    db_session.expire_all()

    assert await db_session.get(PersonaPrivacySettings, p2_id) is None
    assert await db_session.get(BehavioralRule, r2_id) is None


async def test_behavioral_rule_ordering(db_session):
    """BehavioralRule rows sort deterministically by priority."""
    _, persona = await _make_user_and_persona(
        db_session, "order@example.com", "OrderBot"
    )

    r_second = BehavioralRule(persona_id=persona.id, content="Second", priority=10)
    r_first = BehavioralRule(persona_id=persona.id, content="First", priority=1)
    db_session.add_all([r_second, r_first])
    await db_session.commit()

    ordered = (
        await db_session.scalars(
            select(BehavioralRule)
            .where(BehavioralRule.persona_id == persona.id)
            .order_by(BehavioralRule.priority.asc())
        )
    ).all()
    assert [r.content for r in ordered] == ["First", "Second"]
