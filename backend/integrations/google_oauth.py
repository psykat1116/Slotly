"""Sign in with Google for the web app: one Google account per user.

This is the standard OAuth 2.0 *web server* flow:

1. :func:`start_sign_in` builds a Google consent URL and remembers a one-time
   ``state`` value plus a PKCE secret for it.
2. The user signs in on Google's page and approves calendar access.
3. Google redirects the browser back to the app with ``?code=...&state=...``.
4. :func:`finish_sign_in` checks the ``state``, exchanges the ``code`` for an
   access token, and returns a :class:`~backend.integrations.google_calendar.UserContext`.

Security measures:

- **state** (CSRF protection): the code is only accepted if ``state`` is one
  this server issued in the last :data:`STATE_TTL_SECONDS`, and each value
  works once. This stops an attacker from logging a victim into the
  attacker's account by sending them a crafted callback link.
- **PKCE**: the token exchange must include a secret that only this server
  knows, so an intercepted ``code`` is useless on its own.
- **Least privilege**: by default tokens are *online* only (no refresh
  token) and last about an hour. The FastAPI backend asks for *offline*
  access (``start_sign_in(..., offline=True)``) so a login can last days; it
  stores the tokens encrypted (see ``backend/db/store.py``) and revokes them on
  sign-out.

Why the pending ``state`` is kept on the server: the browser leaves the app
to visit Google and comes back in a separate request, before any session
exists. :class:`PendingSignIns` must therefore be one server-wide object
(the backend keeps it on ``app.state``).

Attributes:
    WEB_SCOPES: Calendar read/write plus ``openid`` and ``email``, so the app
        can show who is signed in.
    STATE_TTL_SECONDS: How long a sign-in link stays valid (10 minutes).
"""

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from backend.integrations.google_calendar import SCOPES, UserContext

# Google may list granted scopes in a different order or include ones
# granted earlier; without this, oauthlib raises a "Scope has changed"
# warning-as-error. We check the calendar scope ourselves in finish_sign_in.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

CALENDAR_SCOPE = SCOPES[0]
WEB_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    CALENDAR_SCOPE,
]
STATE_TTL_SECONDS = 600
_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


class SignInError(Exception):
    """A sign-in attempt failed. The message is safe to show to the user.

    Attributes:
        code: Short machine-readable reason: ``"expired"`` (unknown, used or
            stale sign-in link), ``"rejected"`` (Google refused the code) or
            ``"no_calendar"`` (calendar permission not granted). The FastAPI
            backend sends only this code to the browser, never free text.
    """

    def __init__(self, message: str, code: str = "failed"):
        super().__init__(message)
        self.code = code


@dataclass
class PendingSignIns:
    """Server-side store of sign-in attempts that haven't come back yet.

    Maps each issued ``state`` to its PKCE code verifier and creation time.
    Entries are single-use and expire after :data:`STATE_TTL_SECONDS`.
    Thread-safe, because the backend handles requests on several threads.

    Attributes:
        ttl_seconds: Lifetime of an entry.
        clock: Returns the current time in seconds. Replaceable in tests.
    """

    ttl_seconds: float = STATE_TTL_SECONDS
    clock: Callable[[], float] = time.monotonic
    _entries: dict[str, tuple[str, float]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, state: str, code_verifier: str) -> None:
        """Remember a newly issued ``state`` and its PKCE verifier."""
        with self._lock:
            self._drop_expired()
            self._entries[state] = (code_verifier, self.clock())

    def pop(self, state: str) -> str | None:
        """Take the verifier for ``state`` out of the store (single use).

        Returns:
            str | None: The code verifier, or ``None`` if ``state`` is
            unknown, already used, or expired.
        """
        with self._lock:
            self._drop_expired()
            entry = self._entries.pop(state, None)
        return entry[0] if entry else None

    def __len__(self) -> int:
        with self._lock:
            self._drop_expired()
            return len(self._entries)

    def _drop_expired(self) -> None:
        """Delete entries older than the TTL. Caller must hold the lock."""
        cutoff = self.clock() - self.ttl_seconds
        for state in [s for s, (_, created) in self._entries.items() if created < cutoff]:
            del self._entries[state]


#: The app's OAuth client: either the path to a ``credentials.json`` file
#: (local development) or the client config itself as a dict, built from
#: environment variables with :func:`client_config_from_env_values`
#: (production, where secrets come from a secrets manager, not files).
OAuthClient = str | dict

_GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
_GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"


def client_config_from_env_values(client_id: str, client_secret: str) -> dict:
    """Build a Google "Web application" client config from its two values.

    This is the same structure as a downloaded ``credentials.json``, kept in
    memory instead of on disk.

    Args:
        client_id: e.g. ``1234-abc.apps.googleusercontent.com``.
        client_secret: The client secret from Google Cloud Console.

    Returns:
        dict: ``{"web": {"client_id": ..., "client_secret": ..., ...}}``.
    """
    return {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": _GOOGLE_AUTH_URI,
            "token_uri": _GOOGLE_TOKEN_URI,
        }
    }


def _make_flow(client: OAuthClient, redirect_uri: str, code_verifier: str | None = None) -> Flow:
    """Create an OAuth flow for the app's client ID.

    Works with either a **Web application** client (needed when deployed) or
    a **Desktop app** client (fine for ``http://localhost`` during development).

    Args:
        client: Path to ``credentials.json``, or the client config dict.
        redirect_uri: Where Google sends the browser back to. It must match
            the one used to start the sign-in, and for a Web client it must
            be registered in Google Cloud Console.
        code_verifier: The PKCE secret when finishing a sign-in; ``None``
            when starting one (a new secret is generated).
    """
    options = dict(scopes = WEB_SCOPES, redirect_uri = redirect_uri, code_verifier = code_verifier)
    if isinstance(client, dict):
        return Flow.from_client_config(client, **options)
    return Flow.from_client_secrets_file(client, **options)


def start_sign_in(
    pending: PendingSignIns,
    redirect_uri: str,
    client: OAuthClient = "credentials.json",
    offline: bool = False,
) -> str:
    """Begin a sign-in and return the Google consent URL to send the user to.

    Args:
        pending: The shared server-side store of pending sign-ins.
        redirect_uri: Where Google sends the user back, e.g.
            ``http://localhost:5173/auth/callback``.
        client: The app's OAuth client: a ``credentials.json`` path or a
            config dict (see :data:`OAuthClient`).
        offline: Also request a refresh token, so the login keeps working
            after the ~1 hour access token expires. Google only sends a
            refresh token when the consent screen is shown, so this also
            adds ``prompt=consent``.

    Returns:
        str: The ``https://accounts.google.com/...`` URL. It carries the
        ``state`` and PKCE ``code_challenge``; the matching verifier stays
        in ``pending``.
    """
    flow = _make_flow(client, redirect_uri)
    auth_url, state = flow.authorization_url(
        access_type = "offline" if offline else "online",
        include_granted_scopes = "true",
        # select_account lets people pick which Google account to use.
        prompt = "consent select_account" if offline else "select_account",
    )
    pending.add(state, flow.code_verifier)
    return auth_url


def finish_sign_in(
    pending: PendingSignIns,
    code: str,
    state: str,
    redirect_uri: str,
    client: OAuthClient = "credentials.json",
) -> UserContext:
    """Complete a sign-in from Google's redirect back to the app.

    Args:
        pending: The same store passed to :func:`start_sign_in`.
        code: The ``code`` query parameter from Google's redirect.
        state: The ``state`` query parameter from Google's redirect.
        redirect_uri: Must equal the one given to :func:`start_sign_in`.
        client: Same as for :func:`start_sign_in`.

    Returns:
        UserContext: The signed-in user's credentials and email.

    Raises:
        SignInError: If the link is unknown, used or expired (``state``
            check), Google rejects the code, or the user didn't allow
            calendar access on the consent screen.
    """
    verifier = pending.pop(state)
    if verifier is None:
        raise SignInError("This sign-in link has expired or was already used. Please sign in again.", "expired")

    flow = _make_flow(client, redirect_uri, code_verifier = verifier)
    try:
        token = _exchange_code(flow, code)
    except Exception as err:  # oauthlib / network errors
        raise SignInError(f"Google didn't accept the sign-in ({err}). Please try again.", "rejected") from err

    # Google's consent screen lets people untick individual permissions.
    if CALENDAR_SCOPE not in _granted_scopes(token):
        raise SignInError(
            "Calendar access wasn't granted. Please sign in again and tick "
            "\"See, edit, share, and permanently delete all the calendars\".",
            "no_calendar",
        )

    creds = flow.credentials
    return UserContext(credentials = creds, email = _fetch_email(creds))


def _granted_scopes(token: dict) -> set[str]:
    """The scopes the user actually granted, from the token response.

    Google sends ``scope`` as one space-separated string, but oauthlib
    parses it into a **list** before we see it. Accept both, so the
    calendar check can't fail on the format.
    """
    scope = token.get("scope") or []
    if isinstance(scope, str):
        return set(scope.split())
    return {str(s) for s in scope}


def _exchange_code(flow: Flow, code: str) -> dict:
    """Swap the authorization code for tokens (one HTTPS call to Google).

    Separate from :func:`finish_sign_in` so tests can replace it.

    Returns:
        dict: The token response, including the granted ``scope`` string.
    """
    return flow.fetch_token(code = code)


def _fetch_email(creds) -> str | None:
    """Look up the signed-in account's email address, for display only.

    Returns:
        str | None: The email, or ``None`` if it couldn't be read (the
        sign-in still succeeds).
    """
    try:
        info = build("oauth2", "v2", credentials = creds).userinfo().get().execute()
        return info.get("email")
    except Exception:
        return None


def sign_out(user: UserContext) -> None:
    """Revoke the user's Google token so it stops working immediately.

    Best effort: if Google can't be reached, the token still expires on its
    own within about an hour, and the app forgets it either way.
    """
    token = getattr(user.credentials, "token", None)
    if not token:
        return
    try:
        import requests

        requests.post(
            _REVOKE_URL,
            params = {"token": token},
            headers = {"content-type": "application/x-www-form-urlencoded"},
            timeout = 5,
        )
    except Exception:
        pass
