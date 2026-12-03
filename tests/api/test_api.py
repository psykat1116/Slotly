"""Tests for the FastAPI backend (backend/main.py, backend/api/, backend/services/, backend/db/store.py).

Google sign-in and the LLM agent are replaced with fakes; the real SQLite
store runs in a temporary directory.
"""

import datetime
import json
import sqlite3
import threading

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from google.oauth2.credentials import Credentials
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

import backend.api.routes.auth as auth_routes
from backend.api.deps import CSRF_HEADER, SESSION_COOKIE
from backend.api.rate_limit import RateLimiter
from backend.main import create_app
from backend.core.config import Settings
from backend.db.store import Store, _trim_turns, display_messages
from backend.agent import SYSTEM_PROMPT
from backend.integrations.google_calendar import UserContext, current_user
from backend.integrations.google_oauth import SignInError
from tests.support.clock import IST


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
class FakeAgent:
    """Stand-in for run_agent. Records each call and echoes the message.

    Each turn reports one tool call through on_event and appends a realistic
    set of messages (user, tool call, tool result, reply) to the history.
    Set ``behavior`` to replace the whole turn.
    """

    def __init__(self):
        self.calls = []
        self.behavior = None

    def __call__(self, text, history, on_event=None):
        user = current_user()
        self.calls.append({"text": text, "history": history, "email": user.email if user else None})
        if self.behavior:
            return self.behavior(text, history, on_event)
        on_event("tool_start", {"name": "find_free_slots"})
        on_event("tool_end", {"name": "find_free_slots", "ok": True})
        messages = list(history) if history else [SystemMessage(content=SYSTEM_PROMPT)]
        messages += [
            HumanMessage(content=f"[Current date/time: 2030-01-15 11:00 IST (Tuesday)]\n\n{text}"),
            AIMessage(content="", tool_calls=[{"name": "find_free_slots", "args": {}, "id": f"c{len(self.calls)}"}]),
            ToolMessage(content="09:00 – 10:00", tool_call_id=f"c{len(self.calls)}"),
            AIMessage(content=f"echo: {text}"),
        ]
        return f"echo: {text}", messages


def make_settings(tmp_path, **overrides) -> Settings:
    values = dict(
        app_url="http://testserver",
        redirect_uri="http://testserver/auth/callback",
        oauth_client="unused.json",
        database_path=str(tmp_path / "test.db"),
        encryption_key=Fernet.generate_key(),
        cookie_secure=False,
        frontend_dist=str(tmp_path / "no-dist"),
        rate_limit_per_minute=100,
        max_turns_kept=20,
    )
    values.update(overrides)
    return Settings(**values)


def make_credentials(token="tok", refresh="refresh-tok", expires_in=3600) -> Credentials:
    creds = Credentials(
        token=token,
        refresh_token=refresh,
        token_uri="https://oauth2.googleapis.com/token",
        client_id="cid",
        client_secret="csecret",
        scopes=["https://www.googleapis.com/auth/calendar"],
    )
    # google-auth compares expiry against naive UTC.
    creds.expiry = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(seconds=expires_in)
    return creds


@pytest.fixture
def google(monkeypatch):
    """Fake Google sign-in: start_sign_in returns a fixed URL, finish_sign_in
    returns the user configured in ``box["next_user"]``."""
    box = {"next_user": None, "start_calls": [], "revoked": []}

    def fake_start(pending, redirect_uri, client, offline=False):
        box["start_calls"].append({"redirect_uri": redirect_uri, "offline": offline})
        return "https://accounts.google.com/o/oauth2/auth?fake=1"

    def fake_finish(pending, code, state, redirect_uri, client):
        if box.get("error"):
            raise box["error"]
        return box["next_user"]

    monkeypatch.setattr(auth_routes, "start_sign_in", fake_start)
    monkeypatch.setattr(auth_routes, "finish_sign_in", fake_finish)
    monkeypatch.setattr(auth_routes, "sign_out", lambda user: box["revoked"].append(user.credentials.token))
    return box


@pytest.fixture
def agent():
    return FakeAgent()


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def app(settings, agent, monkeypatch):
    return create_app(settings, agent_factory=lambda: agent)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def sign_in(client, google, email="alice@gmail.com", token=None, **cred_kwargs) -> str:
    """Complete a (fake) Google sign-in; return the CSRF token."""
    google["next_user"] = UserContext(credentials=make_credentials(token or f"tok-{email}", **cred_kwargs), email=email)
    r = client.get("/auth/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert r.status_code == 302, r.text
    return client.get("/api/me").json()["csrf_token"]


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def chat(client, csrf, message="hello"):
    return client.post("/api/chat", json={"message": message}, headers={CSRF_HEADER: csrf})


# --------------------------------------------------------------------------- #
# Sign-in
# --------------------------------------------------------------------------- #
def test_me_requires_sign_in(client):
    """Without a session cookie, the API says 401."""
    assert client.get("/api/me").status_code == 401


def test_login_redirects_to_google_with_offline_access(client, google, settings):
    """/auth/login sends the browser to Google, asking for a refresh token."""
    r = client.get("/auth/login", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith("https://accounts.google.com/")
    assert google["start_calls"] == [{"redirect_uri": settings.redirect_uri, "offline": True}]


def test_callback_sets_secure_session_cookie(client, google):
    """A successful sign-in sets an HttpOnly, SameSite=Lax cookie and returns to the app."""
    google["next_user"] = UserContext(credentials=make_credentials(), email="alice@gmail.com")
    r = client.get("/auth/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "http://testserver/"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie
    me = client.get("/api/me").json()
    assert me["email"] == "alice@gmail.com" and len(me["csrf_token"]) > 20


def test_secure_flag_when_configured(tmp_path, google, agent, monkeypatch):
    """With cookie_secure, the cookie is HTTPS-only."""
    app = create_app(make_settings(tmp_path, cookie_secure=True), agent_factory=lambda: agent)
    with TestClient(app) as c:
        google["next_user"] = UserContext(credentials=make_credentials(), email="a@x.com")
        r = c.get("/auth/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
        assert "Secure" in r.headers["set-cookie"]


@pytest.mark.parametrize("params", [{"error": "access_denied"}, {"code": "c"}, {}])
def test_callback_cancelled_or_incomplete(client, params):
    """Cancelling on Google's page (or a broken link) returns with auth_error=cancelled."""
    r = client.get("/auth/callback", params=params, follow_redirects=False)
    assert r.headers["location"] == "http://testserver/?auth_error=cancelled"
    assert "set-cookie" not in r.headers


@pytest.mark.parametrize("code", ["expired", "rejected", "no_calendar"])
def test_callback_failure_sends_only_an_error_code(client, google, code):
    """Sign-in errors reach the browser as a fixed code, never as free text."""
    google["error"] = SignInError("Some long message with <html>", code)
    r = client.get("/auth/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert r.headers["location"] == f"http://testserver/?auth_error={code}"
    assert "set-cookie" not in r.headers


def test_session_token_and_google_tokens_are_not_stored_in_plain_text(client, google, settings):
    """The DB holds only a hash of the cookie and encrypted Google credentials."""
    sign_in(client, google, token="SECRET-ACCESS-TOKEN", refresh="SECRET-REFRESH-TOKEN")
    cookie_value = client.cookies[SESSION_COOKIE]
    raw = b"".join(
        repr(row).encode() for row in sqlite3.connect(settings.database_path).execute("SELECT * FROM sessions")
    )
    assert cookie_value.encode() not in raw
    assert b"SECRET-ACCESS-TOKEN" not in raw and b"SECRET-REFRESH-TOKEN" not in raw


# --------------------------------------------------------------------------- #
# CSRF
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("headers", [{}, {CSRF_HEADER: "wrong"}])
def test_state_changing_requests_need_csrf_token(client, google, headers):
    """POST/DELETE without the right X-CSRF-Token header are refused."""
    sign_in(client, google)
    assert client.post("/api/chat", json={"message": "hi"}, headers=headers).status_code == 403
    assert client.delete("/api/conversation", headers=headers).status_code == 403
    assert client.post("/auth/logout", headers=headers).status_code == 403


def test_csrf_token_of_another_user_is_rejected(app, google):
    """Each session has its own CSRF token."""
    with TestClient(app) as alice, TestClient(app) as bob:
        sign_in(alice, google, "alice@x.com")
        bob_csrf = sign_in(bob, google, "bob@x.com")
        assert chat(alice, bob_csrf).status_code == 403


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #
def test_chat_streams_progress_then_reply(client, google, agent):
    """The response is an SSE stream: tool progress, then the reply."""
    csrf = sign_in(client, google)
    r = chat(client, csrf, "find me a slot")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert parse_sse(r.text) == [
        ("tool_start", {"name": "find_free_slots"}),
        ("tool_end", {"name": "find_free_slots", "ok": True}),
        ("reply", {"text": "echo: find me a slot"}),
    ]


def test_chat_runs_as_the_signed_in_user(app, google, agent):
    """Each turn runs inside signed_in_as(<that user>)."""
    with TestClient(app) as alice, TestClient(app) as bob:
        a, b = sign_in(alice, google, "alice@x.com"), sign_in(bob, google, "bob@x.com")
        chat(alice, a, "one")
        chat(bob, b, "two")
    assert [(c["text"], c["email"]) for c in agent.calls] == [("one", "alice@x.com"), ("two", "bob@x.com")]


def test_conversation_is_saved_and_shown_without_internals(client, google):
    """History is saved; the window shows only user text and final replies."""
    csrf = sign_in(client, google)
    chat(client, csrf, "hello")
    chat(client, csrf, "move it to 5pm")
    assert client.get("/api/conversation").json()["messages"] == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "echo: hello"},
        {"role": "user", "content": "move it to 5pm"},
        {"role": "assistant", "content": "echo: move it to 5pm"},
    ]


def test_second_turn_receives_history_with_current_system_prompt(client, google, agent):
    """The agent gets the saved history back, starting with the *current* system prompt."""
    csrf = sign_in(client, google)
    chat(client, csrf, "hello")
    chat(client, csrf, "again")
    first, second = agent.calls
    assert first["history"] is None
    history = second["history"]
    assert isinstance(history[0], SystemMessage) and history[0].content == SYSTEM_PROMPT
    assert sum(isinstance(m, SystemMessage) for m in history) == 1
    assert history[1].content.endswith("hello")


def test_system_prompt_is_not_stored(client, google, settings):
    """Only conversation messages are stored, so prompt updates apply to old chats."""
    csrf = sign_in(client, google)
    chat(client, csrf)
    stored = sqlite3.connect(settings.database_path).execute("SELECT messages FROM conversations").fetchone()[0]
    assert '"type": "system"' not in stored


def test_conversation_survives_server_restart_and_new_login(tmp_path, google, monkeypatch):
    """Persistent memory: a new server process, a new login, same conversation."""
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, agent_factory=FakeAgent)) as c:
        chat(c, sign_in(c, google), "remember me")

    agent2 = FakeAgent()
    with TestClient(create_app(settings, agent_factory=lambda: agent2)) as c:
        csrf = sign_in(c, google)          # e.g. another device
        assert [m["content"] for m in c.get("/api/conversation").json()["messages"]] == ["remember me", "echo: remember me"]
        chat(c, csrf, "do you?")
        assert agent2.calls[0]["history"][1].content.endswith("remember me")


def test_session_survives_restart_with_same_key(tmp_path, google, monkeypatch):
    """With TOKEN_ENCRYPTION_KEY set, users stay signed in across restarts."""
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, agent_factory=FakeAgent)) as c:
        sign_in(c, google)
        cookie = c.cookies[SESSION_COOKIE]
    with TestClient(create_app(settings, agent_factory=FakeAgent)) as c:
        c.cookies.set(SESSION_COOKIE, cookie)
        assert c.get("/api/me").json()["email"] == "alice@gmail.com"


def test_changed_encryption_key_signs_users_out_cleanly(tmp_path, google, monkeypatch):
    """If the key changes, old sessions become 401 instead of crashing."""
    with TestClient(create_app(make_settings(tmp_path), agent_factory=FakeAgent)) as c:
        sign_in(c, google)
        cookie = c.cookies[SESSION_COOKIE]
    with TestClient(create_app(make_settings(tmp_path), agent_factory=FakeAgent)) as c:   # new random key
        c.cookies.set(SESSION_COOKIE, cookie)
        assert c.get("/api/me").status_code == 401


def test_users_have_separate_conversations(app, google):
    """Alice never sees Bob's messages."""
    with TestClient(app) as alice, TestClient(app) as bob:
        a, b = sign_in(alice, google, "alice@x.com"), sign_in(bob, google, "bob@x.com")
        chat(alice, a, "alice secret")
        chat(bob, b, "bob secret")
        alice_text = json.dumps(alice.get("/api/conversation").json())
        assert "alice secret" in alice_text and "bob secret" not in alice_text


def test_clear_conversation(client, google, agent):
    """DELETE /api/conversation starts fresh."""
    csrf = sign_in(client, google)
    chat(client, csrf)
    assert client.delete("/api/conversation", headers={CSRF_HEADER: csrf}).status_code == 200
    assert client.get("/api/conversation").json()["messages"] == []
    chat(client, csrf, "new")
    assert agent.calls[-1]["history"] is None


def test_refreshed_token_and_time_zone_are_saved_after_a_turn(client, google, agent, app):
    """If Google refreshed the access token during a turn, the new one is kept."""
    csrf = sign_in(client, google, token="old-token")

    def turn(text, history, on_event):
        user = current_user()
        user.credentials.token = "new-token"     # what google-auth does on refresh
        user.tz = IST                            # what load_user_timezone does
        return "ok", [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=text), AIMessage(content="ok")]

    agent.behavior = turn
    chat(client, csrf)
    session = app.state.store.get_session(client.cookies[SESSION_COOKIE])
    assert session.user.credentials.token == "new-token"
    assert session.user.tz == IST


def test_agent_error_returns_safe_message_and_unlocks(client, google, agent):
    """A crash becomes a generic error event, and the user can send again."""
    csrf = sign_in(client, google)

    def boom(text, history, on_event):
        raise RuntimeError("internal details must not leak")

    agent.behavior = boom
    events = parse_sse(chat(client, csrf).text)
    assert events == [("error", {"message": "Something went wrong while handling your message. Please try again."})]
    agent.behavior = None
    assert parse_sse(chat(client, csrf).text)[-1][0] == "reply"


def test_message_validation(client, google):
    """Empty or over-long messages are rejected before the agent runs."""
    csrf = sign_in(client, google)
    assert chat(client, csrf, "").status_code == 422
    assert chat(client, csrf, "x" * 2001).status_code == 422


def test_rate_limit(tmp_path, google, monkeypatch):
    """More than rate_limit_per_minute messages get 429."""
    app = create_app(make_settings(tmp_path, rate_limit_per_minute=2), agent_factory=FakeAgent)
    with TestClient(app) as c:
        csrf = sign_in(c, google)
        assert [chat(c, csrf).status_code for _ in range(3)] == [200, 200, 429]


def test_rate_limiter_window_slides():
    """Old events fall out of the one-minute window."""
    now = [0.0]
    limiter = RateLimiter(per_minute=1, clock=lambda: now[0])
    assert limiter.allow("a") and not limiter.allow("a")
    assert limiter.allow("b")             # per user
    now[0] = 61
    assert limiter.allow("a")


def test_second_message_while_first_runs_gets_409(app, google, agent):
    """One turn at a time per user, so two tabs can't corrupt the history."""
    started, release = threading.Event(), threading.Event()

    def slow(text, history, on_event):
        started.set()
        release.wait(5)
        return "done", [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=text), AIMessage(content="done")]

    agent.behavior = slow
    with TestClient(app) as tab1, TestClient(app) as tab2:
        csrf = sign_in(tab1, google)
        tab2.cookies.set(SESSION_COOKIE, tab1.cookies[SESSION_COOKIE])
        result = {}
        t = threading.Thread(target=lambda: result.setdefault("r", chat(tab1, csrf, "first")))
        t.start()
        assert started.wait(5)
        assert chat(tab2, csrf, "second").status_code == 409
        release.set()
        t.join(5)
        assert parse_sse(result["r"].text)[-1] == ("reply", {"text": "done"})
        agent.behavior = None
        assert chat(tab2, csrf, "third").status_code == 200


# --------------------------------------------------------------------------- #
# Sessions: expiry and sign-out
# --------------------------------------------------------------------------- #
def test_logout_revokes_and_ends_session_but_keeps_conversation(client, google):
    """Sign-out revokes the Google token and the cookie stops working."""
    csrf = sign_in(client, google, token="tok-to-revoke")
    chat(client, csrf, "keep me")
    cookie = client.cookies[SESSION_COOKIE]
    r = client.post("/auth/logout", headers={CSRF_HEADER: csrf})
    assert r.status_code == 200 and google["revoked"] == ["tok-to-revoke"]
    assert f'{SESSION_COOKIE}=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]
    client.cookies.set(SESSION_COOKIE, cookie)        # even if the browser kept it
    assert client.get("/api/me").status_code == 401
    sign_in(client, google)
    assert len(client.get("/api/conversation").json()["messages"]) == 2


def test_session_expires(tmp_path, google, monkeypatch, settings):
    """After session_days, the cookie no longer works."""
    now = [1_000_000.0]
    store = Store(settings.database_path, settings.encryption_key, session_ttl_seconds=3600, clock=lambda: now[0])
    with TestClient(create_app(settings, agent_factory=FakeAgent, store=store)) as c:
        sign_in(c, google)
        now[0] += 3599
        assert c.get("/api/me").status_code == 200
        now[0] += 2
        assert c.get("/api/me").status_code == 401
        assert store.delete_expired_sessions() == 0     # already removed on access


def test_expired_google_token_without_refresh_token_ends_session(client, google):
    """If the access token is dead and can't be renewed, the user must sign in again."""
    google["next_user"] = UserContext(credentials=make_credentials(refresh=None, expires_in=-10), email="a@x.com")
    client.get("/auth/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert SESSION_COOKIE in client.cookies
    assert client.get("/api/me").status_code == 401


def test_expired_google_token_with_refresh_token_keeps_session(client, google):
    """An expired access token is fine if it can be refreshed."""
    sign_in(client, google, expires_in=-10)
    assert client.get("/api/me").status_code == 200


# --------------------------------------------------------------------------- #
# Store helpers
# --------------------------------------------------------------------------- #
def turn(i):
    return [
        HumanMessage(content=f"q{i}"),
        AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": f"id{i}"}]),
        ToolMessage(content="r", tool_call_id=f"id{i}"),
        AIMessage(content=f"a{i}"),
    ]


def test_trim_keeps_whole_turns():
    """Trimming cuts only at turn starts, so tool calls stay with their results."""
    messages = [m for i in range(5) for m in turn(i)]
    kept = _trim_turns(messages, 2)
    assert kept == turn(3) + turn(4)
    assert _trim_turns(messages, 10) == messages


def test_history_is_trimmed_when_saved(tmp_path):
    """Only the last max_turns turns are kept in storage."""
    store = Store(str(tmp_path / "t.db"), Fernet.generate_key(), 3600, max_turns=3)
    store.save_history("a@x.com", [SystemMessage(content="old prompt")] + [m for i in range(10) for m in turn(i)])
    loaded = store.load_history("a@x.com", "new prompt")
    assert loaded[0].content == "new prompt"
    assert [m.content for m in loaded if isinstance(m, HumanMessage)] == ["q7", "q8", "q9"]


def test_display_messages_strips_internals():
    """The window shows user text (no timestamp) and final replies only."""
    messages = [
        SystemMessage(content="prompt"),
        HumanMessage(content="[Current date/time: 2030-01-15 11:00 IST (Tuesday)]\n\nBook it"),
        AIMessage(content="thinking aloud", tool_calls=[{"name": "t", "args": {}, "id": "1"}]),
        ToolMessage(content="secret tool output", tool_call_id="1"),
        AIMessage(content="Booked!"),
    ]
    assert display_messages(messages) == [
        {"role": "user", "content": "Book it"},
        {"role": "assistant", "content": "Booked!"},
    ]


# --------------------------------------------------------------------------- #
# Serving the built frontend
# --------------------------------------------------------------------------- #
@pytest.fixture
def dist(tmp_path):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<html>APP</html>")
    (d / "assets" / "app.js").write_text("console.log(1)")
    (d / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    return d


def test_built_frontend_is_served_with_spa_fallback(tmp_path, dist, monkeypatch):
    """index.html for client routes, real files for assets, API 404s stay JSON."""
    app = create_app(make_settings(tmp_path, frontend_dist=str(dist)), agent_factory=FakeAgent)
    with TestClient(app) as c:
        assert c.get("/").text == "<html>APP</html>"
        assert c.get("/some/client/route").text == "<html>APP</html>"
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert c.get("/favicon.svg").text == "<svg/>"
        assert c.get("/api/nope").status_code == 404
        assert c.get("/api/nope").json() == {"detail": "Not found."}


def test_spa_route_blocks_path_traversal(tmp_path, dist, monkeypatch):
    """../ can't escape the dist folder."""
    app = create_app(make_settings(tmp_path, frontend_dist=str(dist)), agent_factory=FakeAgent)
    with TestClient(app) as c:
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
            assert "TOP SECRET" not in c.get(path).text


def test_health(client):
    assert client.get("/api/health").json() == {"ok": True}


def test_failed_sign_in_reason_is_logged(client, google, caplog):
    """The browser gets only a code, but the server log says why sign-in failed."""
    google["error"] = SignInError("Calendar access wasn't granted.", "no_calendar")
    with caplog.at_level("WARNING", logger="backend.api.routes.auth"):
        client.get("/auth/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert "Sign-in failed (no_calendar): Calendar access wasn't granted." in caplog.text
