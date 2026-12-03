"""Tests for backend/core/config.py: secrets from environment variables,
strict production checks, and secrets kept out of logs."""

import logging

import pytest
from cryptography.fernet import Fernet

import backend.core.config as settings_module
from backend.core.config import ConfigError, load_settings

ENV_VARS = [
    "APP_URL", "OAUTH_REDIRECT_URI", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_CLIENT_SECRETS",
    "TOKEN_ENCRYPTION_KEY", "DATABASE_PATH", "SESSION_DAYS", "COOKIE_SECURE", "FRONTEND_DIST",
]
CLIENT_ID = "1234-abc.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-super-secret-value"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Start each test with none of our variables set and no .env loaded,
    in an empty folder (so no credentials.json exists)."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings_module, "load_dotenv", lambda **kw: None)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def production(monkeypatch):
    """Production mode with every required secret set; tests remove one at a time."""
    monkeypatch.setenv("APP_URL", "https://scheduler.example.com")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())


# --------------------------------------------------------------------------- #
# Google OAuth client
# --------------------------------------------------------------------------- #
def test_client_credentials_from_environment_need_no_file(monkeypatch):
    """GOOGLE_CLIENT_ID/SECRET build the client config in memory: no credentials.json."""
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    client = load_settings().oauth_client
    assert client == {"web": {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    }}


@pytest.mark.parametrize("only", ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"])
def test_half_configured_client_is_an_error(monkeypatch, only):
    """Setting just one of the pair is a mistake worth stopping for."""
    monkeypatch.setenv(only, "value")
    with pytest.raises(ConfigError, match="both"):
        load_settings()


def test_empty_values_count_as_unset(monkeypatch):
    """An empty variable (e.g. a blank line in a secrets file) doesn't count as set."""
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "  ")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")
    assert load_settings().oauth_client == "credentials.json"


def test_development_falls_back_to_credentials_file(caplog):
    """Locally, without the variables, the downloaded file is used (with a warning if missing)."""
    with caplog.at_level(logging.WARNING):
        assert load_settings().oauth_client == "credentials.json"
    assert "No Google OAuth client configured" in caplog.text


def test_custom_credentials_file_path(monkeypatch, tmp_path):
    """GOOGLE_CLIENT_SECRETS points the fallback at another file."""
    path = tmp_path / "client.json"
    path.write_text("{}")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRETS", str(path))
    assert load_settings().oauth_client == str(path)


# --------------------------------------------------------------------------- #
# Production mode
# --------------------------------------------------------------------------- #
def test_production_with_all_secrets_starts(production):
    """With every secret provided, production settings load, with a secure cookie."""
    s = load_settings()
    assert s.cookie_secure is True
    assert s.redirect_uri == "https://scheduler.example.com/auth/callback"
    assert isinstance(s.oauth_client, dict)


def test_production_requires_client_credentials(production, monkeypatch):
    """In production the server refuses to start without the OAuth client secrets."""
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET")
    with pytest.raises(ConfigError, match="required in production"):
        load_settings()


@pytest.mark.parametrize("missing", ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"])
def test_production_with_half_the_client_credentials_fails(production, monkeypatch, missing):
    """Forgetting one of the two secrets also stops the server."""
    monkeypatch.delenv(missing)
    with pytest.raises(ConfigError, match="both"):
        load_settings()


def test_production_never_uses_a_credentials_file(production, monkeypatch, tmp_path):
    """Even if a credentials.json is lying around, production ignores it."""
    (tmp_path / "credentials.json").write_text("{}")
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET")
    with pytest.raises(ConfigError):
        load_settings()


def test_production_requires_encryption_key(production, monkeypatch):
    """No silent temporary key in production: that would sign everyone out on each restart."""
    monkeypatch.delenv("TOKEN_ENCRYPTION_KEY")
    with pytest.raises(ConfigError, match="TOKEN_ENCRYPTION_KEY is required"):
        load_settings()


def test_invalid_encryption_key_is_rejected(monkeypatch):
    """A malformed key stops the server instead of failing on the first login."""
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", "not-a-fernet-key")
    with pytest.raises(ConfigError, match="not a valid Fernet key"):
        load_settings()


def test_development_without_key_uses_temporary_key(caplog):
    """Locally, a missing key only warns and a random key is used."""
    with caplog.at_level(logging.WARNING):
        key = load_settings().encryption_key
    Fernet(key)
    assert "temporary key" in caplog.text


# --------------------------------------------------------------------------- #
# Secrets stay out of logs
# --------------------------------------------------------------------------- #
def test_repr_does_not_contain_secrets(production):
    """Logging the settings object can't leak the client secret or encryption key."""
    s = load_settings()
    text = repr(s) + str(s)
    assert CLIENT_SECRET not in text
    assert s.encryption_key.decode() not in text
    assert "scheduler.example.com" in text      # non-secret fields are still visible


def test_config_errors_do_not_echo_secret_values(monkeypatch):
    """Error messages name the variable, never its value."""
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    with pytest.raises(ConfigError) as err:
        load_settings()
    assert CLIENT_SECRET not in str(err.value)
