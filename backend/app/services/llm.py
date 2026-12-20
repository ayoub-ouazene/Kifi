"""Simple async OpenAI-compatible LLM client wrapper."""

import logging
from typing import Any

import httpx

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Base exception for LLM wrapper failures."""


class LLMConfigError(LLMError):
    """Raised when required LLM configuration is missing."""


class LLMRequestError(LLMError):
    """Raised when an LLM API request fails, times out, or returns invalid data."""


class LLMClient:
    """Minimal async wrapper around an OpenAI-compatible ``/chat/completions`` API.

    Args:
        base_url: API base URL (e.g., ``https://api.openai.com/v1``).
        api_key: Provider API key (kept out of logs).
        model: Default model name (e.g., ``gpt-4o-mini``).
        timeout_seconds: HTTP request timeout in seconds.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 30.0,
    ) -> None:
        """Initialize the LLM client with provider settings."""
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "LLMClient":
        """Build an :class:`LLMClient` from environment-backed :class:`Settings`.

        Args:
            settings: Optional pre-loaded settings instance.

        Returns:
            Configured :class:`LLMClient`.

        Raises:
            LLMConfigError: If ``LLM_BASE_URL``, ``LLM_API_KEY``, or ``LLM_MODEL``
                is missing.
        """
        cfg = settings or get_settings()
        if not cfg.llm_base_url or not cfg.llm_api_key or not cfg.llm_model:
            raise LLMConfigError(
                "LLM_BASE_URL, LLM_API_KEY, and LLM_MODEL must be configured"
            )
        return cls(
            base_url=cfg.llm_base_url,
            api_key=cfg.llm_api_key,
            model=cfg.llm_model,
            timeout_seconds=cfg.llm_timeout_seconds,
        )

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
    ) -> str:
        """Send chat messages to ``/chat/completions`` and return the reply text.

        Args:
            messages: List of ``{"role": ..., "content": ...}`` dicts.
            model: Optional model override.
            temperature: Sampling temperature.
            max_tokens: Optional maximum output tokens.

        Returns:
            Assistant text content from the first choice.

        Raises:
            LLMConfigError: If credentials or base URL are missing.
            LLMRequestError: If the HTTP request times out, fails, or returns
                unexpected JSON.
        """
        if not self.base_url or not self.api_key:
            raise LLMConfigError("LLM client is missing base_url or api_key")

        chosen_model = model or self.model
        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        endpoint = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(endpoint, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            logger.warning("LLM request timed out for model %s", chosen_model)
            raise LLMRequestError("LLM request timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning("LLM network error for model %s", chosen_model)
            raise LLMRequestError("LLM network request failed") from exc

        if response.status_code != 200:
            logger.warning(
                "LLM provider returned HTTP %d for model %s",
                response.status_code,
                chosen_model,
            )
            raise LLMRequestError(
                f"LLM request failed with HTTP {response.status_code}"
            )

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMRequestError(
                "LLM response did not contain choices[0].message.content"
            ) from exc

        if not isinstance(content, str):
            raise LLMRequestError("LLM response content must be a string")
        return content

    async def generate(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
    ) -> str:
        """Generate a single text completion for *prompt*.

        Args:
            prompt: User prompt string.
            system_prompt: Optional system instruction.
            model: Optional model override.
            temperature: Sampling temperature.
            max_tokens: Optional maximum output tokens.

        Returns:
            Generated assistant text.
        """
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        return await self.chat(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
