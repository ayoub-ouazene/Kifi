import io
import json
import uuid
import zipfile
from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from sqlalchemy import func, select

from db.models import Account, Message, Persona


async def _register_and_persona(
    client,
    session_factory,
    email: str,
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    resp = await client.post(
        "/register",
        json={"email": email, "password": "strong-password-123"},
    )
    assert resp.status_code == 201
    data = resp.json()
    user_id = uuid.UUID(data["user"]["id"])
    async with session_factory() as session:
        persona = Persona(user_id=user_id, name=f"Persona-{user_id.hex[:6]}")
        session.add(persona)
        await session.commit()
        await session.refresh(persona)
        persona_id = persona.id
    return {"Authorization": f"Bearer {data['access_token']}"}, user_id, persona_id


def _build_telegram_export_zip(count: int = 105) -> bytes:
    messages = [
        {
            "id": i + 1,
            "type": "message",
            "date": f"2026-12-01T{(10 + (i * 3) // 60):02d}:{(i * 3) % 60:02d}:00",
            "date_unixtime": str(1796119200 + i * 180),
            "from": "Me" if i % 2 == 0 else "Ayoub",
            "text": f"Salam Telegram message {i}",
        }
        for i in range(count)
    ]
    payload = {
        "name": "Ayoub",
        "type": "personal_chat",
        "id": 987654321,
        "messages": messages,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("result.json", json.dumps(payload))
    return buf.getvalue()


class _ChunkedAsyncStream(httpx.AsyncByteStream):
    """Chunked async stream with no Content-Length header for streaming-cap tests."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


@pytest.mark.asyncio
@respx.mock
async def test_zip_blob_upload_rejects_ssrf_urls(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, _, persona_id = await _register_and_persona(
        client, session_factory, "ssrf@example.com"
    )

    valid_blob = "https://store_test.private.blob.vercel-storage.com/kifi-zips/a.zip"
    disallowed_blob_urls = [
        "http://store_test.private.blob.vercel-storage.com/kifi-zips/a.zip",
        "https://localhost/a.zip",
        "https://127.0.0.1/a.zip",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/a.zip",
        "https://evil.com/a.zip",
        "https://blob.vercel-storage.com/a.zip",
        "https://user:pass@store_test.private.blob.vercel-storage.com/a.zip",
        "https://store_test.private.blob.vercel-storage.com:8443/a.zip",
        "https://vercel.com/api/blob/?pathname=a.zip",
    ]
    for bad_blob_url in disallowed_blob_urls:
        resp = await client.post(
            "/api/v1/integrations/zip/upload-url",
            headers=headers,
            json={
                "persona_id": str(persona_id),
                "owner_name": "Me",
                "blob_url": bad_blob_url,
            },
        )
        assert resp.status_code == 400, f"Expected 400 for {bad_blob_url}"

    disallowed_delete_urls = [
        "http://vercel.com/api/blob/?pathname=a.zip",
        "https://evil.com/delete",
        "https://169.254.169.254/delete",
        "https://vercel.com/api/other/delete",
        "https://vercel.com/api/blob-evil/?pathname=a.zip",
    ]
    for bad_delete_url in disallowed_delete_urls:
        resp = await client.post(
            "/api/v1/integrations/zip/upload-url",
            headers=headers,
            json={
                "persona_id": str(persona_id),
                "owner_name": "Me",
                "blob_url": valid_blob,
                "delete_url": bad_delete_url,
            },
        )
        assert resp.status_code == 400, f"Expected 400 for delete_url={bad_delete_url}"


@pytest.mark.asyncio
@respx.mock
async def test_zip_blob_upload_rejects_cross_user_persona(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    owner_headers, _, owner_persona_id = await _register_and_persona(
        client, session_factory, "owner@example.com"
    )
    other_headers, _, _ = await _register_and_persona(
        client, session_factory, "other@example.com"
    )
    assert owner_headers != other_headers

    resp = await client.post(
        "/api/v1/integrations/zip/upload-url",
        headers=other_headers,
        json={
            "persona_id": str(owner_persona_id),
            "owner_name": "Me",
            "blob_url": "https://store_test.private.blob.vercel-storage.com/kifi-zips/a.zip",
            "delete_url": "https://vercel.com/api/blob/?pathname=kifi-zips/a.zip",
        },
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
@respx.mock
async def test_zip_blob_upload_enforces_size_limits_and_cleans_up(api_ctx, monkeypatch):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, _, persona_id = await _register_and_persona(
        client, session_factory, "sizecap@example.com"
    )

    from app.routers import integrations as integrations_router

    monkeypatch.setattr(integrations_router, "MAX_ZIP_UPLOAD_BYTES", 100)
    monkeypatch.setattr(integrations_router, "_ZIP_READ_CHUNK_BYTES", 32)

    blob_url = (
        "https://store_test.private.blob.vercel-storage.com/kifi-zips/big.zip"
        "?vercel-blob-delegation=del-tok&vercel-blob-signature=sig"
    )
    delete_url = (
        "https://vercel.com/api/blob/?pathname=kifi-zips/big.zip"
        "&vercel-blob-delegation=del-tok&vercel-blob-signature=del-sig"
    )

    get_route = respx.get(blob_url).mock(
        side_effect=[
            httpx.Response(
                200,
                headers={"content-length": "500"},
                content=b"small-body-with-large-header",
            ),
            httpx.Response(
                200,
                stream=_ChunkedAsyncStream([b"x" * 60, b"x" * 60]),
            ),
        ]
    )
    delete_route = respx.delete(delete_url).mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )

    # 1. Oversized Content-Length header -> 413 + cleanup DELETE called.
    resp_header_cap = await client.post(
        "/api/v1/integrations/zip/upload-url",
        headers=headers,
        json={
            "persona_id": str(persona_id),
            "owner_name": "Me",
            "blob_url": blob_url,
            "delete_url": delete_url,
        },
    )
    assert resp_header_cap.status_code == 413

    # 2. Oversized streamed body without Content-Length -> 413 + cleanup DELETE called.
    resp_stream_cap = await client.post(
        "/api/v1/integrations/zip/upload-url",
        headers=headers,
        json={
            "persona_id": str(persona_id),
            "owner_name": "Me",
            "blob_url": blob_url,
            "delete_url": delete_url,
        },
    )
    assert resp_stream_cap.status_code == 413
    assert get_route.call_count == 2
    assert delete_route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_zip_blob_upload_rejects_non_zip_and_deletes_blob(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, _, persona_id = await _register_and_persona(
        client, session_factory, "nonzip@example.com"
    )

    blob_url = (
        "https://store_test.private.blob.vercel-storage.com/kifi-zips/bad.zip"
        "?vercel-blob-delegation=del-tok&vercel-blob-signature=sig"
    )
    delete_url = (
        "https://vercel.com/api/blob/?pathname=kifi-zips/bad.zip"
        "&vercel-blob-delegation=del-tok&vercel-blob-signature=del-sig"
    )

    respx.get(blob_url).mock(return_value=httpx.Response(200, content=b"not-a-zip"))
    delete_route = respx.delete(delete_url).mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )

    resp = await client.post(
        "/api/v1/integrations/zip/upload-url",
        headers=headers,
        json={
            "persona_id": str(persona_id),
            "owner_name": "Me",
            "blob_url": blob_url,
            "delete_url": delete_url,
        },
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "File must be a valid .zip archive"
    assert delete_route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_zip_blob_upload_valid_telegram_export_ingests_and_deletes(
    api_ctx, monkeypatch
):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, _, persona_id = await _register_and_persona(
        client, session_factory, "tgblob@example.com"
    )
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_secret_token")

    zip_bytes = _build_telegram_export_zip(105)
    blob_url = (
        "https://store_test.private.blob.vercel-storage.com/kifi-zips/sample.zip"
        "?vercel-blob-delegation=del-tok&vercel-blob-signature=sig"
    )
    delete_url = (
        "https://vercel.com/api/blob/?pathname=kifi-zips/sample.zip"
        "&vercel-blob-delegation=del-tok&vercel-blob-signature=del-sig"
    )

    get_route = respx.get(blob_url).mock(
        return_value=httpx.Response(200, content=zip_bytes)
    )
    delete_route = respx.delete(delete_url).mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )

    resp = await client.post(
        "/api/v1/integrations/zip/upload-url",
        headers=headers,
        json={
            "persona_id": str(persona_id),
            "owner_name": "Me",
            "blob_url": blob_url,
            "delete_url": delete_url,
        },
    )
    assert resp.status_code == 202
    queued = resp.json()
    assert queued["job_type"] == "ingest_zip"
    assert queued["persona_id"] == str(persona_id)

    # Presigned delegation URLs must not receive the RW Authorization header.
    assert get_route.call_count == 1
    assert "authorization" not in {
        k.lower() for k in get_route.calls[0].request.headers
    }
    assert delete_route.call_count == 1

    job_resp = await client.get(
        f"/api/v1/integrations/jobs/{queued['job_id']}",
        headers=headers,
    )
    assert job_resp.status_code == 200
    job_data = job_resp.json()
    assert job_data["status"] == "ready"
    assert job_data["result"]["platform"] == "telegram"
    assert job_data["result"]["conversations_saved"] == 1
    assert job_data["result"]["messages_saved"] == 105

    async with session_factory() as session:
        msg_count = await session.scalar(
            select(func.count(Message.message_id))
            .join(Account, Message.acc_id == Account.acc_id)
            .where(Account.persona_id == persona_id)
        )
        assert msg_count == 105


@pytest.mark.asyncio
@respx.mock
async def test_zip_blob_upload_token_delete_fallback_when_delete_url_omitted(
    api_ctx, monkeypatch
):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, _, persona_id = await _register_and_persona(
        client, session_factory, "tokdel@example.com"
    )
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_fallback_123")

    zip_bytes = _build_telegram_export_zip(105)
    blob_url = (
        "https://store_test.private.blob.vercel-storage.com/kifi-zips/token-only.zip"
    )

    get_route = respx.get(blob_url).mock(
        return_value=httpx.Response(200, content=zip_bytes)
    )
    delete_api_route = respx.post("https://vercel.com/api/blob/delete").mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )

    resp = await client.post(
        "/api/v1/integrations/zip/upload-url",
        headers=headers,
        json={
            "persona_id": str(persona_id),
            "owner_name": "Me",
            "blob_url": blob_url,
        },
    )
    assert resp.status_code == 202

    assert get_route.call_count == 1
    assert (
        get_route.calls[0].request.headers.get("Authorization")
        == "Bearer vercel_blob_rw_fallback_123"
    )
    assert delete_api_route.call_count == 1
    assert (
        delete_api_route.calls[0].request.headers.get("Authorization")
        == "Bearer vercel_blob_rw_fallback_123"
    )
    assert json.loads(delete_api_route.calls[0].request.content) == {"urls": [blob_url]}
