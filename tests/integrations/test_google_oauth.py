"""Tests for per-user sign-in: backend/integrations/google_oauth.py and the per-user context
in backend/integrations/google_calendar.py.

No test talks to Google. The token exchange, the email lookup and the
Calendar client are all replaced with fakes.
"""

import base64
import hashlib
import json
import threading
import time
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest
from google.oauth2.credentials import Credentials

import backend.integrations.google_calendar as cc
import backend.integrations.google_oauth as wa
from backend.integrations.google_calendar import (
    DEFAULT_TZ,
    NotSignedInError,
    UserContext,
    current_user,
    load_user_timezone,
    signed_in_as,
    user_tz,
)
from backend.tools.event_tools import create_event
from backend.integrations.google_oauth import CALENDAR_SCOPE, PendingSignIns, SignInError, finish_sign_in, start_sign_in
from tests.support.clock import FUTURE, IST
from tests.support.fake_calendar import FakeCalendar

LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")
REDIRECT = "http://localhost:5173/auth/callback"


def make_user(email="a@x.com", token="tok-a", tz=None) -> UserContext:
    """A signed-in user with dummy credentials."""
    return UserContext(credentials=Credentials(token=token), email=email, tz=tz)


# --------------------------------------------------------------------------- #
# signed_in_as / current_user
# --------------------------------------------------------------------------- #
def test_no_user_by_default():
    """Outside signed_in_as, there is no current user."""
    assert current_user() is None


def test_signed_in_as_sets_and_restores_user():
    """The user is visible inside the block and gone afterwards."""
    user = make_user()
    with signed_in_as(user) as u:
        assert u is user and current_user() is user
    assert current_user() is None


def test_signed_in_as_restores_user_after_error():
    """An exception inside the block still clears the user."""
    with pytest.raises(ZeroDivisionError):
        with signed_in_as(make_user()):
            1 / 0
    assert current_user() is None


def test_nested_signed_in_as_restores_outer_user():
    """A nested block restores the outer user when it ends."""
    a, b = make_user("a@x.com"), make_user("b@x.com")
    with signed_in_as(a):
        with signed_in_as(b):
            assert current_user() is b
        assert current_user() is a


def test_users_in_different_threads_are_isolated():
    """The backend serves requests on several threads; each must see only its own user."""
    barrier = threading.Barrier(2)
    seen = {}

    def run(name):
        user = make_user(f"{name}@x.com")
        with signed_in_as(user):
            barrier.wait()            # both threads are signed in at the same moment
            time.sleep(0.01)
            seen[name] = current_user().email

    threads = [threading.Thread(target=run, args=(n,)) for n in ("alice", "bob")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert seen == {"alice": "alice@x.com", "bob": "bob@x.com"}


# --------------------------------------------------------------------------- #
# get_calendar_service
# --------------------------------------------------------------------------- #
@pytest.fixture
def built(monkeypatch):
    """Replace googleapiclient's build() and record the credentials it gets."""
    calls = []

    def fake_build(api, version, credentials):
        calls.append(credentials)
        return f"service-for-{getattr(credentials, 'token', credentials)}"

    monkeypatch.setattr(cc, "build", fake_build)
    return calls


def test_service_uses_signed_in_users_credentials(built, monkeypatch):
    """Inside signed_in_as, the Calendar client is built from that user's credentials."""
    user = make_user(token="tok-alice")
    with signed_in_as(user):
        assert cc.get_calendar_service() == "service-for-tok-alice"
    assert built == [user.credentials]


def test_no_signed_in_user_means_no_calendar_access(built):
    """Without a signed-in user there is no fallback login: access is refused."""
    with pytest.raises(NotSignedInError):
        cc.get_calendar_service()
    assert built == []


def test_calendar_access_stops_when_the_block_ends(built):
    """After signed_in_as ends, the same code can no longer reach the calendar."""
    with signed_in_as(make_user(token="tok-b")):
        assert cc.get_calendar_service() == "service-for-tok-b"
    with pytest.raises(NotSignedInError):
        cc.get_calendar_service()


# --------------------------------------------------------------------------- #
# Per-user time zone
# --------------------------------------------------------------------------- #
def test_time_zone_is_cached_on_the_user_not_globally():
    """Loading a user's zone stores it on that user, not in the module-wide fallback."""
    fake = FakeCalendar()
    fake.timezone = "Europe/London"
    user = make_user()
    with signed_in_as(user):
        assert load_user_timezone(fake) == LONDON
        assert user_tz() == LONDON
    assert user.tz == LONDON
    assert cc._user_tz == IST          # the module-wide fallback is untouched
    assert user_tz() == IST            # outside the block: fallback zone again


def test_time_zone_is_read_once_per_user():
    """Each user's zone is fetched from Google once, then served from their cache."""
    fake = FakeCalendar()
    fake.timezone = "Europe/London"
    user = make_user()
    with signed_in_as(user):
        load_user_timezone(fake)
        load_user_timezone(fake)
    assert fake.settings_calls == 1


def test_two_users_keep_their_own_time_zones():
    """User A in London and user B in New York never see each other's zone."""
    a, b = make_user("a@x.com"), make_user("b@x.com")
    london_cal, ny_cal = FakeCalendar(), FakeCalendar()
    london_cal.timezone, ny_cal.timezone = "Europe/London", "America/New_York"
    with signed_in_as(a):
        load_user_timezone(london_cal)
    with signed_in_as(b):
        load_user_timezone(ny_cal)
        assert user_tz() == NEW_YORK
    with signed_in_as(a):
        assert user_tz() == LONDON


def test_new_user_does_not_inherit_the_fallback_time_zone():
    """Before a user's zone is loaded, the safe default is used, not the module-wide fallback."""
    with signed_in_as(make_user()):
        assert user_tz() == DEFAULT_TZ


# --------------------------------------------------------------------------- #
# End to end: tools act on the signed-in user's own calendar
# --------------------------------------------------------------------------- #
def test_each_user_books_into_their_own_calendar(monkeypatch):
    """Two users create events; each event lands only in its owner's calendar."""
    calendars = {"tok-alice": FakeCalendar(), "tok-bob": FakeCalendar()}
    monkeypatch.setattr(cc, "build", lambda api, version, credentials: calendars[credentials.token])
    # Undo the test-wide block so tools use the real (per-user) get_calendar_service.
    monkeypatch.setattr("backend.tools.event_tools.get_calendar_service", cc.get_calendar_service)

    alice, bob = make_user("alice@x.com", "tok-alice"), make_user("bob@x.com", "tok-bob")
    args = {"date": FUTURE, "start_time": "15:00", "duration_minutes": 30}
    with signed_in_as(alice):
        assert "created" in create_event.invoke({"title": "Alice sync", **args})
    with signed_in_as(bob):
        assert "created" in create_event.invoke({"title": "Bob sync", **args})

    assert [e["summary"] for e in calendars["tok-alice"].inserted] == ["Alice sync"]
    assert [e["summary"] for e in calendars["tok-bob"].inserted] == ["Bob sync"]


# --------------------------------------------------------------------------- #
# PendingSignIns
# --------------------------------------------------------------------------- #
class FakeClock:
    """Manually advanced clock for expiry tests."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_pending_sign_in_is_single_use():
    """A state can be redeemed once; a replay gets nothing."""
    pending = PendingSignIns()
    pending.add("s1", "verifier-1")
    assert pending.pop("s1") == "verifier-1"
    assert pending.pop("s1") is None


def test_unknown_state_is_rejected():
    """A state this server never issued (e.g. a forged link) gets nothing."""
    assert PendingSignIns().pop("forged") is None


def test_pending_sign_in_expires():
    """Links older than the TTL can't be used and are cleaned up."""
    clock = FakeClock()
    pending = PendingSignIns(ttl_seconds=600, clock=clock)
    pending.add("old", "v-old")
    clock.now += 599
    pending.add("new", "v-new")
    clock.now += 2                     # "old" is now 601 s old
    assert len(pending) == 1
    assert pending.pop("old") is None
    assert pending.pop("new") == "v-new"


# --------------------------------------------------------------------------- #
# start_sign_in / finish_sign_in
# --------------------------------------------------------------------------- #
@pytest.fixture
def client_file(tmp_path):
    """A fake 'Web application' OAuth client file."""
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"web": {
        "client_id": "test-client.apps.googleusercontent.com",
        "client_secret": "test-secret",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [REDIRECT],
    }}))
    return str(path)


def start(client_file, pending=None):
    """Start a sign-in; return (pending store, parsed query params of the URL)."""
    if pending is None:     # not `pending or ...`: an empty store has len 0, so it's falsy
        pending = PendingSignIns()
    url = start_sign_in(pending, REDIRECT, client_file)
    parsed = urlparse(url)
    assert parsed.scheme == "https" and parsed.netloc == "accounts.google.com"
    return pending, {k: v[0] for k, v in parse_qs(parsed.query).items()}


def test_start_sign_in_builds_google_consent_url(client_file):
    """The URL asks for the right client, redirect, scopes and options."""
    _, q = start(client_file)
    assert q["client_id"] == "test-client.apps.googleusercontent.com"
    assert q["redirect_uri"] == REDIRECT
    assert q["response_type"] == "code"
    assert set(q["scope"].split()) == {
        "openid", "https://www.googleapis.com/auth/userinfo.email", CALENDAR_SCOPE,
    }
    assert q["access_type"] == "online"        # no refresh token requested
    assert q["prompt"] == "select_account"


def test_start_sign_in_uses_pkce_and_remembers_the_verifier(client_file):
    """The URL carries an S256 code challenge whose verifier is stored under the state."""
    pending, q = start(client_file)
    assert q["code_challenge_method"] == "S256"
    verifier = pending.pop(q["state"])
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert q["code_challenge"] == expected


def test_each_sign_in_gets_a_fresh_state(client_file):
    """Two sign-ins never share a state."""
    pending = PendingSignIns()
    _, q1 = start(client_file, pending)
    _, q2 = start(client_file, pending)
    assert q1["state"] != q2["state"] and len(pending) == 2


@pytest.fixture
def google(monkeypatch):
    """Fake Google's token endpoint and userinfo lookup.

    Returns a dict to configure the response (``scope``) and inspect what was
    sent (``code``, ``code_verifier``).
    """
    box = {"scope": f"openid https://www.googleapis.com/auth/userinfo.email {CALENDAR_SCOPE}", "calls": 0}

    def fake_exchange(flow, code):
        box["calls"] += 1
        box["code"], box["code_verifier"] = code, flow.code_verifier
        if box.get("fail"):
            raise ValueError("invalid_grant")
        token = {"access_token": "tok-new", "expires_at": time.time() + 3600, "scope": box["scope"]}
        flow.oauth2session.token = token
        return token

    monkeypatch.setattr(wa, "_exchange_code", fake_exchange)
    monkeypatch.setattr(wa, "_fetch_email", lambda creds: "alice@gmail.com")
    return box


def test_finish_sign_in_returns_the_user(client_file, google):
    """A valid callback produces a signed-in user with a working, unexpired token."""
    pending, q = start(client_file)
    user = finish_sign_in(pending, "auth-code", q["state"], REDIRECT, client_file)
    assert user.email == "alice@gmail.com"
    assert user.credentials.token == "tok-new"
    assert not user.credentials.expired
    assert user.credentials.refresh_token is None      # online access only
    assert user.tz is None                             # loaded on first use


def test_finish_sign_in_sends_the_matching_pkce_verifier(client_file, google):
    """The token exchange includes the verifier that matches the URL's challenge."""
    pending, q = start(client_file)
    finish_sign_in(pending, "auth-code", q["state"], REDIRECT, client_file)
    assert google["code"] == "auth-code"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(google["code_verifier"].encode()).digest()).decode().rstrip("=")
    assert challenge == q["code_challenge"]


def test_finish_sign_in_rejects_unknown_state_without_calling_google(client_file, google):
    """A forged callback is refused before any token exchange."""
    pending, _ = start(client_file)
    with pytest.raises(SignInError, match="expired or was already used"):
        finish_sign_in(pending, "auth-code", "forged-state", REDIRECT, client_file)
    assert google["calls"] == 0


def test_finish_sign_in_rejects_replayed_callback(client_file, google):
    """The same callback URL can't be used twice."""
    pending, q = start(client_file)
    finish_sign_in(pending, "auth-code", q["state"], REDIRECT, client_file)
    with pytest.raises(SignInError):
        finish_sign_in(pending, "auth-code", q["state"], REDIRECT, client_file)


def test_finish_sign_in_requires_calendar_permission(client_file, google):
    """If the user unticks calendar access on Google's screen, sign-in fails clearly."""
    google["scope"] = "openid https://www.googleapis.com/auth/userinfo.email"
    pending, q = start(client_file)
    with pytest.raises(SignInError, match="Calendar access wasn't granted"):
        finish_sign_in(pending, "auth-code", q["state"], REDIRECT, client_file)


def test_finish_sign_in_reports_google_rejection(client_file, google):
    """An error from Google's token endpoint becomes a friendly SignInError."""
    google["fail"] = True
    pending, q = start(client_file)
    with pytest.raises(SignInError, match="Google didn't accept"):
        finish_sign_in(pending, "bad-code", q["state"], REDIRECT, client_file)


# --------------------------------------------------------------------------- #
# sign_out
# --------------------------------------------------------------------------- #
def test_sign_out_revokes_the_token(monkeypatch):
    """Signing out asks Google to revoke the access token."""
    posts = []
    monkeypatch.setattr("requests.post", lambda url, **kw: posts.append((url, kw["params"])))
    wa.sign_out(make_user(token="tok-a"))
    assert posts == [("https://oauth2.googleapis.com/revoke", {"token": "tok-a"})]


def test_sign_out_ignores_network_errors(monkeypatch):
    """If Google can't be reached, sign-out still completes (the token expires anyway)."""
    def boom(*a, **kw):
        raise ConnectionError("offline")

    monkeypatch.setattr("requests.post", boom)
    wa.sign_out(make_user())       # must not raise


def test_sign_out_without_token_makes_no_request(monkeypatch):
    """Nothing to revoke, nothing sent."""
    monkeypatch.setattr("requests.post", lambda *a, **kw: pytest.fail("no request expected"))
    wa.sign_out(UserContext(credentials=Credentials(token=None)))


# --------------------------------------------------------------------------- #
# Offline access (used by the FastAPI backend) and error codes
# --------------------------------------------------------------------------- #
def test_offline_sign_in_requests_a_refresh_token(client_file):
    """offline=True asks for a refresh token, which needs the consent screen."""
    pending = PendingSignIns()
    url = start_sign_in(pending, REDIRECT, client_file, offline=True)
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert q["access_type"] == "offline"
    assert q["prompt"].split() == ["consent", "select_account"]


def test_sign_in_errors_carry_codes(client_file, google):
    """Each failure has a fixed code the backend can pass to the browser."""
    pending, q = start(client_file)
    with pytest.raises(SignInError) as err:
        finish_sign_in(pending, "c", "forged", REDIRECT, client_file)
    assert err.value.code == "expired"

    google["fail"] = True
    with pytest.raises(SignInError) as err:
        finish_sign_in(pending, "c", q["state"], REDIRECT, client_file)
    assert err.value.code == "rejected"

    google["fail"] = False
    google["scope"] = "openid"
    pending, q = start(client_file)
    with pytest.raises(SignInError) as err:
        finish_sign_in(pending, "c", q["state"], REDIRECT, client_file)
    assert err.value.code == "no_calendar"


# --------------------------------------------------------------------------- #
# OAuth client from environment values (production: no credentials.json)
# --------------------------------------------------------------------------- #
def test_sign_in_works_with_in_memory_client_config(google, tmp_path, monkeypatch):
    """The whole sign-in runs from a config dict, with no client file on disk."""
    monkeypatch.chdir(tmp_path)                 # no credentials.json here
    client = wa.client_config_from_env_values("env-client.apps.googleusercontent.com", "env-secret")
    pending = PendingSignIns()
    url = start_sign_in(pending, REDIRECT, client, offline=True)
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert q["client_id"] == "env-client.apps.googleusercontent.com"
    assert "env-secret" not in url              # the secret never goes to the browser
    user = finish_sign_in(pending, "auth-code", q["state"], REDIRECT, client)
    assert user.email == "alice@gmail.com"
    assert user.credentials.client_secret == "env-secret"   # needed later to refresh tokens


# --------------------------------------------------------------------------- #
# Regression: the real oauthlib token parsing (no fake _exchange_code)
# --------------------------------------------------------------------------- #
def google_token_endpoint(monkeypatch, scope):
    """Fake only the HTTP call to Google's token endpoint; everything else
    (oauthlib parsing, google-auth credentials) runs for real."""
    import requests

    def fake_request(self, method, url, *args, **kwargs):
        r = requests.Response()
        r.status_code = 200
        r.headers["Content-Type"] = "application/json"
        r._content = json.dumps({
            "access_token": "ya29.real-shape", "expires_in": 3599, "refresh_token": "1//refresh",
            "scope": scope, "token_type": "Bearer", "id_token": "x.y.z",
        }).encode()
        r.url = url
        r.request = requests.Request(method, url).prepare()
        return r

    monkeypatch.setattr(requests.Session, "request", fake_request)
    monkeypatch.setattr(wa, "_fetch_email", lambda creds: "someone@school.edu")


def test_real_google_scope_format_is_accepted(monkeypatch, client_file):
    """Google returns scopes like 'email openid ...userinfo.email ...calendar'
    and oauthlib turns them into a list. Calendar access must still be detected.
    (This failed before: the list was stringified and the check never matched.)"""
    google_token_endpoint(
        monkeypatch,
        "email openid https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/calendar",
    )
    pending, q = start(client_file)
    user = finish_sign_in(pending, "4/real-looking-code", q["state"], REDIRECT, client_file)
    assert user.email == "someone@school.edu"
    assert user.credentials.token == "ya29.real-shape"
    assert user.credentials.refresh_token == "1//refresh"


def test_real_google_response_without_calendar_is_rejected(monkeypatch, client_file):
    """If the user unticked calendar access, the real parsing path still catches it."""
    google_token_endpoint(monkeypatch, "email openid https://www.googleapis.com/auth/userinfo.email")
    pending, q = start(client_file)
    with pytest.raises(SignInError) as err:
        finish_sign_in(pending, "4/real-looking-code", q["state"], REDIRECT, client_file)
    assert err.value.code == "no_calendar"


@pytest.mark.parametrize("scope", [
    f"openid {CALENDAR_SCOPE}",                 # string, as Google sends it
    ["openid", CALENDAR_SCOPE],                 # list, as oauthlib returns it
    ("openid", CALENDAR_SCOPE),
])
def test_granted_scopes_accepts_string_or_list(scope):
    assert CALENDAR_SCOPE in wa._granted_scopes({"scope": scope})


def test_granted_scopes_missing():
    assert wa._granted_scopes({}) == set()
