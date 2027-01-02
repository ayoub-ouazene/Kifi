"""Unit tests for environment-backed Google OAuth configuration."""

import importlib

from auth import config as auth_config


def test_oauth_config_loads_defaults_and_env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "gid-test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "gsec-test")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "https://example.org/auth/google/cb")

    reloaded = importlib.reload(auth_config)
    cfg = reloaded.settings
    assert cfg.google_client_id == "gid-test"
    assert cfg.google_client_secret == "gsec-test"
    assert cfg.google_redirect_uri == "https://example.org/auth/google/cb"
