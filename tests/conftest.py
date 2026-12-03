"""Fixtures shared by every test (pytest loads this file automatically).

- The clock is frozen at ``tests.support.clock.NOW`` (``frozen_clock``).
- The user's time zone is IST unless a test changes it (``set_user_tz``).
- The real Google Calendar API is blocked; the ``cal`` fixture provides a
  :class:`~tests.support.fake_calendar.FakeCalendar` instead.
"""

import pytest

from tests.support.clock import FROZEN_DATETIME_MODULE, IST, NOW
from tests.support.fake_calendar import FakeCalendar


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """Freeze the clock at :data:`NOW` for every test (``autouse``).

    Replaces the ``datetime`` module name inside ``backend.agent.loop``,
    ``backend.tools.event_tools`` and ``backend.tools.scheduling_tools`` with a
    namespace whose ``datetime`` class is :class:`FrozenDateTime`. Results
    such as "is this in the past?" are then the same on every run.

    Args:
        monkeypatch: pytest's monkeypatch fixture; it undoes the patch
            after each test.

    Returns:
        datetime.datetime: :data:`NOW`, for tests that request this fixture
        by name.
    """
    import backend.agent.loop
    import backend.tools.event_tools
    import backend.tools.scheduling_tools

    for mod in (backend.tools.event_tools, backend.tools.scheduling_tools, backend.agent.loop):
        monkeypatch.setattr(mod, "datetime", FROZEN_DATETIME_MODULE)
    return NOW


# --------------------------------------------------------------------------- #
# User time zone
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def user_timezone(monkeypatch):
    """Pre-set the cached user time zone to IST for every test (``autouse``).

    ``load_user_timezone`` then returns it without any API call. The cache
    is restored after each test, so tests can't leak a zone into each other.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        ZoneInfo: :data:`IST`.
    """
    monkeypatch.setattr("backend.integrations.google_calendar._user_tz", IST)
    return IST


@pytest.fixture
def set_user_tz(monkeypatch):
    """Fixture to run a test as a user in another time zone.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        Callable[[ZoneInfo | None], None]: ``set_user_tz(LONDON)``. Pass
        ``None`` to clear the cache, so the next ``load_user_timezone`` call
        asks the (fake) calendar's settings.
    """
    def _set(tz):
        """Replace the cached user time zone."""
        monkeypatch.setattr("backend.integrations.google_calendar._user_tz", tz)

    return _set


def _no_real_calendar():
    """Stand-in for ``get_calendar_service`` that always fails.

    Raises:
        RuntimeError: Always, so a test that forgot the ``cal`` fixture fails
            loudly instead of using the real calendar.
    """
    raise RuntimeError(
        "Test tried to reach the real Google Calendar API. Use the `cal` fixture."
    )


@pytest.fixture(autouse=True)
def block_real_calendar(monkeypatch):
    """Block the real Calendar API in every test (``autouse``).

    Patches ``get_calendar_service`` in both tool modules with
    :func:`_no_real_calendar`. The ``cal`` fixture later replaces it with a
    :class:`FakeCalendar`.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr("backend.tools.event_tools.get_calendar_service", _no_real_calendar)
    monkeypatch.setattr("backend.tools.scheduling_tools.get_calendar_service", _no_real_calendar)


@pytest.fixture
def cal(monkeypatch, block_real_calendar) -> FakeCalendar:
    """Give the test an empty fake calendar that all tools will use.

    It depends on ``block_real_calendar`` so this patch is applied after
    the safety net, not overwritten by it.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        block_real_calendar: Listed only to fix the fixture order.

    Returns:
        FakeCalendar: Add events to it before calling a tool, and inspect
        ``inserted``/``patched``/``deleted`` afterwards.
    """
    fake = FakeCalendar()
    monkeypatch.setattr("backend.tools.event_tools.get_calendar_service", lambda: fake)
    monkeypatch.setattr("backend.tools.scheduling_tools.get_calendar_service", lambda: fake)
    return fake
