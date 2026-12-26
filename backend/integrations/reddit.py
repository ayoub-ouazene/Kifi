"""Reddit OAuth2 authorization-code client and private message extractor."""

import asyncio
import os
from collections import defaultdict
from urllib.parse import urlencode

import httpx

from .config import DEFAULT_REDDIT_USER_AGENT, settings
from .exceptions import (
    IntegrationConfigError,
    RedditAPIError,
    RedditRateLimitError,
    RedditTokenError,
)
from .schemas import RedditPrivateMessage, RedditTokenResponse, RedditUserProfile

REDDIT_SCOPES = "identity privatemessages read"
MAX_RATE_LIMIT_SLEEP_SECONDS = 5.0


def _resolve_oauth_credentials(
    client_id: str | None = None,
    client_secret: str | None = None,
    redirect_uri: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, str, str, str]:
    """Resolve Reddit OAuth2 settings from arguments, environment, or config.

    Args:
        client_id: Optional explicit Reddit client ID.
        client_secret: Optional explicit Reddit client secret.
        redirect_uri: Optional explicit Reddit redirect URI.
        user_agent: Optional explicit Reddit User-Agent header.

    Returns:
        Tuple of ``(client_id, client_secret, redirect_uri, user_agent)``.

    Raises:
        IntegrationConfigError: If required Reddit credentials are missing.
    """
    resolved_id = (
        client_id or os.getenv("REDDIT_CLIENT_ID") or settings.reddit_client_id
    )
    resolved_secret = (
        client_secret
        or os.getenv("REDDIT_CLIENT_SECRET")
        or settings.reddit_client_secret
    )
    resolved_redirect = (
        redirect_uri or os.getenv("REDDIT_REDIRECT_URI") or settings.reddit_redirect_uri
    )
    resolved_agent = (
        user_agent
        or os.getenv("REDDIT_USER_AGENT")
        or settings.reddit_user_agent
        or DEFAULT_REDDIT_USER_AGENT
    )
    if not resolved_id or not resolved_secret or not resolved_redirect:
        raise IntegrationConfigError(
            "REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, and REDDIT_REDIRECT_URI "
            "must be configured in the environment"
        )
    return resolved_id, resolved_secret, resolved_redirect, resolved_agent


def _resolve_user_agent(user_agent: str | None = None) -> str:
    """Resolve the mandatory descriptive Reddit User-Agent string.

    Args:
        user_agent: Optional explicit User-Agent override.

    Returns:
        Descriptive Reddit User-Agent header value.
    """
    return (
        user_agent
        or os.getenv("REDDIT_USER_AGENT")
        or settings.reddit_user_agent
        or DEFAULT_REDDIT_USER_AGENT
    )


def _parse_float_header(headers: httpx.Headers, name: str) -> float | None:
    """Safely parse a numeric rate-limit header from a Reddit response.

    Args:
        headers: Response headers returned by ``httpx``.
        name: Case-insensitive header name to parse.

    Returns:
        Parsed float value when valid, otherwise ``None``.
    """
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _flatten_reddit_listing(listing: dict) -> list[dict]:
    """Recursively collect raw Reddit message data dicts from a listing and replies.

    Args:
        listing: Reddit Listing JSON object (``{"data": {"children": [...]}}``).

    Returns:
        Flat list of raw ``t4`` message ``data`` dictionaries in discovery order.
    """
    collected: list[dict] = []
    children = (listing.get("data") or {}).get("children") or []
    for child in children:
        data = child.get("data") if isinstance(child, dict) else None
        if not isinstance(data, dict):
            continue
        collected.append(data)
        replies = data.get("replies")
        if isinstance(replies, dict):
            collected.extend(_flatten_reddit_listing(replies))
    return collected


class RedditOAuth:
    """Framework-agnostic async Reddit OAuth2 and private message client.

    Args:
        client_id: Reddit application client ID.
        client_secret: Reddit application client secret.
        redirect_uri: Registered callback URI for the Reddit application.
        user_agent: Descriptive User-Agent string required by Reddit's API rules.

    Attributes:
        authorization_url: Reddit OAuth2 authorization endpoint.
        token_url: Reddit OAuth2 token endpoint.
        userinfo_url: Reddit OAuth identity endpoint.
        messages_url: Reddit OAuth private messages endpoint.
    """

    authorization_url = "https://www.reddit.com/api/v1/authorize"
    token_url = "https://www.reddit.com/api/v1/access_token"
    userinfo_url = "https://oauth.reddit.com/api/v1/me"
    messages_url = "https://oauth.reddit.com/message/messages"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        user_agent: str = DEFAULT_REDDIT_USER_AGENT,
    ) -> None:
        """Initialize a Reddit OAuth2 client.

        Args:
            client_id: Reddit application client ID.
            client_secret: Reddit application client secret.
            redirect_uri: Registered OAuth2 callback URI.
            user_agent: Descriptive User-Agent header sent to Reddit.
        """
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.user_agent = user_agent

    def get_auth_url(self, state: str) -> str:
        """Build the Reddit OAuth2 authorization URL.

        Args:
            state: Application-generated CSRF state value.

        Returns:
            URL-encoded Reddit authorization URL requesting permanent offline access.
        """
        params = {
            "client_id": self.client_id,
            "response_type": "code",
            "state": state,
            "redirect_uri": self.redirect_uri,
            "duration": "permanent",
            "scope": REDDIT_SCOPES,
        }
        return f"{self.authorization_url}?{urlencode(params)}"

    async def exchange_code(self, code: str) -> dict:
        """Exchange a Reddit authorization code for access and refresh tokens.

        Args:
            code: Single-use authorization code from the Reddit callback.

        Returns:
            Dictionary containing ``access_token``, ``refresh_token``,
            ``expires_in``, and ``scope``.

        Raises:
            RedditTokenError: If Reddit rejects the authorization code exchange.
            RedditRateLimitError: If Reddit responds with HTTP 429.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.token_url,
                auth=(self.client_id, self.client_secret),
                headers={"User-Agent": self.user_agent},
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                },
            )
        return self._parse_token_response(response, action="token exchange")

    async def refresh_token(self, refresh_token: str) -> dict:
        """Mint a fresh Reddit access token from a permanent refresh token.

        Args:
            refresh_token: Previously issued Reddit OAuth2 refresh token.

        Returns:
            Dictionary containing ``access_token``, ``refresh_token``,
            ``expires_in``, and ``scope``.

        Raises:
            RedditTokenError: If Reddit rejects the refresh request.
            RedditRateLimitError: If Reddit responds with HTTP 429.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.token_url,
                auth=(self.client_id, self.client_secret),
                headers={"User-Agent": self.user_agent},
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
            )
        return self._parse_token_response(
            response,
            action="token refresh",
            fallback_refresh_token=refresh_token,
        )

    def _parse_token_response(
        self,
        response: httpx.Response,
        *,
        action: str,
        fallback_refresh_token: str | None = None,
    ) -> dict:
        """Validate and normalize a Reddit token endpoint response.

        Args:
            response: Raw HTTP response from Reddit's token endpoint.
            action: Human-readable action name for error messages.
            fallback_refresh_token: Existing refresh token to preserve if omitted.

        Returns:
            Normalized token dictionary.

        Raises:
            RedditRateLimitError: If Reddit returns HTTP 429.
            RedditTokenError: If HTTP status is non-200 or payload has an error.
        """
        if response.status_code == 429:
            raise RedditRateLimitError(f"Reddit rate limit exceeded during {action}")
        if response.status_code != 200:
            raise RedditTokenError(
                f"Reddit {action} failed: HTTP {response.status_code}"
            )
        payload = response.json()
        if "error" in payload:
            raise RedditTokenError(f"Reddit {action} error: {payload['error']}")
        access_token = payload.get("access_token")
        if not access_token:
            raise RedditTokenError(
                f"Reddit {action} response did not include access_token"
            )

        normalized = RedditTokenResponse(
            access_token=access_token,
            refresh_token=payload.get("refresh_token") or fallback_refresh_token,
            expires_in=int(payload.get("expires_in", 3600)),
            scope=str(payload.get("scope", "")),
        )
        return normalized.model_dump()

    async def get_user_profile(self, access_token: str) -> dict:
        """Fetch the authenticated Reddit user's ``id`` and ``name``.

        Args:
            access_token: Valid Reddit OAuth2 bearer token.

        Returns:
            Dictionary containing ``id`` and ``name``.

        Raises:
            RedditRateLimitError: If Reddit returns HTTP 429.
            RedditAPIError: If the profile request fails or lacks required fields.
        """
        async with httpx.AsyncClient() as client:
            return await self._fetch_profile_with_client(client, access_token)

    async def _fetch_profile_with_client(
        self,
        client: httpx.AsyncClient,
        access_token: str,
    ) -> dict:
        """Fetch the Reddit user profile using an existing ``httpx.AsyncClient``.

        Args:
            client: Open ``httpx.AsyncClient`` instance.
            access_token: Valid Reddit OAuth2 bearer token.

        Returns:
            Dictionary containing ``id`` and ``name``.

        Raises:
            RedditRateLimitError: If Reddit returns HTTP 429.
            RedditAPIError: If the response is unsuccessful or malformed.
        """
        response = await client.get(
            self.userinfo_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "User-Agent": self.user_agent,
            },
        )
        if response.status_code == 429:
            raise RedditRateLimitError(
                "Reddit rate limit exceeded while fetching profile"
            )
        if response.status_code != 200:
            raise RedditAPIError(
                f"Reddit profile request failed: HTTP {response.status_code}"
            )

        data = response.json()
        user_id = data.get("id")
        username = data.get("name")
        if not user_id or not username:
            raise RedditAPIError("Reddit profile response missing id or name")

        return RedditUserProfile(id=str(user_id), name=str(username)).model_dump()

    async def fetch_pms(self, access_token: str, max_pages: int = 10) -> list[dict]:
        """Paginate through Reddit PMs, group into threads, and normalize messages.

        Args:
            access_token: Valid Reddit OAuth2 bearer token.
            max_pages: Maximum number of pages (100 messages/page) to retrieve.

        Returns:
            Chronologically ordered list of normalized PM dictionaries grouped
            by ``thread_id`` (``first_message_name``), with keys ``id``,
            ``thread_id``, ``author``, ``dest``, ``is_me``, ``subject``,
            ``body``, and ``created_utc``.

        Raises:
            RedditRateLimitError: If Reddit responds with HTTP 429.
            RedditAPIError: If any API request fails.
        """
        if max_pages <= 0:
            return []

        raw_by_id: dict[str, dict] = {}
        async with httpx.AsyncClient() as client:
            profile = await self._fetch_profile_with_client(client, access_token)
            my_username = profile["name"].lower()

            after: str | None = None
            for _ in range(max_pages):
                params: dict[str, str | int] = {"limit": 100}
                if after:
                    params["after"] = after

                response = await client.get(
                    self.messages_url,
                    params=params,
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "User-Agent": self.user_agent,
                    },
                )
                if response.status_code == 429:
                    raise RedditRateLimitError(
                        "Reddit rate limit exceeded while fetching PMs"
                    )
                if response.status_code != 200:
                    raise RedditAPIError(
                        f"Reddit messages request failed: HTTP {response.status_code}"
                    )

                listing = response.json()
                for msg_data in _flatten_reddit_listing(listing):
                    msg_id = str(msg_data.get("name") or msg_data.get("id") or "")
                    if msg_id and msg_id not in raw_by_id:
                        raw_by_id[msg_id] = msg_data

                after = (listing.get("data") or {}).get("after")
                if not after:
                    break

                remaining = _parse_float_header(
                    response.headers, "X-Ratelimit-Remaining"
                )
                if remaining is not None and remaining < 1:
                    reset = _parse_float_header(response.headers, "X-Ratelimit-Reset")
                    if reset is not None and 0 < reset <= MAX_RATE_LIMIT_SLEEP_SECONDS:
                        await asyncio.sleep(reset)
                    else:
                        break

        return _group_and_normalize_pms(list(raw_by_id.values()), my_username)


def _group_and_normalize_pms(raw_messages: list[dict], my_username: str) -> list[dict]:
    """Group Reddit PMs by ``first_message_name`` and normalize each entry.

    Args:
        raw_messages: Deduplicated raw ``t4`` message dicts from Reddit.
        my_username: Lowercase Reddit username of the authenticated user.

    Returns:
        Flattened list of normalized message dicts grouped by thread and ordered
        chronologically by ``created_utc``.
    """
    threads: dict[str, list[RedditPrivateMessage]] = defaultdict(list)

    for msg_data in raw_messages:
        msg_id = str(msg_data.get("name") or msg_data.get("id") or "")
        thread_id = str(
            msg_data.get("first_message_name") or msg_data.get("name") or msg_id
        )
        author = msg_data.get("author")
        dest = msg_data.get("dest")
        is_me = bool(isinstance(author, str) and author.lower() == my_username)

        normalized = RedditPrivateMessage(
            id=msg_id,
            thread_id=thread_id,
            author=author,
            dest=dest,
            is_me=is_me,
            subject=str(msg_data.get("subject") or ""),
            body=str(msg_data.get("body") or ""),
            created_utc=float(msg_data.get("created_utc") or 0.0),
        )
        threads[thread_id].append(normalized)

    ordered_threads = []
    for thread_messages in threads.values():
        thread_messages.sort(key=lambda item: item.created_utc)
        ordered_threads.append(thread_messages)

    ordered_threads.sort(key=lambda items: items[0].created_utc)
    return [message.model_dump() for thread in ordered_threads for message in thread]


def get_reddit_auth_url(state: str) -> str:
    """Build the Reddit OAuth2 authorization URL using environment credentials.

    Args:
        state: Application-generated CSRF state value.

    Returns:
        URL-encoded Reddit authorization URL.
    """
    client_id, client_secret, redirect_uri, user_agent = _resolve_oauth_credentials()
    return RedditOAuth(client_id, client_secret, redirect_uri, user_agent).get_auth_url(
        state
    )


async def exchange_reddit_code(code: str) -> dict:
    """Exchange a Reddit authorization code using environment credentials.

    Args:
        code: Single-use authorization code returned to the callback URI.

    Returns:
        Dictionary containing ``access_token``, ``refresh_token``,
        ``expires_in``, and ``scope``.
    """
    client_id, client_secret, redirect_uri, user_agent = _resolve_oauth_credentials()
    return await RedditOAuth(
        client_id, client_secret, redirect_uri, user_agent
    ).exchange_code(code)


async def refresh_reddit_token(refresh_token: str) -> dict:
    """Refresh an expired Reddit access token using environment credentials.

    Args:
        refresh_token: Long-lived Reddit OAuth2 refresh token.

    Returns:
        Dictionary containing ``access_token``, ``refresh_token``,
        ``expires_in``, and ``scope``.
    """
    client_id, client_secret, redirect_uri, user_agent = _resolve_oauth_credentials()
    return await RedditOAuth(
        client_id, client_secret, redirect_uri, user_agent
    ).refresh_token(refresh_token)


async def get_reddit_user_profile(access_token: str) -> dict:
    """Fetch the authenticated Reddit user's profile (``id`` and ``name``).

    Args:
        access_token: Valid Reddit OAuth2 bearer token.

    Returns:
        Dictionary with ``id`` and ``name``.
    """
    user_agent = _resolve_user_agent()
    client = RedditOAuth("", "", "", user_agent)
    return await client.get_user_profile(access_token)


async def fetch_reddit_pms(access_token: str, max_pages: int = 10) -> list[dict]:
    """Fetch and normalize Reddit private message threads for RAG ingestion.

    Args:
        access_token: Valid Reddit OAuth2 bearer token.
        max_pages: Maximum number of pages (100 messages/page) to fetch.

    Returns:
        Chronologically ordered list of normalized message dictionaries grouped
        by ``first_message_name``.
    """
    user_agent = _resolve_user_agent()
    client = RedditOAuth("", "", "", user_agent)
    return await client.fetch_pms(access_token, max_pages=max_pages)
