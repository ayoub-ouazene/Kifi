"""Unit tests for Telegram Bot /summarize command, daily digests, and RAG bridge."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject
from aiogram.methods import SendMessage

from rag_bridge import DoneEvent, ErrorEvent, MessagePartEvent
from telegram_bot import (
    MAX_DIGEST_MESSAGE_LENGTH,
    DigestBullet,
    GroupDigestError,
    GroupDigestRequest,
    GroupDigestSummary,
    GroupThreadSource,
    InMemoryAutoReplyControlStore,
    RagGroupDigestProvider,
    TelegramDeliveryError,
    TelegramEscalationBot,
    build_demo_group_digest_provider,
    format_daily_digest_bundle,
    format_digest_message,
)


def _msg(chat_id: int) -> SimpleNamespace:
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id, type="private"),
        from_user=SimpleNamespace(id=chat_id, username="ayoub"),
        answer=AsyncMock(),
    )


def _cmd(name: str, args: str = "") -> CommandObject:
    return CommandObject(prefix="/", command=name, args=args)


def test_digest_formatting_escapes_html_and_respects_telegram_4096_limit():
    long_bullets = [
        DigestBullet(
            text=f"Bullet {i} <script>alert(1)</script> " + ("word " * 80),
            source_tag="Action & <tag>",
            participants=["<Karim>", "Ayoub"],
        )
        for i in range(12)
    ]
    summary = GroupDigestSummary(
        group_id="grp-1",
        group_name="<Club AI & Tech>",
        platform="telegram",
        window_hours=24,
        messages_scanned=240,
        noise_filtered=190,
        bullets=long_bullets,
    )
    rendered = format_digest_message(summary)
    assert "&lt;Club AI &amp; Tech&gt;" in rendered
    assert "<script>" not in rendered
    assert len(rendered.encode("utf-16-le")) // 2 <= MAX_DIGEST_MESSAGE_LENGTH

    bundle = format_daily_digest_bundle([summary, summary])
    assert len(bundle) >= 2
    assert all(
        len(chunk.encode("utf-16-le")) // 2 <= MAX_DIGEST_MESSAGE_LENGTH
        for chunk in bundle
    )


@pytest.mark.asyncio
async def test_summarize_command_auth_filtering_and_error_handling():
    controls = InMemoryAutoReplyControlStore()
    controls.link_chat(111001, "ws_demo")
    provider = build_demo_group_digest_provider("ws_demo")
    bot = TelegramEscalationBot(
        bot_token="123456:TEST_TOKEN",
        control_store=controls,
        digest_provider=provider,
    )

    # Unlinked user is blocked safely.
    unlinked = _msg(999999)
    await bot._handle_summarize(unlinked, _cmd("summarize"))
    assert "not linked" in unlinked.answer.await_args.args[0].lower()

    # Invalid window fails cleanly with usage.
    bad = _msg(111001)
    await bot._handle_summarize(bad, _cmd("summarize", "999"))
    assert "Usage:" in bad.answer.await_args.args[0]

    # Default /summarize returns both seeded groups cleanly.
    ok_all = _msg(111001)
    await bot._handle_summarize(ok_all, _cmd("summarize"))
    assert ok_all.answer.await_count >= 1
    body = "\n".join(call.args[0] for call in ok_all.answer.await_args_list)
    assert "ENSIA PFE" in body and "Livraison Alger" in body

    # /summarize 12 whatsapp filters to WhatsApp only with window=12h.
    ok_wa = _msg(111001)
    await bot._handle_summarize(ok_wa, _cmd("summarize", "12 whatsapp"))
    wa_text = ok_wa.answer.await_args.args[0]
    assert "Last 12h" in wa_text
    assert "Livraison Alger" in wa_text
    assert "ENSIA PFE" not in wa_text


@pytest.mark.asyncio
async def test_rag_group_digest_provider_and_daily_digest_delivery():
    class _FakeHistory:
        async def list_unread_groups(
            self, workspace_id: str, *, hours: int = 24, platform=None, group_id=None
        ):
            _ = (hours, platform, group_id)
            return [
                GroupThreadSource(
                    group_id="grp-pfe",
                    group_name="PFE Team",
                    platform="telegram",
                    persona_id="persona-1",
                    noise_filtered=45,
                    turns=[
                        {
                            "sender": "Amine",
                            "text": "Meeting demain 10h f labo",
                            "timestamp": "2027-01-02T09:00:00+00:00",
                        }
                    ],
                )
            ]

    seen_requests = []

    class _FakeBridge:
        def __init__(self, *, emit_error: bool = False) -> None:
            self._emit_error = emit_error

        async def stream_inference(self, req, timeout: float = 45.0):
            _ = timeout
            seen_requests.append(req)
            if self._emit_error:
                yield ErrorEvent(
                    request_id=req.request_id,
                    code="RAG_FAIL",
                    message="Model down",
                )
                return
            yield MessagePartEvent(
                request_id=req.request_id,
                text=json.dumps(
                    {
                        "bullets": [
                            {
                                "text": "Meeting tomorrow at 10:00 in the lab.",
                                "source_tag": "Announcement",
                                "participants": ["Amine"],
                            }
                        ]
                    }
                ),
                part_index=0,
            )
            yield DoneEvent(request_id=req.request_id, tokens_used=30, confidence=0.95)

    rag_provider = RagGroupDigestProvider(
        history_provider=_FakeHistory(),
        rag_bridge=_FakeBridge(),
    )
    fake_aiogram_bot = SimpleNamespace(
        send_message=AsyncMock(return_value=SimpleNamespace(message_id=501)),
        set_my_commands=AsyncMock(),
    )
    bot = TelegramEscalationBot(
        bot_token="123456:TEST_TOKEN",
        digest_provider=rag_provider,
        bot=fake_aiogram_bot,  # type: ignore[arg-type]
    )

    msg_ids = await bot.deliver_daily_digest_for_workspace("ws-1", 777001, hours=12)
    assert msg_ids == [501]
    assert seen_requests[0].mode == "summarize"
    assert "Meeting tomorrow at 10:00 in the lab." in (
        fake_aiogram_bot.send_message.await_args.kwargs["text"]
    )

    # ErrorEvent surfaces GroupDigestError cleanly instead of crashing uncaught in command.
    bad_provider = RagGroupDigestProvider(
        history_provider=_FakeHistory(),
        rag_bridge=_FakeBridge(emit_error=True),
    )
    with pytest.raises(GroupDigestError):
        await bad_provider.generate_digests(GroupDigestRequest(workspace_id="ws-1"))

    # TelegramAPIError wraps into TelegramDeliveryError.
    fake_aiogram_bot.send_message.side_effect = TelegramBadRequest(
        method=SendMessage(chat_id=1, text="x"), message="chat not found"
    )
    with pytest.raises(TelegramDeliveryError):
        await bot.send_daily_digest(
            777001,
            [
                GroupDigestSummary(
                    group_id="g1",
                    group_name="G",
                    platform="telegram",
                    bullets=[DigestBullet(text="Hi")],
                )
            ],
        )

    # /summarize command registered in bot commands list.
    await bot.register_bot_commands()
    cmd_names = [
        c.command for c in fake_aiogram_bot.set_my_commands.await_args.args[0]
    ]
    assert "summarize" in cmd_names
