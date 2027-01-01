"""Schema for the pre-deployment verification result reported for a persona."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class AgentVerificationResult(BaseModel):
    """Outcome of the knowledge pipeline's pre-deployment check for one persona.

    Mirrors the summary fields of ``kifi_knwolegde_pipeline.inference.verification
    .VerificationReport`` (extra fields such as per-probe details are ignored).

    Attributes:
        passed: Whether every style and negative-rule check passed.
        status: ``"ready"`` when passed, ``"failed"`` otherwise.
        failures: Human-readable reasons the check failed (empty when passed).
        indexed_examples: Number of indexed exchanges the persona can imitate.
        checked_at: When the check ran (UTC).
    """

    passed: bool = Field(description="True only if every check passed.")
    status: Literal["ready", "failed"] = Field(description="Resulting persona status.")
    failures: list[str] = Field(
        default_factory=list, description="Why the check failed."
    )
    indexed_examples: int = Field(
        default=0, ge=0, description="Indexed exchanges available."
    )
    checked_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), description="Check time (UTC)."
    )

    @model_validator(mode="after")
    def _consistent(self) -> "AgentVerificationResult":
        """Reject contradictory results (e.g. passed with failures, or failed marked ready)."""
        if self.passed != (self.status == "ready"):
            raise ValueError("status must be 'ready' exactly when passed is true")
        if self.passed and self.failures:
            raise ValueError("a passed verification cannot list failures")
        if not self.passed and not self.failures:
            raise ValueError("a failed verification must say why")
        return self
