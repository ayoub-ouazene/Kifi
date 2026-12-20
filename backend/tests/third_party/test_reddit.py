from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from integrations import reddit
from integrations.config import IntegrationsConfig
from integrations.exceptions import (
    IntegrationConfigError,
    RedditAPIError,
    RedditRateLimitError,
    RedditTokenError,
)


@pytest.fixture
def reddit_env(monkeypatch):
    monkeypatch.setenv("REDDIT_CLIENT_ID", "reddit-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "reddit-secret")
    monkeypatch.setenv(
        "REDDIT_REDIRECT_URI", "http://localhost:3000/auth/reddit/callback"
    )
    monkeypatch.setenv("REDDIT_USER_AGENT", "web:kifi-app:v1.0.0 (by /u/kifi_dev)")


def test_missing_reddit_credentials_raises(monkeypatch):
    monkeypatch.delenv("REDDIT_CLIENT_ID", raising=False)
    monkeypatch.delenv("REDDIT_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("REDDIT_REDIRECT_URI", raising=False)
    monkeypatch.setattr(
        reddit,
        "settings",
        IntegrationsConfig(
            reddit_client_id=None,
            reddit_client_secret=None,
            reddit_redirect_uri=None,
        ),
    )
    with pytest.raises(IntegrationConfigError):
        reddit.get_reddit_auth_url("state-1")


def test_get_reddit_auth_url(reddit_env):
    url = reddit.get_reddit_auth_url("csrf-state")
    parsed = urlparse(url)
    params = parse_qs(parsed.query)

    assert parsed.scheme == "https"
    assert parsed.netloc == "www.reddit.com"
    assert parsed.path == "/api/v1/authorize"
    assert params["client_id"] == ["reddit-id"]
    assert params["response_type"] == ["code"]
    assert params["state"] == ["csrf-state"]
    assert params["redirect_uri"] == ["http://localhost:3000/auth/reddit/callback"]
    assert params["duration"] == ["permanent"]
    assert params["scope"] == ["identity privatemessages read"]


@pytest.mark.asyncio
@respx.mock
async def test_exchange_and_refresh_reddit_token(reddit_env):
    token_route = respx.post(reddit.RedditOAuth.token_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "access_token": "acc-1",
                    "refresh_token": "ref-1",
                    "expires_in": 3600,
                    "scope": "identity privatemessages read",
                },
            ),
            httpx.Response(
                200,
                json={
                    "access_token": "acc-2",
                    "expires_in": 3600,
                    "scope": "identity privatemessages read",
                },
            ),
        ]
    )

    exchanged = await reddit.exchange_reddit_code("auth-code")
    refreshed = await reddit.refresh_reddit_token("ref-1")

    assert exchanged == {
        "access_token": "acc-1",
        "refresh_token": "ref-1",
        "expires_in": 3600,
        "scope": "identity privatemessages read",
    }
    assert refreshed["access_token"] == "acc-2"
    assert refreshed["refresh_token"] == "ref-1"
    for call in token_route.calls:
        assert (
            call.request.headers["User-Agent"] == "web:kifi-app:v1.0.0 (by /u/kifi_dev)"
        )
        assert call.request.headers["Authorization"].startswith("Basic ")


@pytest.mark.asyncio
@respx.mock
async def test_exchange_reddit_code_error_raises(reddit_env):
    respx.post(reddit.RedditOAuth.token_url).mock(
        return_value=httpx.Response(200, json={"error": "invalid_grant"})
    )
    with pytest.raises(RedditTokenError):
        await reddit.exchange_reddit_code("bad-code")


@pytest.mark.asyncio
@respx.mock
async def test_get_reddit_user_profile(reddit_env):
    route = respx.get(reddit.RedditOAuth.userinfo_url).mock(
        return_value=httpx.Response(200, json={"id": "abc123", "name": "kifi_dev"})
    )

    profile = await reddit.get_reddit_user_profile("acc-1")
    assert profile == {"id": "abc123", "name": "kifi_dev"}
    assert (
        route.calls[0].request.headers["User-Agent"]
        == "web:kifi-app:v1.0.0 (by /u/kifi_dev)"
    )


@pytest.mark.asyncio
@respx.mock
async def test_fetch_reddit_pms_paginates_reconstructs_threads_and_respects_ratelimit(
    reddit_env,
):
    respx.get(reddit.RedditOAuth.userinfo_url).mock(
        return_value=httpx.Response(200, json={"id": "u1", "name": "me_user"})
    )

    page_1 = {
        "kind": "Listing",
        "data": {
            "after": "t4_page2",
            "children": [
                {
                    "kind": "t4",
                    "data": {
                        "name": "t4_m2",
                        "first_message_name": "t4_m1",
                        "author": "me_user",
                        "dest": "friend_user",
                        "subject": "Re: Project",
                        "body": "Second reply",
                        "created_utc": 200.0,
                        "replies": "",
                    },
                }
            ],
        },
    }
    page_2 = {
        "kind": "Listing",
        "data": {
            "after": None,
            "children": [
                {
                    "kind": "t4",
                    "data": {
                        "name": "t4_m1",
                        "first_message_name": None,
                        "author": "friend_user",
                        "dest": "me_user",
                        "subject": "Project",
                        "body": "First message",
                        "created_utc": 100.0,
                        "replies": {
                            "kind": "Listing",
                            "data": {
                                "children": [
                                    {
                                        "kind": "t4",
                                        "data": {
                                            "name": "t4_m3",
                                            "first_message_name": "t4_m1",
                                            "author": "friend_user",
                                            "dest": "me_user",
                                            "subject": "Re: Project",
                                            "body": "Third reply",
                                            "created_utc": 300.0,
                                        },
                                    }
                                ]
                            },
                        },
                    },
                }
            ],
        },
    }

    messages_route = respx.get(reddit.RedditOAuth.messages_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json=page_1,
                headers={"X-Ratelimit-Remaining": "50.0", "X-Ratelimit-Reset": "10"},
            ),
            httpx.Response(
                200,
                json=page_2,
                headers={"X-Ratelimit-Remaining": "49.0", "X-Ratelimit-Reset": "9"},
            ),
        ]
    )

    pms = await reddit.fetch_reddit_pms("acc-1", max_pages=5)

    assert len(messages_route.calls) == 2
    assert messages_route.calls[1].request.url.params["after"] == "t4_page2"
    assert [m["id"] for m in pms] == ["t4_m1", "t4_m2", "t4_m3"]
    assert all(m["thread_id"] == "t4_m1" for m in pms)
    assert [m["is_me"] for m in pms] == [False, True, False]


@pytest.mark.asyncio
@respx.mock
async def test_fetch_reddit_pms_stops_when_ratelimit_exhausted(reddit_env):
    respx.get(reddit.RedditOAuth.userinfo_url).mock(
        return_value=httpx.Response(200, json={"id": "u1", "name": "me_user"})
    )
    messages_route = respx.get(reddit.RedditOAuth.messages_url).mock(
        return_value=httpx.Response(
            200,
            json={
                "kind": "Listing",
                "data": {
                    "after": "t4_more",
                    "children": [
                        {
                            "kind": "t4",
                            "data": {
                                "name": "t4_only",
                                "first_message_name": None,
                                "author": "other",
                                "dest": "me_user",
                                "subject": "Hi",
                                "body": "Hello",
                                "created_utc": 10.0,
                            },
                        }
                    ],
                },
            },
            headers={"X-Ratelimit-Remaining": "0", "X-Ratelimit-Reset": "60"},
        )
    )

    pms = await reddit.fetch_reddit_pms("acc-1", max_pages=5)
    assert len(messages_route.calls) == 1
    assert len(pms) == 1


@pytest.mark.asyncio
@respx.mock
async def test_reddit_429_and_api_errors(reddit_env):
    respx.get(reddit.RedditOAuth.userinfo_url).mock(
        side_effect=[httpx.Response(429), httpx.Response(500)]
    )
    with pytest.raises(RedditRateLimitError):
        await reddit.get_reddit_user_profile("acc-1")
    with pytest.raises(RedditAPIError):
        await reddit.get_reddit_user_profile("acc-1")
