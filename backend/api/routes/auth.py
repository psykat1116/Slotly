"""Sign in with Google, and sign out.

| Method & path           | Auth          | Purpose |
|-------------------------|---------------|---------|
| ``GET  /auth/login``    | -             | Redirect to Google's consent screen. |
| ``GET  /auth/callback`` | -             | Google redirects here; creates the session cookie. |
| ``POST /auth/logout``   | cookie + CSRF | Revoke the Google token and end the session. |
"""

import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse

from backend.api.deps import SESSION_COOKIE, csrf_session, get_settings, get_store
from backend.api.schemas import OkResponse
from backend.db.store import Session
from backend.integrations.google_oauth import SignInError, finish_sign_in, sign_out, start_sign_in

log = logging.getLogger(__name__)

router = APIRouter(prefix = "/auth", tags = ["auth"])


def _back_to_app(request: Request, **params) -> RedirectResponse:
    query = f"?{urlencode(params)}" if params else ""
    return RedirectResponse(f"{get_settings(request).app_url}/{query}", status_code = 302)


@router.get("/login", include_in_schema = False)
def login(request: Request):
    """Send the browser to Google's sign-in and consent page."""
    settings = get_settings(request)
    url = start_sign_in(request.app.state.pending, settings.redirect_uri, settings.oauth_client, offline = True)
    return RedirectResponse(url, status_code = 302)


@router.get("/callback", include_in_schema = False)
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    """Finish sign-in, set the session cookie, and return to the app.

    Failures redirect to ``/?auth_error=<code>``. Only a fixed code is sent,
    never free text, so the URL can't be used to show arbitrary messages in
    the app. The reason is written to the server log.
    """
    settings = get_settings(request)
    if error or not code or not state:
        log.info("Sign-in cancelled or incomplete (error=%s).", error)
        return _back_to_app(request, auth_error = "cancelled")
    try:
        user = finish_sign_in(request.app.state.pending, code, state, settings.redirect_uri, settings.oauth_client)
    except SignInError as err:
        log.warning("Sign-in failed (%s): %s", err.code, err)
        return _back_to_app(request, auth_error = err.code)
    if not user.email:
        log.warning("Sign-in failed (failed): couldn't read the account's email address.")
        return _back_to_app(request, auth_error = "failed")

    token = get_store(request).create_session(user)
    response = _back_to_app(request)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age = settings.session_days * 86400,
        httponly = True,            # JavaScript can't read it (XSS can't steal it)
        secure = settings.cookie_secure,
        samesite = "lax",           # not sent on cross-site POSTs
        path = "/",
    )
    return response


@router.post("/logout", response_model = OkResponse)
def logout(request: Request, response: Response, session: Session = Depends(csrf_session)):
    """Revoke the Google token, delete the session and the cookie.

    The saved conversation is kept, so it's still there next time.
    """
    sign_out(session.user)
    get_store(request).delete_session(request.cookies[SESSION_COOKIE])
    response.delete_cookie(SESSION_COOKIE, path = "/")
    return OkResponse()
