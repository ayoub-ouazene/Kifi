"""Unit tests for environment-backed OAuth configuration."""

import importlib

from auth import config as auth_config


def test_oauth_config_loads_defaults_and_env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "gid-test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "gsec-test")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "https://example.org/auth/google/cb")
    monkeypatch.setenv("META_APP_ID", "mid-test")
    monkeypatch.setenv("META_APP_SECRET", "msec-test")
    monkeypatch.setenv("META_REDIRECT_URI", "https://example.org/auth/meta/cb")

    reloaded = importlib.reload(auth_config)
    cfg = reloaded.settings
    assert cfg.google_client_id == "gid-test"
    assert cfg.google_client_secret == "gsec-test"
    assert cfg.google_redirect_uri == "https://example.org/auth/google/cb"
    assert cfg.meta_app_id == "mid-test"
    assert cfg.meta_app_secret == "msec-test"
    assert cfg.meta_redirect_uri == "https://example.org/auth/meta/cb"
