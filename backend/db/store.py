"""SQLite storage for login sessions and conversation history.

Sessions
    A session is created when someone signs in. The browser gets a random
    session token in an ``HttpOnly`` cookie. The database stores only the
    token's **SHA-256 hash**, so a leaked database can't be used to hijack
    sessions. The user's Google credentials are stored **encrypted** with a
    Fernet key (AES + HMAC) from the ``TOKEN_ENCRYPTION_KEY`` setting.

Conversations
    One conversation per user (keyed by email), saved after every turn as
    LangChain's JSON message format, so it survives page refreshes, new
    devices and server restarts. The system prompt is **not** stored: the
    current one is added when the history is loaded, so prompt changes apply
    to old conversations too. Only the last ``max_turns`` turns are kept.

The single connection is shared across threads and guarded by a lock.
SQLite is fine for one server; with several servers behind a load balancer
this would move to Postgres or Redis (same interface).
"""

import json
import time
import secrets
import hashlib
import sqlite3
import datetime
import threading
from typing import Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet, InvalidToken
from google.oauth2.credentials import Credentials
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    messages_from_dict,
    messages_to_dict,
)

from backend.integrations.google_calendar import UserContext

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    token_hash   TEXT PRIMARY KEY,
    email        TEXT NOT NULL,
    credentials  BLOB NOT NULL,      -- Fernet-encrypted JSON
    csrf_token   TEXT NOT NULL,
    timezone     TEXT,               -- cached calendar time zone
    created_at   REAL NOT NULL,
    expires_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_email ON sessions(email);
CREATE TABLE IF NOT EXISTS conversations (
    email        TEXT PRIMARY KEY,
    messages     TEXT NOT NULL,      -- LangChain messages_to_dict JSON
    updated_at   REAL NOT NULL
);
"""


@dataclass
class Session:
    """A valid, unexpired login session.

    Attributes:
        token_hash: SHA-256 of the cookie value (the database key).
        email: The signed-in Google account.
        user: Ready-to-use :class:`UserContext` (decrypted credentials and
            cached time zone) for ``signed_in_as``.
        csrf_token: Must be echoed in the ``X-CSRF-Token`` header on every
            state-changing request.
    """

    token_hash: str
    email: str
    user: UserContext
    csrf_token: str


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _credentials_to_json(creds: Credentials) -> str:
    """Serialise exactly what's needed to use and refresh the credentials."""
    return json.dumps({
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": list(creds.scopes or []),
        "expiry": creds.expiry.isoformat() if creds.expiry else None,
    })


def _credentials_from_json(data: str) -> Credentials:
    info = json.loads(data)
    creds = Credentials(
        token = info["token"],
        refresh_token = info.get("refresh_token"),
        token_uri = info.get("token_uri"),
        client_id = info.get("client_id"),
        client_secret = info.get("client_secret"),
        scopes = info.get("scopes") or None,
    )
    if info.get("expiry"):
        creds.expiry = datetime.datetime.fromisoformat(info["expiry"])
    return creds


class Store:
    """Sessions and conversations in one SQLite file.

    Args:
        path: SQLite file path.
        encryption_key: Fernet key for stored credentials.
        session_ttl_seconds: How long a new session stays valid.
        max_turns: Conversation turns kept per user.
        clock: Returns the current Unix time. Replaceable in tests.
    """

    def __init__(
        self,
        path: str,
        encryption_key: bytes,
        session_ttl_seconds: float,
        max_turns: int = 20,
        clock: Callable[[], float] = time.time,
    ):
        self._fernet = Fernet(encryption_key)
        self._ttl = session_ttl_seconds
        self._max_turns = max_turns
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread = False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ #
    # Sessions
    # ------------------------------------------------------------------ #
    def create_session(self, user: UserContext) -> str:
        """Store a new login and return the session token for the cookie.

        The token itself is never stored, only its hash.
        """
        token = secrets.token_urlsafe(32)
        now = self._clock()
        with self._lock:
            self._db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    _hash(token),
                    user.email or "",
                    self._fernet.encrypt(_credentials_to_json(user.credentials).encode()),
                    secrets.token_urlsafe(32),
                    user.tz.key if user.tz else None,
                    now,
                    now + self._ttl,
                ),
            )
            self._db.commit()
        return token

    def get_session(self, token: str | None) -> Session | None:
        """Look up a session by its cookie value.

        Returns ``None`` (and deletes the row where relevant) if the token is
        unknown, the session has expired, the credentials can't be decrypted
        (e.g. the encryption key changed), or the access token has expired
        with no refresh token to renew it.
        """
        if not token:
            return None
        token_hash = _hash(token)
        with self._lock:
            row = self._db.execute(
                "SELECT email, credentials, csrf_token, timezone, expires_at "
                "FROM sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
        if row is None:
            return None
        email, blob, csrf, tz_name, expires_at = row
        if expires_at <= self._clock():
            self.delete_session(token)
            return None
        try:
            creds = _credentials_from_json(self._fernet.decrypt(blob).decode())
        except (InvalidToken, ValueError, KeyError):
            self.delete_session(token)
            return None
        if creds.expired and not creds.refresh_token:
            self.delete_session(token)
            return None
        tz = None
        if tz_name:
            try:
                tz = ZoneInfo(tz_name)
            except ZoneInfoNotFoundError:
                tz = None
        user = UserContext(credentials = creds, email = email, tz = tz)
        return Session(token_hash = token_hash, email = email, user = user, csrf_token = csrf)

    def update_session_user(self, session: Session) -> None:
        """Save credentials and time zone back after a turn.

        Google's client refreshes an expired access token automatically
        during API calls; this keeps the new token so it isn't refreshed
        again on every request. The time zone read during the turn is cached
        too, saving an API call next time.
        """
        user = session.user
        with self._lock:
            self._db.execute(
                "UPDATE sessions SET credentials = ?, timezone = ? WHERE token_hash = ?",
                (
                    self._fernet.encrypt(_credentials_to_json(user.credentials).encode()),
                    user.tz.key if user.tz else None,
                    session.token_hash,
                ),
            )
            self._db.commit()

    def delete_session(self, token: str) -> None:
        """Remove a session (sign-out, expiry)."""
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
            self._db.commit()

    def delete_expired_sessions(self) -> int:
        """Remove all expired sessions. Returns how many were removed."""
        with self._lock:
            cur = self._db.execute("DELETE FROM sessions WHERE expires_at <= ?", (self._clock(),))
            self._db.commit()
            return cur.rowcount

    # ------------------------------------------------------------------ #
    # Conversations
    # ------------------------------------------------------------------ #
    def load_history(self, email: str, system_prompt: str) -> list | None:
        """Return the user's saved conversation for ``run_agent``, or ``None``.

        The current ``system_prompt`` is put first, because the stored
        history never contains one.
        """
        with self._lock:
            row = self._db.execute(
                "SELECT messages FROM conversations WHERE email = ?", (email,)
            ).fetchone()
        if row is None:
            return None
        messages = messages_from_dict(json.loads(row[0]))
        if not messages:
            return None
        return [SystemMessage(content = system_prompt), *messages]

    def save_history(self, email: str, messages: list) -> None:
        """Save the conversation after a turn (system prompt removed, trimmed)."""
        kept = _trim_turns([m for m in messages if not isinstance(m, SystemMessage)], self._max_turns)
        with self._lock:
            self._db.execute(
                "INSERT INTO conversations VALUES (?, ?, ?) "
                "ON CONFLICT(email) DO UPDATE SET messages = excluded.messages, updated_at = excluded.updated_at",
                (email, json.dumps(messages_to_dict(kept)), self._clock()),
            )
            self._db.commit()

    def clear_history(self, email: str) -> None:
        """Delete the user's conversation."""
        with self._lock:
            self._db.execute("DELETE FROM conversations WHERE email = ?", (email,))
            self._db.commit()


def _trim_turns(messages: list, max_turns: int) -> list:
    """Keep only the last ``max_turns`` turns.

    A turn starts at a ``HumanMessage``. Cutting only at turn boundaries
    keeps every assistant tool call together with its tool results; sending
    one without the other makes the LLM API reject the request.
    """
    starts = [i for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    if len(starts) <= max_turns:
        return messages
    return messages[starts[-max_turns]:]


_TIMESTAMP_PREFIX = "[Current date/time:"


def display_messages(messages: list | None) -> list[dict]:
    """Turn agent history into what the chat window shows.

    Keeps user messages (without the ``[Current date/time: ...]`` prefix the
    agent adds) and final assistant replies. Tool calls, tool results and
    the system prompt are left out.

    Returns:
        list[dict]: ``[{"role": "user"|"assistant", "content": str}, ...]``.
    """
    shown = []
    for m in messages or []:
        if isinstance(m, HumanMessage):
            text = m.content if isinstance(m.content, str) else str(m.content)
            if text.startswith(_TIMESTAMP_PREFIX) and "\n\n" in text:
                text = text.split("\n\n", 1)[1]
            shown.append({"role": "user", "content": text})
        elif isinstance(m, AIMessage) and not m.tool_calls and m.content:
            shown.append({"role": "assistant", "content": m.content})
    return shown
