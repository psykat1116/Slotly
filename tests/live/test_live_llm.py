"""OPTIONAL live tests: the real Groq LLM drives the agent, but the calendar
is still the in-memory FakeCalendar (your real Google Calendar is never touched).

These check that the model picks the right tools and arguments from natural
language. They cost Groq quota (free tier: ~30 req/min, 8K tokens/min), so
they are skipped unless you opt in:

    RUN_LIVE_TESTS=1 pytest -m live

A pause between tests keeps us under the tokens-per-minute limit.
"""

import os
import time

import pytest
from langchain_core.messages import ToolMessage

from backend.agent.loop import create_scheduler_agent
from tests.support.clock import FUTURE

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("RUN_LIVE_TESTS") != "1" or not os.getenv("GROQ_API_KEY"),
        reason="live LLM test: set RUN_LIVE_TESTS=1 and GROQ_API_KEY",
    ),
]

PAUSE_SECONDS = int(os.getenv("LIVE_TEST_PAUSE", "20"))


@pytest.fixture(autouse=True)
def rate_limit_pause():
    """Sleep after each live test to stay under Groq's tokens-per-minute limit.

    The pause length is ``PAUSE_SECONDS``, set by the ``LIVE_TEST_PAUSE``
    environment variable (default 20 seconds).

    Yields:
        None: The test runs at the ``yield``; the sleep happens afterwards.
    """
    yield
    time.sleep(PAUSE_SECONDS)


def tools_called(history) -> list[str]:
    """List the tools the LLM asked to call, in order.

    Args:
        history: The message list returned by ``run_agent``.

    Returns:
        list[str]: Tool names, one per call, e.g.
        ``["create_event", "find_free_slots"]``. Repeated calls appear again.
    """
    names = []
    for m in history:
        for tc in getattr(m, "tool_calls", None) or []:
            names.append(tc["name"])
    return names


def test_live_relative_date_is_resolved_and_booked(cal):
    """The real LLM resolves 'tomorrow at 3pm' and books the correct slot."""
    # Frozen now: Tue 2030-01-15 11:00 IST -> "tomorrow" = 2030-01-16.
    run = create_scheduler_agent()
    _, history = run("Schedule 'Design review' tomorrow at 3pm for 45 minutes")
    assert len(cal.inserted) == 1
    ev = cal.inserted[0]
    assert "design review" in ev["summary"].lower()
    assert ev["start"]["dateTime"] == "2030-01-16T15:00:00+05:30"
    assert ev["end"]["dateTime"] == "2030-01-16T15:45:00+05:30"


def test_live_past_date_is_not_booked(cal):
    """The real LLM does not book a meeting in the past and still replies."""
    run = create_scheduler_agent()
    text, _ = run("Book a call yesterday at 10am for 30 minutes")
    assert cal.inserted == []
    assert text.strip()


def test_live_conflict_triggers_alternative_search(cal):
    """On a conflict, the real LLM calls find_free_slots to suggest alternatives."""
    cal.add_event("Existing meeting", FUTURE, "15:00", "16:00")
    run = create_scheduler_agent()
    text, history = run(f"Book a 1 hour sync on {FUTURE} at 3pm")
    assert cal.inserted == []
    assert "find_free_slots" in tools_called(history)
    assert any(isinstance(m, ToolMessage) and "Conflict" in m.content for m in history)
