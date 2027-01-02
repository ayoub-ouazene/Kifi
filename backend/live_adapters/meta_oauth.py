"""Meta channel connection OAuth, asset discovery, and app webhook subscriptions.

Covers business messaging channel onboarding for Facebook Messenger, Instagram
(both Unified Login via Facebook Login for Business and standalone Instagram Login),
and WhatsApp Business Cloud API—strictly separate from user SSO authentication
and strictly prohibiting reuse of ``/webhooks/meta/*`` as an OAuth redirect URI.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx

from .config import settings
from .exceptions import MetaChannelOAuthError
from .schemas import (
    MetaAuthMode,
    MetaChannelAsset,
    MetaOAuthTokenResult,
    MetaSubscriptionResult,
    MetaWebhookPlatform,
)

logger = logging.getLogger(__name__)

_DEFAULT_FACEBOOK_DIALOG_BASE = "https://www.facebook.com"
_DEFAULT_INSTAGRAM_AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
_DEFAULT_INSTAGRAM_TOKEN_URL = "https://api.instagram.com/oauth/access_token"

_MESSENGER_DEFAULT_SCOPES: tuple[str, ...] = (
    "pages_messaging",
    "pages_show_list",
    "pages_manage_metadata",
)
_IG_FB_DEFAULT_SCOPES: tuple[str, ...] = (
    "instagram_basic",
    "instagram_manage_messages",
    "pages_show_list",
    "pages_manage_metadata",
)
_IG_LOGIN_DEFAULT_SCOPES: tuple[str, ...] = (
    "instagram_business_basic",
    "instagram_business_manage_messages",
)
_WHATSAPP_DEFAULT_SCOPES: tuple[str, ...] = (
    "whatsapp_business_management",
    "whatsapp_business_messaging",
    "business_management",
)
_DEFAULT_SUBSCRIBED_FIELDS: dict[MetaWebhookPlatform, tuple[str, ...]] = {
    "messenger": ("messages", "messaging_handovers"),
    "instagram": ("messages",),
    "whatsapp": ("messages",),
}


class MetaChannelConnectionStore(Protocol):
    """Injectable store for persisting connected Meta channel assets and tokens."""

    async def save_channel_asset(
        self, workspace_id: str, persona_id: str, asset: MetaChannelAsset
    ) -> None:
        """Persist or update a connected Meta channel asset for a workspace."""
        ...

    async def list_channel_assets(
        self, workspace_id: str, platform: MetaWebhookPlatform | None = None
    ) -> list[MetaChannelAsset]:
        """List connected Meta assets for *workspace_id*, optionally filtered."""
        ...

    async def remove_channel_asset(
        self, workspace_id: str, platform: MetaWebhookPlatform, account_id: str
    ) -> bool:
        """Disconnect and remove a Meta channel asset, returning ``True`` if removed."""
        ...


class InMemoryMetaChannelConnectionStore:
    """In-memory :class:`MetaChannelConnectionStore` for standalone testing."""

    def __init__(self) -> None:
        """Initialize an empty workspace-scoped Meta asset registry."""
        self._assets: dict[
            tuple[str, MetaWebhookPlatform, str], tuple[str, MetaChannelAsset]
        ] = {}

    async def save_channel_asset(
        self, workspace_id: str, persona_id: str, asset: MetaChannelAsset
    ) -> None:
        """Store a deep copy of *asset* keyed by ``(workspace_id, platform, account_id)``."""
        self._assets[(workspace_id, asset.platform, asset.account_id)] = (
            persona_id,
            asset.model_copy(deep=True),
        )

    async def list_channel_assets(
        self, workspace_id: str, platform: MetaWebhookPlatform | None = None
    ) -> list[MetaChannelAsset]:
        """Return stored channel assets for *workspace_id*."""
        results: list[MetaChannelAsset] = []
        for (ws, plat, _acc_id), (_persona_id, asset) in self._assets.items():
            if ws == workspace_id and (platform is None or plat == platform):
                results.append(asset.model_copy(deep=True))
        return results

    async def remove_channel_asset(
        self, workspace_id: str, platform: MetaWebhookPlatform, account_id: str
    ) -> bool:
        """Delete a stored channel asset if present."""
        return self._assets.pop((workspace_id, platform, account_id), None) is not None


def _parse_scopes(raw_scopes: Any) -> list[str]:
    """Normalize comma- or space-delimited scope strings or lists."""
    if isinstance(raw_scopes, list):
        return [str(s).strip() for s in raw_scopes if str(s).strip()]
    if isinstance(raw_scopes, str):
        cleaned = raw_scopes.replace(",", " ").split()
        return [part.strip() for part in cleaned if part.strip()]
    return []


def _extract_graph_error_message(response: httpx.Response) -> str:
    """Extract a safe error description from a Meta HTTP failure without leaking secrets."""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or "").strip()
            code = err.get("code")
            if msg:
                return f"HTTP {response.status_code} (code={code}): {msg}"
        if payload.get("error_message"):
            return f"HTTP {response.status_code}: {payload['error_message']}"
    return f"HTTP {response.status_code}"


class MetaChannelOAuthClient:
    """Async Meta OAuth client for Messenger, Instagram, and WhatsApp channels.

    Supports Facebook Page Login (Messenger), Instagram Unified Login
    (Facebook Login for Business with ``config_id``), standalone Instagram
    Login, and WhatsApp Embedded Signup / Business asset discovery.

    Args:
        app_id: Meta Business App ID (defaults to ``META_APP_ID``).
        app_secret: Meta App Secret (defaults to ``META_APP_SECRET``).
        redirect_uri: Dedicated OAuth callback URI (defaults to
            ``META_CHANNEL_REDIRECT_URI``; never a ``/webhooks/meta/*`` URL).
        graph_api_version: Meta Graph API version prefix (default ``"v27.0"``).
        fb_graph_base_url: Facebook Graph base URL (default ``https://graph.facebook.com``).
        ig_graph_base_url: Instagram Graph base URL (default ``https://graph.instagram.com``).
        ig_app_id: Optional child Instagram App ID for standalone IG Login.
        ig_app_secret: Optional child Instagram App Secret for standalone IG Login.
        ig_unified_login_config_id: Optional ``config_id`` for IG Unified Login.
        whatsapp_embedded_signup_config_id: Optional ``config_id`` for WA Embedded Signup.
        client: Optional pre-configured ``httpx.AsyncClient`` (useful for tests).
    """

    def __init__(
        self,
        *,
        app_id: str | None = None,
        app_secret: str | None = None,
        redirect_uri: str | None = None,
        graph_api_version: str | None = None,
        fb_graph_base_url: str | None = None,
        ig_graph_base_url: str | None = None,
        ig_app_id: str | None = None,
        ig_app_secret: str | None = None,
        ig_unified_login_config_id: str | None = None,
        whatsapp_embedded_signup_config_id: str | None = None,
        facebook_dialog_base_url: str = _DEFAULT_FACEBOOK_DIALOG_BASE,
        instagram_authorize_url: str = _DEFAULT_INSTAGRAM_AUTHORIZE_URL,
        instagram_token_url: str = _DEFAULT_INSTAGRAM_TOKEN_URL,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initialize Meta channel OAuth credentials and Graph API endpoints."""
        self.app_id = (app_id if app_id is not None else settings.meta_app_id or "").strip()
        self.app_secret = (
            app_secret if app_secret is not None else settings.meta_app_secret or ""
        ).strip()
        self.redirect_uri = (
            redirect_uri
            if redirect_uri is not None
            else settings.meta_channel_redirect_uri or ""
        ).strip()
        self.graph_api_version = (
            graph_api_version or settings.meta_graph_api_version
        ).strip()
        self.fb_graph_base_url = (
            (fb_graph_base_url or settings.meta_fb_graph_base_url).strip().rstrip("/")
        )
        self.ig_graph_base_url = (
            (ig_graph_base_url or settings.meta_ig_graph_base_url).strip().rstrip("/")
        )
        self.ig_app_id = (
            ig_app_id
            if ig_app_id is not None
            else settings.meta_ig_app_id or self.app_id
        ).strip()
        self.ig_app_secret = (
            ig_app_secret
            if ig_app_secret is not None
            else settings.meta_ig_app_secret or self.app_secret
        ).strip()
        self.ig_unified_login_config_id = (
            ig_unified_login_config_id
            if ig_unified_login_config_id is not None
            else settings.meta_ig_unified_login_config_id
        )
        self.whatsapp_embedded_signup_config_id = (
            whatsapp_embedded_signup_config_id
            if whatsapp_embedded_signup_config_id is not None
            else settings.meta_whatsapp_embedded_signup_config_id
        )
        self.facebook_dialog_base_url = facebook_dialog_base_url.rstrip("/")
        self.instagram_authorize_url = instagram_authorize_url
        self.instagram_token_url = instagram_token_url
        self._client = client

    def _require_redirect_uri(self) -> str:
        if not self.redirect_uri:
            raise MetaChannelOAuthError(
                "META_CHANNEL_REDIRECT_URI must be configured for Meta channel OAuth"
            )
        if not self.redirect_uri.startswith(("http://", "https://")):
            raise MetaChannelOAuthError(
                "META_CHANNEL_REDIRECT_URI must be an http:// or https:// URL"
            )
        if "/webhooks/meta/" in self.redirect_uri:
            raise MetaChannelOAuthError(
                "META_CHANNEL_REDIRECT_URI must never reuse a /webhooks/meta/* endpoint"
            )
        return self.redirect_uri

    def _resolve_auth_mode(
        self, platform: MetaWebhookPlatform, auth_mode: MetaAuthMode | None = None
    ) -> MetaAuthMode:
        if auth_mode is not None:
            return auth_mode
        if platform == "instagram":
            return "unified_login" if self.ig_unified_login_config_id else "instagram_login"
        return "facebook_page"

    def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.AsyncClient(timeout=15.0), True

    def get_authorize_url(
        self,
        platform: MetaWebhookPlatform,
        state: str,
        *,
        auth_mode: MetaAuthMode | None = None,
        config_id: str | None = None,
        scopes: list[str] | None = None,
    ) -> str:
        """Build the Meta OAuth authorization URL for connecting a messaging channel.

        Args:
            platform: Target channel (``"messenger"``, ``"instagram"``, or ``"whatsapp"``).
            state: Single-use CSRF state generated by the backend session store.
            auth_mode: Optional explicit mode (``"unified_login"``, ``"facebook_page"``,
                or ``"instagram_login"``). Defaults to ``"unified_login"`` for Instagram
                when ``META_IG_UNIFIED_LOGIN_CONFIG_ID`` is set, else ``"instagram_login"``,
                and ``"facebook_page"`` for Messenger/WhatsApp.
            config_id: Optional Facebook Login for Business configuration ID override.
            scopes: Optional explicit permission scopes overriding defaults.

        Returns:
            URL-encoded authorization dialog URL.

        Raises:
            MetaChannelOAuthError: If required credentials, ``state``, ``redirect_uri``,
                or Unified Login ``config_id`` are missing or invalid.
        """
        cleaned_state = (state or "").strip()
        if not cleaned_state:
            raise MetaChannelOAuthError("OAuth CSRF state must not be empty")
        redirect_uri = self._require_redirect_uri()
        resolved_mode = self._resolve_auth_mode(platform, auth_mode)

        if platform == "instagram" and resolved_mode == "instagram_login":
            if not self.ig_app_id:
                raise MetaChannelOAuthError(
                    "META_IG_APP_ID or META_APP_ID must be configured for Instagram Login"
                )
            scope_list = scopes if scopes is not None else list(_IG_LOGIN_DEFAULT_SCOPES)
            params = {
                "client_id": self.ig_app_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": ",".join(scope_list),
                "state": cleaned_state,
            }
            return f"{self.instagram_authorize_url}?{urlencode(params)}"

        if not self.app_id:
            raise MetaChannelOAuthError("META_APP_ID must be configured")

        params_fb: dict[str, str] = {
            "client_id": self.app_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": cleaned_state,
        }
        if platform == "instagram" and resolved_mode == "unified_login":
            chosen_config = (config_id or self.ig_unified_login_config_id or "").strip()
            if not chosen_config:
                raise MetaChannelOAuthError(
                    "META_IG_UNIFIED_LOGIN_CONFIG_ID (config_id) is required for Instagram Unified Login"
                )
            params_fb["config_id"] = chosen_config
            params_fb["override_default_response_type"] = "true"
        elif platform == "whatsapp":
            chosen_wa_config = (
                config_id or self.whatsapp_embedded_signup_config_id or ""
            ).strip()
            if chosen_wa_config:
                params_fb["config_id"] = chosen_wa_config
                params_fb["override_default_response_type"] = "true"
            else:
                scope_list = (
                    scopes if scopes is not None else list(_WHATSAPP_DEFAULT_SCOPES)
                )
                params_fb["scope"] = ",".join(scope_list)
        elif platform == "instagram":
            scope_list = scopes if scopes is not None else list(_IG_FB_DEFAULT_SCOPES)
            params_fb["scope"] = ",".join(scope_list)
        else:
            scope_list = (
                scopes if scopes is not None else list(_MESSENGER_DEFAULT_SCOPES)
            )
            params_fb["scope"] = ",".join(scope_list)

        return (
            f"{self.facebook_dialog_base_url}/{self.graph_api_version}/dialog/oauth"
            f"?{urlencode(params_fb)}"
        )

    async def exchange_code(
        self,
        code: str,
        *,
        platform: MetaWebhookPlatform = "messenger",
        auth_mode: MetaAuthMode | None = None,
        upgrade_long_lived: bool = True,
    ) -> MetaOAuthTokenResult:
        """Exchange a Meta OAuth authorization ``code`` for an access token.

        Non-expiring Business Integration System User tokens (where Meta omits
        or returns ``expires_in <= 0``) are returned as-is without calling
        ``fb_exchange_token``.
        """
        cleaned_code = (code or "").strip()
        if not cleaned_code:
            raise MetaChannelOAuthError("Authorization code must not be empty")
        redirect_uri = self._require_redirect_uri()
        resolved_mode = self._resolve_auth_mode(platform, auth_mode)

        client, owns_client = self._get_client()
        try:
            if platform == "instagram" and resolved_mode == "instagram_login":
                if not self.ig_app_id or not self.ig_app_secret:
                    raise MetaChannelOAuthError(
                        "META_IG_APP_ID/META_APP_ID and secret must be configured"
                    )
                resp = await client.post(
                    self.instagram_token_url,
                    data={
                        "client_id": self.ig_app_id,
                        "client_secret": self.ig_app_secret,
                        "grant_type": "authorization_code",
                        "redirect_uri": redirect_uri,
                        "code": cleaned_code,
                    },
                )
                if resp.status_code != 200:
                    raise MetaChannelOAuthError(
                        f"Instagram token exchange failed: {_extract_graph_error_message(resp)}"
                    )
                data = resp.json()
                token = str(data.get("access_token") or "").strip()
                if not token:
                    raise MetaChannelOAuthError(
                        "Instagram token response missing access_token"
                    )
                ig_user_id = (
                    str(data["user_id"]).strip()
                    if data.get("user_id") is not None
                    else None
                )
                scopes = _parse_scopes(data.get("permissions"))
                expires_in = (
                    int(data["expires_in"])
                    if isinstance(data.get("expires_in"), (int, float))
                    else None
                )

                if upgrade_long_lived:
                    ll_resp = await client.get(
                        f"{self.ig_graph_base_url}/access_token",
                        params={
                            "grant_type": "ig_exchange_token",
                            "client_secret": self.ig_app_secret,
                            "access_token": token,
                        },
                    )
                    if ll_resp.status_code != 200:
                        raise MetaChannelOAuthError(
                            "Instagram long-lived token exchange failed: "
                            f"{_extract_graph_error_message(ll_resp)}"
                        )
                    ll_data = ll_resp.json()
                    if ll_data.get("access_token"):
                        token = str(ll_data["access_token"]).strip()
                    if isinstance(ll_data.get("expires_in"), (int, float)):
                        expires_in = int(ll_data["expires_in"])

                return MetaOAuthTokenResult(
                    access_token=token,
                    expires_in=expires_in,
                    granted_scopes=scopes,
                    user_id=ig_user_id,
                )

            if not self.app_id or not self.app_secret:
                raise MetaChannelOAuthError(
                    "META_APP_ID and META_APP_SECRET must be configured"
                )
            resp = await client.get(
                f"{self.fb_graph_base_url}/{self.graph_api_version}/oauth/access_token",
                params={
                    "client_id": self.app_id,
                    "client_secret": self.app_secret,
                    "redirect_uri": redirect_uri,
                    "code": cleaned_code,
                },
            )
            if resp.status_code != 200:
                raise MetaChannelOAuthError(
                    f"Meta OAuth code exchange failed: {_extract_graph_error_message(resp)}"
                )
            data = resp.json()
            token = str(data.get("access_token") or "").strip()
            if not token:
                raise MetaChannelOAuthError("Meta token response missing access_token")
            token_type = str(data.get("token_type") or "bearer").strip()
            expires_in = (
                int(data["expires_in"])
                if isinstance(data.get("expires_in"), (int, float))
                else None
            )

            # Only exchange short-lived tokens; leave non-expiring SUAT tokens untouched.
            if upgrade_long_lived and expires_in is not None and expires_in > 0:
                ll_resp = await client.get(
                    f"{self.fb_graph_base_url}/{self.graph_api_version}/oauth/access_token",
                    params={
                        "grant_type": "fb_exchange_token",
                        "client_id": self.app_id,
                        "client_secret": self.app_secret,
                        "fb_exchange_token": token,
                    },
                )
                if ll_resp.status_code != 200:
                    raise MetaChannelOAuthError(
                        "Meta long-lived token exchange failed: "
                        f"{_extract_graph_error_message(ll_resp)}"
                    )
                ll_data = ll_resp.json()
                if ll_data.get("access_token"):
                    token = str(ll_data["access_token"]).strip()
                if isinstance(ll_data.get("expires_in"), (int, float)):
                    expires_in = int(ll_data["expires_in"])

            return MetaOAuthTokenResult(
                access_token=token,
                token_type=token_type,
                expires_in=expires_in,
            )
        except httpx.HTTPError as exc:
            raise MetaChannelOAuthError(
                f"Network error during Meta token exchange: {exc}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def inspect_granted_permissions(self, access_token: str) -> list[str]:
        """Query ``/me/permissions`` and return granted permission names."""
        token = (access_token or "").strip()
        if not token:
            raise MetaChannelOAuthError("access_token must not be empty")
        client, owns_client = self._get_client()
        try:
            resp = await client.get(
                f"{self.fb_graph_base_url}/{self.graph_api_version}/me/permissions",
                params={"access_token": token},
            )
            if resp.status_code != 200:
                raise MetaChannelOAuthError(
                    f"Failed reading Meta permissions: {_extract_graph_error_message(resp)}"
                )
            rows = resp.json().get("data")
            if not isinstance(rows, list):
                return []
            return [
                str(row["permission"]).strip()
                for row in rows
                if isinstance(row, dict)
                and row.get("status") == "granted"
                and row.get("permission")
            ]
        except httpx.HTTPError as exc:
            raise MetaChannelOAuthError(
                f"Network error reading Meta permissions: {exc}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def discover_messenger_pages(
        self, user_access_token: str
    ) -> list[MetaChannelAsset]:
        """Fetch authorized Facebook Pages and Page access tokens via ``/me/accounts``."""
        token = (user_access_token or "").strip()
        if not token:
            raise MetaChannelOAuthError("user_access_token must not be empty")
        client, owns_client = self._get_client()
        try:
            resp = await client.get(
                f"{self.fb_graph_base_url}/{self.graph_api_version}/me/accounts",
                params={
                    "fields": "id,name,access_token,tasks,instagram_business_account{id,username,name}",
                    "access_token": token,
                },
            )
            if resp.status_code != 200:
                raise MetaChannelOAuthError(
                    f"Failed discovering Facebook Pages: {_extract_graph_error_message(resp)}"
                )
            pages = resp.json().get("data")
            if not isinstance(pages, list):
                return []
            assets: list[MetaChannelAsset] = []
            for page in pages:
                if not isinstance(page, dict):
                    continue
                page_id = str(page.get("id") or "").strip()
                page_token = str(page.get("access_token") or token).strip()
                if not page_id or not page_token:
                    continue
                page_name = str(page.get("name") or page_id).strip()
                ig_biz = page.get("instagram_business_account")
                raw_meta: dict[str, Any] = {}
                if isinstance(page.get("tasks"), list):
                    raw_meta["tasks"] = page["tasks"]
                if isinstance(ig_biz, dict) and ig_biz.get("id"):
                    raw_meta["instagram_business_account"] = {
                        "id": str(ig_biz["id"]),
                        "username": ig_biz.get("username"),
                        "name": ig_biz.get("name"),
                    }
                assets.append(
                    MetaChannelAsset(
                        platform="messenger",
                        account_id=page_id,
                        display_name=page_name,
                        access_token=page_token,
                        auth_mode="facebook_page",
                        linked_page_id=page_id,
                        raw_metadata=raw_meta,
                    )
                )
            return assets
        except httpx.HTTPError as exc:
            raise MetaChannelOAuthError(
                f"Network error discovering Facebook Pages: {exc}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def discover_instagram_assets(
        self,
        access_token: str,
        *,
        auth_mode: MetaAuthMode = "unified_login",
    ) -> list[MetaChannelAsset]:
        """Discover Instagram Professional accounts for standalone IG or Unified/FB Login."""
        token = (access_token or "").strip()
        if not token:
            raise MetaChannelOAuthError("access_token must not be empty")
        client, owns_client = self._get_client()
        try:
            if auth_mode == "instagram_login":
                resp = await client.get(
                    f"{self.ig_graph_base_url}/{self.graph_api_version}/me",
                    params={
                        "fields": "user_id,id,username,name,account_type",
                        "access_token": token,
                    },
                )
                if resp.status_code != 200:
                    raise MetaChannelOAuthError(
                        "Failed reading standalone Instagram profile: "
                        f"{_extract_graph_error_message(resp)}"
                    )
                profile = resp.json()
                ig_id = str(profile.get("user_id") or profile.get("id") or "").strip()
                if not ig_id:
                    raise MetaChannelOAuthError(
                        "Instagram /me response missing user_id/id"
                    )
                username = str(profile.get("username") or "").strip() or None
                display_name = str(
                    profile.get("name") or (f"@{username}" if username else ig_id)
                ).strip()
                return [
                    MetaChannelAsset(
                        platform="instagram",
                        account_id=ig_id,
                        display_name=display_name,
                        access_token=token,
                        auth_mode="instagram_login",
                        username=username,
                        raw_metadata={
                            k: v
                            for k, v in {"account_type": profile.get("account_type")}.items()
                            if v is not None
                        },
                    )
                ]

            resp = await client.get(
                f"{self.fb_graph_base_url}/{self.graph_api_version}/me/accounts",
                params={
                    "fields": "id,name,access_token,instagram_business_account{id,username,name}",
                    "access_token": token,
                },
            )
            if resp.status_code != 200:
                raise MetaChannelOAuthError(
                    "Failed discovering Page-linked Instagram accounts: "
                    f"{_extract_graph_error_message(resp)}"
                )
            assets: list[MetaChannelAsset] = []
            seen_ids: set[str] = set()
            pages = resp.json().get("data")
            if isinstance(pages, list):
                for page in pages:
                    if not isinstance(page, dict):
                        continue
                    ig_biz = page.get("instagram_business_account")
                    if not isinstance(ig_biz, dict) or not ig_biz.get("id"):
                        continue
                    ig_id = str(ig_biz["id"]).strip()
                    if not ig_id or ig_id in seen_ids:
                        continue
                    seen_ids.add(ig_id)
                    page_id = str(page.get("id") or "").strip() or None
                    asset_token = str(page.get("access_token") or token).strip()
                    username = (
                        str(ig_biz.get("username") or "").strip().lstrip("@") or None
                    )
                    display_name = str(
                        ig_biz.get("name") or (f"@{username}" if username else ig_id)
                    ).strip()
                    assets.append(
                        MetaChannelAsset(
                            platform="instagram",
                            account_id=ig_id,
                            display_name=display_name,
                            access_token=asset_token,
                            auth_mode=auth_mode,
                            linked_page_id=page_id,
                            username=username,
                        )
                    )

            # Page-less Unified Login fallback: inspect /me/instagram_accounts if empty.
            if not assets and auth_mode == "unified_login":
                ig_edge = await client.get(
                    f"{self.fb_graph_base_url}/{self.graph_api_version}/me/instagram_accounts",
                    params={
                        "fields": "id,username,name",
                        "access_token": token,
                    },
                )
                if ig_edge.status_code == 200:
                    ig_rows = ig_edge.json().get("data")
                    if isinstance(ig_rows, list):
                        for row in ig_rows:
                            if not isinstance(row, dict) or not row.get("id"):
                                continue
                            ig_id = str(row["id"]).strip()
                            if not ig_id or ig_id in seen_ids:
                                continue
                            seen_ids.add(ig_id)
                            username = (
                                str(row.get("username") or "").strip().lstrip("@")
                                or None
                            )
                            display_name = str(
                                row.get("name") or (f"@{username}" if username else ig_id)
                            ).strip()
                            assets.append(
                                MetaChannelAsset(
                                    platform="instagram",
                                    account_id=ig_id,
                                    display_name=display_name,
                                    access_token=token,
                                    auth_mode="unified_login",
                                    username=username,
                                )
                            )

            return assets
        except httpx.HTTPError as exc:
            raise MetaChannelOAuthError(
                f"Network error discovering Instagram assets: {exc}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def discover_whatsapp_assets(
        self,
        access_token: str,
        *,
        waba_id: str | None = None,
    ) -> list[MetaChannelAsset]:
        """Discover WhatsApp Business Cloud API phone numbers under one or more WABAs."""
        token = (access_token or "").strip()
        if not token:
            raise MetaChannelOAuthError("access_token must not be empty")
        client, owns_client = self._get_client()
        try:
            waba_ids: list[str] = []
            if waba_id and waba_id.strip():
                waba_ids.append(waba_id.strip())
            else:
                biz_resp = await client.get(
                    f"{self.fb_graph_base_url}/{self.graph_api_version}/me/businesses",
                    params={
                        "fields": "id,name,owned_whatsapp_business_accounts{id,name}",
                        "access_token": token,
                    },
                )
                if biz_resp.status_code != 200:
                    raise MetaChannelOAuthError(
                        "Failed discovering WhatsApp Business Accounts: "
                        f"{_extract_graph_error_message(biz_resp)}"
                    )
                businesses = biz_resp.json().get("data")
                if isinstance(businesses, list):
                    for biz in businesses:
                        if not isinstance(biz, dict):
                            continue
                        owned = biz.get("owned_whatsapp_business_accounts")
                        wabas = owned.get("data") if isinstance(owned, dict) else None
                        if isinstance(wabas, list):
                            for waba in wabas:
                                if isinstance(waba, dict) and waba.get("id"):
                                    wid = str(waba["id"]).strip()
                                    if wid and wid not in waba_ids:
                                        waba_ids.append(wid)

            assets: list[MetaChannelAsset] = []
            for wid in waba_ids:
                pn_resp = await client.get(
                    f"{self.fb_graph_base_url}/{self.graph_api_version}/{wid}/phone_numbers",
                    params={
                        "fields": "id,display_phone_number,verified_name,quality_rating",
                        "access_token": token,
                    },
                )
                if pn_resp.status_code != 200:
                    raise MetaChannelOAuthError(
                        f"Failed listing WhatsApp numbers for WABA {wid}: "
                        f"{_extract_graph_error_message(pn_resp)}"
                    )
                phones = pn_resp.json().get("data")
                if not isinstance(phones, list):
                    continue
                for pn in phones:
                    if not isinstance(pn, dict) or not pn.get("id"):
                        continue
                    pn_id = str(pn["id"]).strip()
                    display_num = str(pn.get("display_phone_number") or "").strip() or None
                    verified_name = str(
                        pn.get("verified_name") or display_num or pn_id
                    ).strip()
                    raw_meta: dict[str, Any] = {}
                    if pn.get("quality_rating"):
                        raw_meta["quality_rating"] = pn["quality_rating"]
                    assets.append(
                        MetaChannelAsset(
                            platform="whatsapp",
                            account_id=pn_id,
                            display_name=verified_name,
                            access_token=token,
                            auth_mode="facebook_page",
                            waba_id=wid,
                            display_phone_number=display_num,
                            raw_metadata=raw_meta,
                        )
                    )
            return assets
        except httpx.HTTPError as exc:
            raise MetaChannelOAuthError(
                f"Network error discovering WhatsApp numbers: {exc}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

    async def discover_assets(
        self,
        platform: MetaWebhookPlatform,
        access_token: str,
        *,
        auth_mode: MetaAuthMode | None = None,
        waba_id: str | None = None,
    ) -> list[MetaChannelAsset]:
        """Dispatch asset discovery cleanly by *platform*."""
        if platform == "messenger":
            return await self.discover_messenger_pages(access_token)
        if platform == "instagram":
            resolved_mode = self._resolve_auth_mode("instagram", auth_mode)
            return await self.discover_instagram_assets(
                access_token, auth_mode=resolved_mode
            )
        return await self.discover_whatsapp_assets(access_token, waba_id=waba_id)

    async def subscribe_app(
        self,
        platform: MetaWebhookPlatform,
        account_id: str,
        access_token: str,
        *,
        auth_mode: MetaAuthMode | None = None,
        subscribed_fields: list[str] | None = None,
    ) -> MetaSubscriptionResult:
        """Subscribe a Page, Instagram account, or WABA to Kifi's webhooks."""
        target_id = (account_id or "").strip()
        token = (access_token or "").strip()
        if not target_id or not token:
            raise MetaChannelOAuthError(
                "account_id and access_token are required for subscribed_apps"
            )
        resolved_mode = self._resolve_auth_mode(platform, auth_mode)
        fields = (
            list(subscribed_fields)
            if subscribed_fields is not None
            else list(_DEFAULT_SUBSCRIBED_FIELDS[platform])
        )
        base = (
            self.ig_graph_base_url
            if platform == "instagram" and resolved_mode == "instagram_login"
            else self.fb_graph_base_url
        )
        url = f"{base}/{self.graph_api_version}/{target_id}/subscribed_apps"
        params: dict[str, str] = {"access_token": token}
        if platform != "whatsapp" and fields:
            params["subscribed_fields"] = ",".join(fields)

        client, owns_client = self._get_client()
        try:
            resp = await client.post(url, params=params)
            if resp.status_code != 200:
                raise MetaChannelOAuthError(
                    f"Meta subscribed_apps failed for ({platform}, {target_id}): "
                    f"{_extract_graph_error_message(resp)}"
                )
            data = resp.json()
            ok = bool(data.get("success", True))
            return MetaSubscriptionResult(
                platform=platform,
                account_id=target_id,
                subscribed=ok,
                subscribed_fields=fields,
            )
        except httpx.HTTPError as exc:
            raise MetaChannelOAuthError(
                f"Network error subscribing app for ({platform}, {target_id}): {exc}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()
