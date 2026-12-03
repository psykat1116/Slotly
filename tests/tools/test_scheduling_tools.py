"""Tests for find_free_slots and analyse_booking_patterns
(backend/tools/scheduling_tools.py)."""

import re

import pytest

from backend.tools.event_tools import create_event
from backend.tools.scheduling_tools import analyse_booking_patterns, find_free_slots
from tests.support.clock import FUTURE, LONDON, TODAY

SLOT_RE = re.compile(r"(\d\d:\d\d) – (\d\d:\d\d) [A-Z0-9+-]+")   # any zone label: IST, GMT, BST, +04


def slots(date=FUTURE, duration=60, attendees=None) -> tuple[str, list[tuple[str, str]]]:
    """Call ``find_free_slots`` and also return the slots as parsed tuples.

    Args:
        date: Day to scan, ``YYYY-MM-DD``.
        duration: Meeting length in minutes.
        attendees: Optional attendee emails. ``None`` leaves the argument
            out entirely; ``[]`` passes an empty list.

    Returns:
        tuple[str, list[tuple[str, str]]]: ``(raw_reply, [("09:00", "10:00"), ...])``.
    """
    args = {"date": date, "duration_minutes": duration}
    if attendees is not None:
        args["attendee_emails"] = attendees
    out = find_free_slots.invoke(args)
    return out, SLOT_RE.findall(out)


# --------------------------------------------------------------------------- #
# find_free_slots — organizer only
# --------------------------------------------------------------------------- #
def test_empty_day_offers_every_half_hour_in_working_hours(cal):
    """An empty day offers a slot every 30 min from 09:00 to 17:00 for 1 hour."""
    _, found = slots(duration=60)
    assert found[0] == ("09:00", "10:00")
    assert found[-1] == ("17:00", "18:00")
    assert len(found) == 17  # 09:00, 09:30, ..., 17:00


def test_slots_never_exceed_working_hours(cal):
    """No slot ends after 18:00."""
    _, found = slots(duration=90)
    assert all(end <= "18:00" for _, end in found)
    assert found[-1] == ("16:30", "18:00")


def test_busy_block_is_excluded(cal):
    """Slots overlapping a meeting are excluded; back-to-back slots are kept."""
    cal.add_event("Meeting", FUTURE, "10:00", "11:00")
    _, found = slots(duration=60)
    assert ("09:00", "10:00") in found        # ends exactly when meeting starts
    assert ("09:30", "10:30") not in found
    assert ("10:00", "11:00") not in found
    assert ("10:30", "11:30") not in found
    assert ("11:00", "12:00") in found        # starts exactly when meeting ends


def test_gap_too_short_is_skipped(cal):
    """A gap shorter than the meeting duration produces no slot."""
    cal.add_event("A", FUTURE, "09:00", "10:00")
    cal.add_event("B", FUTURE, "10:30", "18:00")
    out, found = slots(duration=60)
    assert found == []
    assert "No free 60-min slots" in out


def test_gap_exactly_the_right_size(cal):
    """A gap exactly as long as the meeting produces one slot."""
    cal.add_event("A", FUTURE, "09:00", "10:00")
    cal.add_event("B", FUTURE, "10:30", "18:00")
    _, found = slots(duration=30)
    assert found == [("10:00", "10:30")]


def test_overlapping_and_nested_busy_blocks(cal):
    """Overlapping and nested meetings are merged into one busy block."""
    cal.add_event("Long", FUTURE, "09:00", "13:00")
    cal.add_event("Nested", FUTURE, "10:00", "11:00")      # fully inside "Long"
    cal.add_event("Overlap", FUTURE, "12:30", "14:00")
    _, found = slots(duration=60)
    assert found[0] == ("14:00", "15:00")


def test_events_outside_working_hours_are_ignored(cal):
    """Events before 09:00 or after 18:00 don't remove any slots."""
    cal.add_event("Early gym", FUTURE, "06:00", "08:00")
    cal.add_event("Dinner", FUTURE, "19:00", "21:00")
    _, found = slots(duration=60)
    assert len(found) == 17


def test_event_straddling_work_start_is_clamped(cal):
    """An event starting before 09:00 blocks only until it ends."""
    cal.add_event("Breakfast meeting", FUTURE, "08:00", "09:45")
    _, found = slots(duration=30)
    assert found[0] == ("09:45", "10:15")


def test_slot_start_times_realign_after_odd_end_time(cal):
    """After a meeting ending at an odd time, slots start right at its end."""
    cal.add_event("Odd", FUTURE, "09:00", "10:15")
    _, found = slots(duration=30)
    assert found[:2] == [("10:15", "10:45"), ("10:45", "11:15")]


def test_all_day_events_are_ignored_by_slot_finder(cal):
    """An ordinary all-day event does not remove any slots."""
    cal.add_event("Birthday", FUTURE, all_day=True)
    _, found = slots(duration=60)
    assert len(found) == 17


def test_fully_booked_day(cal):
    """A day booked through working hours returns a 'No free slots' message."""
    cal.add_event("All day long", FUTURE, "08:00", "19:00")
    out, found = slots()
    assert found == [] and "No free 60-min slots" in out


# --------------------------------------------------------------------------- #
# find_free_slots — attendees
# --------------------------------------------------------------------------- #
def test_attendee_busy_time_is_excluded(cal):
    """An attendee's busy time is excluded and the header lists them."""
    cal.set_busy("rahul@x.com", FUTURE, "09:00", "12:00")
    out, found = slots(duration=60, attendees=["rahul@x.com"])
    assert found[0] == ("12:00", "13:00")
    assert "mutual with: rahul@x.com" in out


def test_mutual_slots_across_organizer_and_two_attendees(cal):
    """Only slots free for the organizer and every attendee are returned."""
    cal.add_event("Mine", FUTURE, "09:00", "11:00")
    cal.set_busy("a@x.com", FUTURE, "11:00", "13:00")
    cal.set_busy("b@x.com", FUTURE, "13:00", "17:00")
    _, found = slots(duration=60, attendees=["a@x.com", "b@x.com"])
    assert found == [("17:00", "18:00")]


def test_no_mutual_slot_message_mentions_everyone(cal):
    """With no mutual slot, the message says no time works for everyone."""
    cal.set_busy("a@x.com", FUTURE, "09:00", "18:00")
    out, found = slots(attendees=["a@x.com"])
    assert found == [] and "that work for everyone" in out


def test_unreachable_attendee_is_reported_not_assumed_busy(cal):
    """A hidden attendee calendar is reported as unchecked, not as busy."""
    cal.set_visible("a@x.com")
    out, found = slots(attendees=["a@x.com", "hidden@x.com"])
    assert len(found) == 17
    assert "Could not check availability for: hidden@x.com" in out
    header = out.splitlines()[0]
    assert "mutual with: a@x.com" in header and "hidden@x.com" not in header


# --------------------------------------------------------------------------- #
# find_free_slots — never in the past
# --------------------------------------------------------------------------- #
@pytest.fixture
def set_now(monkeypatch):
    """Fixture to move the frozen clock to another time on ``TODAY``.

    Args:
        monkeypatch: Used to replace ``clock.NOW``; restored after the test.

    Returns:
        Callable[[str, int], None]: ``set_now("11:10")`` or
        ``set_now("11:30", seconds=5)``.
    """
    import tests.support.clock as clock

    def _set(hhmm: str, seconds: int = 0):
        """Set the frozen time to ``hhmm`` (and ``seconds``) on ``TODAY``."""
        h, m = map(int, hhmm.split(":"))
        monkeypatch.setattr(clock, "NOW", clock.NOW.replace(hour=h, minute=m, second=seconds))

    return _set


def test_no_past_slots_offered_for_today(cal):
    """For today, no slot before the current time is offered."""
    # Frozen now = 11:00 IST on TODAY.
    _, found = slots(date=TODAY, duration=30)
    assert found[0] == ("11:00", "11:30")
    assert all(start >= "11:00" for start, _ in found)


@pytest.mark.parametrize(
    "now, first_slot",
    [("11:10", "11:30"), ("11:30", "11:30"), ("11:31", "12:00"), ("08:00", "09:00")],
)
def test_today_slots_start_at_next_half_hour(cal, set_now, now, first_slot):
    """Today's first slot starts at the next :00 or :30 (or 09:00 if earlier)."""
    set_now(now)
    _, found = slots(date=TODAY, duration=30)
    assert found[0][0] == first_slot


def test_today_rounds_up_when_seconds_have_passed(cal, set_now):
    """A few seconds past a boundary rounds up to the next half hour."""
    set_now("11:30", seconds=5)
    _, found = slots(date=TODAY, duration=30)
    assert found[0][0] == "12:00"


def test_today_meeting_in_progress_is_still_busy(cal):
    """A meeting that has already started still blocks until it ends."""
    # 10:30-11:30 has started already but still blocks until 11:30.
    cal.add_event("In progress", TODAY, "10:30", "11:30")
    _, found = slots(date=TODAY, duration=30)
    assert found[0] == ("11:30", "12:00")


def test_today_after_working_hours(cal, set_now):
    """After 18:00 today, no slots are offered and no API call is made."""
    set_now("18:00")
    out, found = slots(date=TODAY)
    assert found == [] and "already over" in out
    assert cal.list_calls == []   # no API call wasted


def test_past_date_returns_message_without_api_call(cal):
    """A past date returns 'already over' without calling the API."""
    out, found = slots(date="2030-01-10")
    assert found == [] and "already over" in out
    assert cal.list_calls == []


@pytest.mark.parametrize("duration", [0, -30])
def test_find_free_slots_rejects_non_positive_duration(cal, duration):
    """A zero or negative duration is rejected."""
    out, found = slots(duration=duration)
    assert found == [] and "Invalid duration" in out


# --------------------------------------------------------------------------- #
# find_free_slots <-> create_event consistency
# --------------------------------------------------------------------------- #
def book(start: str, date: str = FUTURE, duration: int = 60) -> str:
    """Try to book a meeting called ``"Sync"`` with ``create_event``.

    Args:
        start: Start time ``HH:MM`` IST.
        date: Day, ``YYYY-MM-DD``.
        duration: Length in minutes.

    Returns:
        str: The tool's reply text (contains ``"created"`` on success).
    """
    return create_event.invoke(
        {"title": "Sync", "date": date, "start_time": start, "duration_minutes": duration}
    )


def test_suggested_slot_can_actually_be_booked(cal):
    """The first suggested slot can be booked with create_event."""
    cal.add_event("Birthday", FUTURE, all_day=True)
    _, found = slots(duration=60)
    start, _ = found[0]
    assert "created" in book(start)


@pytest.mark.parametrize(
    "event_kwargs",
    [
        {"all_day": True},                                   # birthday / holiday
        {"all_day": True, "eventType": "outOfOffice"},       # on leave
        {"start": "12:00", "end": "13:00"},                  # normal meeting
        {"start": "12:00", "end": "13:00", "transparency": "transparent"},  # "show as free"
        {"start": "12:00", "end": "13:00",                                  # invite I declined
         "attendees": [{"email": "me@x.com", "self": True, "responseStatus": "declined"}]},
    ],
)
def test_every_suggested_slot_is_bookable(cal, event_kwargs):
    """Property-style check: the slot finder and conflict check use one busy rule."""
    cal.add_event("Existing", FUTURE, **event_kwargs)
    _, found = slots(duration=60)
    for start, _ in found:
        result = book(start)
        assert "created" in result, (start, result)
        cal.store.remove(cal.inserted.pop())   # undo so the next slot is tested alone


def test_every_mutual_slot_is_bookable_with_attendees(cal):
    """Every slot suggested for a group can be booked with the same attendees."""
    cal.add_event("Mine", FUTURE, "09:00", "10:30")
    cal.set_busy("a@x.com", FUTURE, "11:00", "13:00")
    cal.set_busy("b@x.com", FUTURE, "14:15", "15:00")
    attendees = ["a@x.com", "b@x.com"]
    _, found = slots(duration=45, attendees=attendees)
    assert found, "expected some mutual slots"
    for start, _ in found:
        result = create_event.invoke({"title": "Group", "date": FUTURE, "start_time": start,
                                      "duration_minutes": 45, "attendee_emails": attendees})
        assert "created" in result, (start, result)
        cal.store.remove(cal.inserted.pop())


def test_declined_invite_does_not_block_slots(cal):
    """A meeting the user declined leaves its time free."""
    cal.add_event("Declined all-hands", FUTURE, "09:00", "18:00",
                  attendees=[{"email": "me@x.com", "self": True, "responseStatus": "declined"}])
    _, found = slots(duration=60)
    assert len(found) == 17


def test_out_of_office_day_has_no_slots(cal):
    """An all-day out-of-office event leaves no free slots."""
    cal.add_event("On leave", FUTURE, all_day=True, eventType="outOfOffice")
    out, found = slots()
    assert found == [] and "No free" in out


def test_show_as_free_event_does_not_block_slots(cal):
    """An event marked 'show as free' does not remove any slots."""
    cal.add_event("Optional webinar", FUTURE, "09:00", "18:00", transparency="transparent")
    _, found = slots(duration=60)
    assert len(found) == 17


# --------------------------------------------------------------------------- #
# analyse_booking_patterns
# --------------------------------------------------------------------------- #
def test_patterns_with_no_history(cal):
    """With no past events, the analysis says there is nothing to analyse."""
    assert analyse_booking_patterns.invoke({}) == "No events found in the past 30 days to analyse."


def test_patterns_only_look_at_last_30_days(cal):
    """The analysis queries exactly the last 30 days up to now."""
    analyse_booking_patterns.invoke({})
    call = cal.list_calls[-1]
    assert call["timeMin"].startswith("2029-12-16T11:00")
    assert call["timeMax"].startswith("2030-01-15T11:00")


def test_patterns_summary(cal):
    """Busiest/lightest day, preferred hour and average duration are computed correctly."""
    # Mondays: 3 meetings at 10:00, Wednesday: 1 at 15:00. Tuesday has none,
    # so it is the lightest working day.
    cal.add_event("M1", "2030-01-07", "10:00", "10:30")   # Monday
    cal.add_event("M2", "2030-01-14", "10:00", "11:00")   # Monday
    cal.add_event("M3", "2029-12-31", "10:00", "10:30")   # Monday
    cal.add_event("W1", "2030-01-09", "15:00", "16:00")   # Wednesday
    cal.add_event("Ignored all-day", "2030-01-08", all_day=True)
    cal.add_event("Too old", "2029-12-01", "10:00", "11:00")
    cal.add_event("In the future", FUTURE, "10:00", "11:00")

    out = analyse_booking_patterns.invoke({})
    assert "4 timed events" in out
    assert "Busiest day      : Monday (3 meetings)" in out
    assert "Lightest day     : Tuesday (0 meetings)" in out
    assert "Preferred hour   : 10:00 – 11:00 IST" in out
    assert "Avg. duration    : 45 min" in out            # (30 + 60 + 30 + 60) / 4
    assert "Monday: 3, Wednesday: 1" in out


def test_lightest_day_can_be_a_day_with_no_meetings(cal):
    """A working day with zero meetings is lighter than any day that has some."""
    for date in ["2030-01-07", "2030-01-08", "2030-01-09", "2030-01-10"]:   # Mon–Thu
        cal.add_event("Busy", date, "10:00", "11:00")
    assert "Lightest day     : Friday (0 meetings)" in analyse_booking_patterns.invoke({})


def test_lightest_day_is_never_a_weekend(cal):
    """A Saturday with one meeting is not suggested over working days with more."""
    for date in ["2030-01-07", "2030-01-08", "2030-01-09", "2030-01-10", "2030-01-11"]:  # Mon–Fri
        cal.add_event("A", date, "10:00", "11:00")
        cal.add_event("B", date, "14:00", "15:00")
    cal.add_event("Weekend thing", "2030-01-12", "10:00", "11:00")            # Saturday
    out = analyse_booking_patterns.invoke({})
    assert "Lightest day     : Monday (2 meetings)" in out                   # tie → earliest weekday
    assert "Saturday: 1" in out                                              # still reported


def test_patterns_read_every_page_including_the_most_recent_events(cal):
    """More than one page of events (250) is fully read, so recent weeks aren't dropped."""
    import datetime as dt

    day = dt.date(2029, 12, 17)
    while day <= dt.date(2030, 1, 14):                    # 29 days inside the window
        for hour in range(8, 19):                         # 11 meetings a day → 319 total
            cal.add_event("M", day.isoformat(), f"{hour:02d}:00", f"{hour:02d}:30")
        day += dt.timedelta(days=1)

    out = analyse_booking_patterns.invoke({})
    assert "319 timed events" in out
    assert [c["pageToken"] for c in cal.list_calls] == [None, "250"]


def test_patterns_ignore_declined_invites(cal):
    """Meetings the user declined don't count as habits."""
    cal.add_event("Went", "2030-01-07", "10:00", "11:00")
    cal.add_event("Declined", "2030-01-08", "16:00", "17:00",
                  attendees=[{"email": "me@x.com", "self": True, "responseStatus": "declined"}])
    out = analyse_booking_patterns.invoke({})
    assert "1 timed events" in out and "Tuesday: 1" not in out


def test_patterns_exclude_very_long_events_from_average(cal):
    """Events longer than 8 hours are left out of the average duration."""
    cal.add_event("Normal", "2030-01-07", "10:00", "11:00")
    cal.add_event("Hackathon", "2030-01-08", "09:00", "19:00")  # 600 min > 480 cap
    assert "Avg. duration    : 60 min" in analyse_booking_patterns.invoke({})


# --------------------------------------------------------------------------- #
# User in another time zone (London). Frozen now = 11:00 IST = 05:30 GMT.
# FakeCalendar.add_event / set_busy take IST times.
# --------------------------------------------------------------------------- #
@pytest.fixture
def london(set_user_tz):
    """Run the test as a user whose Google Calendar is set to Europe/London."""
    set_user_tz(LONDON)


def test_london_working_hours_are_9_to_6_london_time(cal, london):
    """Slots run 09:00–18:00 GMT; an event at 14:30–15:30 IST (09:00–10:00 GMT) blocks the first hour."""
    cal.add_event("India call", FUTURE, "14:30", "15:30")
    out, found = slots(duration=60)
    assert found[0] == ("10:00", "11:00")
    assert found[-1] == ("17:00", "18:00")
    assert "GMT" in out and "IST" not in out


def test_london_today_starts_at_9_not_at_ist_now(cal, london):
    """At 05:30 GMT nothing has started yet, so today's slots start at 09:00 London time."""
    _, found = slots(date=TODAY, duration=60)
    assert found[0] == ("09:00", "10:00")


def test_london_attendee_busy_time_is_converted(cal, london):
    """An attendee busy 14:30–17:30 IST is busy 09:00–12:00 GMT."""
    cal.set_busy("a@x.com", FUTURE, "14:30", "17:30")
    _, found = slots(duration=60, attendees=["a@x.com"])
    assert found[0] == ("12:00", "13:00")


def test_london_patterns_report_hours_in_london_time(cal, london):
    """Meetings at 15:30 IST show as a 10:00 GMT habit for a London user."""
    cal.add_event("M1", "2030-01-07", "15:30", "16:30")
    cal.add_event("M2", "2030-01-14", "15:30", "16:30")
    out = analyse_booking_patterns.invoke({})
    assert "Preferred hour   : 10:00 – 11:00 GMT" in out
    assert "Busiest day      : Monday" in out
