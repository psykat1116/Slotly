"""Backend configuration, read from environment variables (and ``.env``).

In **production**, no secret lives in a file in the app's folder: every
secret is an environment variable, injected by the platform's secrets
manager (Cloud Run / Kubernetes secrets, AWS Secrets Manager, Vault, ...).
``.env`` and ``credentials.json`` are for local development only.

| Variable                | Default                              | Meaning |
|-------------------------|--------------------------------------|---------|
| ``APP_URL``             | ``http://localhost:5173``            | Where users open the app. An ``https://`` URL switches on **production mode** (see below). |
| ``GOOGLE_CLIENT_ID``    | -                                    | OAuth client ID (Web application client). **Secret store in production.** |
| ``GOOGLE_CLIENT_SECRET``| -                                    | OAuth client secret. **Secret store in production.** |
| ``GOOGLE_CLIENT_SECRETS`` | ``credentials.json``               | Local-development fallback: path to a downloaded client file, used only if the two variables above are not set. |
| ``TOKEN_ENCRYPTION_KEY``| *(random in development)*            | Fernet key that encrypts stored Google tokens. **Required in production.** Generate one with ``python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"``. |
| ``GROQ_API_KEY``        | -                                    | Read by the agent (LangChain Groq client). **Secret store in production.** |
| ``OAUTH_REDIRECT_URI``  | ``{APP_URL}/auth/callback``          | Google's redirect target. Must be registered for the OAuth client. |
| ``DATABASE_PATH``       | ``scheduler.db``                     | SQLite file for sessions and conversations. |
| ``SESSION_DAYS``        | ``7``                                | How long a login lasts. |
| ``COOKIE_SECURE``       | ``true`` if ``APP_URL`` is https     | Send the session cookie over HTTPS only. |
| ``FRONTEND_DIST``       | ``frontend/dist``                    | Built frontend to serve, if it exists. |

Production mode (``APP_URL`` starts with ``https://``) refuses to start if
``TOKEN_ENCRYPTION_KEY`` or the Google client credentials are missing,
instead of silently falling back to development defaults.
"""

import os
import logging
from dataclasses import dataclass, field

from dotenv import load_dotenv
from cryptography.fernet import Fernet
from backend.integrations.google_oauth import OAuthClient, client_config_from_env_values

log = logging.getLogger(__name__)

class ConfigError(RuntimeError):
    """The configuration is incomplete or invalid; the server must not start."""


@dataclass(frozen=True)
class Settings:
    """All backend settings. Build one with :func:`load_settings`, or directly in tests.

    Secret fields are excluded from ``repr()``, so logging a ``Settings``
    object can't leak them.

    Attributes:
        app_url: The URL users open, without a trailing slash.
        redirect_uri: OAuth redirect URI (Google sends users back here).
        oauth_client: The app's Google OAuth client: a config dict built
            from ``GOOGLE_CLIENT_ID``/``GOOGLE_CLIENT_SECRET`` (production),
            or a path to ``credentials.json`` (local development).
        database_path: SQLite file path (``":memory:"`` is not supported,
            because each thread opens its own connection).
        encryption_key: Fernet key for stored Google tokens.
        session_days: Login lifetime.
        cookie_secure: Mark the session cookie ``Secure`` (HTTPS only).
        frontend_dist: Directory of the built React app.
        max_message_chars: Longest chat message accepted.
        rate_limit_per_minute: Chat messages allowed per user per minute.
        max_turns_kept: Conversation turns kept in memory and sent to the
            LLM. Older turns are dropped so the prompt can't grow forever.
    """

    app_url: str
    redirect_uri: str
    oauth_client: OAuthClient = field(repr = False)
    database_path: str
    encryption_key: bytes = field(repr = False)
    session_days: int = 7
    cookie_secure: bool = False
    frontend_dist: str = "frontend/dist"
    max_message_chars: int = 2000
    rate_limit_per_minute: int = 20
    max_turns_kept: int = 20


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env(name: str) -> str | None:
    """An environment variable, with empty or whitespace-only treated as unset."""
    value = os.getenv(name)
    return value.strip() if value and value.strip() else None


def _load_oauth_client(production: bool) -> OAuthClient:
    """Google OAuth client from env variables, or the local file as a fallback."""
    client_id, client_secret = _env("GOOGLE_CLIENT_ID"), _env("GOOGLE_CLIENT_SECRET")
    if client_id and client_secret:
        return client_config_from_env_values(client_id, client_secret)
    if client_id or client_secret:
        raise ConfigError("Set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, not just one.")
    if production:
        raise ConfigError(
            "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are required in production "
            "(APP_URL is https). Provide them from your secrets manager."
        )
    path = os.getenv("GOOGLE_CLIENT_SECRETS", "credentials.json")
    if not os.path.isfile(path):
        log.warning("No Google OAuth client configured: set GOOGLE_CLIENT_ID/SECRET or add %s.", path)
    return path


def _load_encryption_key(production: bool) -> bytes:
    key = _env("TOKEN_ENCRYPTION_KEY")
    if key:
        try:
            Fernet(key.encode())
        except ValueError as err:
            raise ConfigError("TOKEN_ENCRYPTION_KEY is not a valid Fernet key.") from err
        return key.encode()
    if production:
        raise ConfigError(
            "TOKEN_ENCRYPTION_KEY is required in production (APP_URL is https). "
            "Without it, stored logins can't be decrypted after a restart."
        )
    log.warning(
        "TOKEN_ENCRYPTION_KEY is not set: using a temporary key. "
        "Everyone will be signed out when the server restarts."
    )
    return Fernet.generate_key()


def load_settings() -> Settings:
    """Read :class:`Settings` from the environment.

    ``.env`` is loaded first if it exists (local development). Real
    environment variables always win over ``.env``.

    Raises:
        ConfigError: Missing or invalid configuration (stricter in production).
    """
    load_dotenv(override = False)
    app_url = os.getenv("APP_URL", "http://localhost:5173").rstrip("/")
    production = app_url.startswith("https://")

    return Settings(
        app_url = app_url,
        redirect_uri = os.getenv("OAUTH_REDIRECT_URI", f"{app_url}/auth/callback"),
        oauth_client = _load_oauth_client(production),
        database_path = os.getenv("DATABASE_PATH", "scheduler.db"),
        encryption_key = _load_encryption_key(production),
        session_days = int(os.getenv("SESSION_DAYS", "7")),
        cookie_secure = _env_bool("COOKIE_SECURE", production),
        frontend_dist = os.getenv("FRONTEND_DIST", "frontend/dist"),
    )
