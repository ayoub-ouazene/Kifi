"""``mode="summarize"`` accepts a backlog of unread group messages; replies stay capped."""

import pytest
from pydantic import ValidationError

from app.schemas.agents import (
    MAX_REPLY_MESSAGES,
    MAX_SUMMARIZE_MESSAGES,
    GenerateReplyRequest,
)
from app.services.developer_inference import normalize_and_debounce_turns


def turns(n):
    return [
        {
            "sender": f"member{i % 7}",
            "text": f"msg {i}",
            "timestamp": f"2026-12-06T09:{i % 60:02d}:00Z",
        }
        for i in range(n)
    ]


def test_summarize_accepts_hundreds_of_messages():
    payload = GenerateReplyRequest(messages=turns(240), mode="summarize")
    assert len(payload.messages) == 240
    assert len(normalize_and_debounce_turns(payload)) <= 240


def test_summarize_has_an_upper_bound():
    with pytest.raises(ValidationError):
        GenerateReplyRequest(
            messages=turns(MAX_SUMMARIZE_MESSAGES + 1), mode="summarize"
        )


@pytest.mark.parametrize("mode", ["live_reply", "playground"])
def test_reply_modes_keep_the_old_cap(mode):
    GenerateReplyRequest(messages=turns(MAX_REPLY_MESSAGES), mode=mode)
    with pytest.raises(ValidationError, match="mode='summarize'"):
        GenerateReplyRequest(messages=turns(MAX_REPLY_MESSAGES + 1), mode=mode)
