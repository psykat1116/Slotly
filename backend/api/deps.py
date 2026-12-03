"""Shared request dependencies: who is calling, and is the request genuine.

Attributes:
    SESSION_COOKIE: Name of the ``HttpOnly`` cookie holding the session token.
    CSRF_HEADER: Header that state-changing requests must carry, echoing the
        CSRF token returned by ``GET /api/me``.
"""

import hmac

from fastapi import Depends, HTTPException, Request

from backend.core.config import Settings
from backend.db.store import Session, Store

SESSION_COOKIE = "session"
CSRF_HEADER = "X-CSRF-Token"


def get_settings(request: Request) -> Settings:
    """The app's :class:`Settings` (set by :func:`backend.main.create_app`)."""
    return request.app.state.settings


def get_store(request: Request) -> Store:
    """The app's session/conversation :class:`Store`."""
    return request.app.state.store


def current_session(request: Request) -> Session:
    """The caller's session from the cookie.

    Raises:
        HTTPException: 401 if there is no valid session.
    """
    session = get_store(request).get_session(request.cookies.get(SESSION_COOKIE))
    if session is None:
        raise HTTPException(status_code = 401, detail = "Not signed in.")
    return session


def csrf_session(request: Request, session: Session = Depends(current_session)) -> Session:
    """Like :func:`current_session`, and also checks the CSRF header.

    Raises:
        HTTPException: 403 if the header is missing or wrong.
    """
    sent = request.headers.get(CSRF_HEADER, "")
    if not hmac.compare_digest(sent, session.csrf_token):
        raise HTTPException(status_code = 403, detail = "Missing or invalid CSRF token.")
    return session
