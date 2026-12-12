import httpx
import pytest
import respx

from app.services.llm import LLMClient, LLMConfigError, LLMRequestError


def test_llm_client_requires_env_config(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "")
    with pytest.raises(LLMConfigError):
        LLMClient.from_settings()


@pytest.mark.asyncio
@respx.mock
async def test_llm_client_generate_success():
    route = respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Salam khoya!"}}]},
        )
    )

    client = LLMClient(
        base_url="https://llm.example.com/v1",
        api_key="super-secret-llm-key",
        model="gpt-4o-mini",
    )
    reply = await client.generate("Say hi", system_prompt="Be friendly")
    assert reply == "Salam khoya!"
    assert (
        route.calls[0].request.headers["Authorization"] == "Bearer super-secret-llm-key"
    )


@pytest.mark.asyncio
@respx.mock
async def test_llm_client_handles_errors_without_leaking_key():
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(503, text="Service unavailable")
    )
    client = LLMClient(
        base_url="https://llm.example.com/v1",
        api_key="super-secret-llm-key",
        model="gpt-4o-mini",
    )
    with pytest.raises(LLMRequestError) as exc_info:
        await client.generate("Hi")
    assert "super-secret-llm-key" not in str(exc_info.value)


@pytest.mark.asyncio
@respx.mock
async def test_llm_client_handles_timeout():
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        side_effect=httpx.ReadTimeout("Timed out")
    )
    client = LLMClient(
        base_url="https://llm.example.com/v1",
        api_key="super-secret-llm-key",
        model="gpt-4o-mini",
        timeout_seconds=0.1,
    )
    with pytest.raises(LLMRequestError, match="timed out"):
        await client.generate("Hi")
