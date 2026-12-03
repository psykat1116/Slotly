"""Tests for create/update/delete/list tools (backend/tools/event_tools.py),
run against the in-memory FakeCalendar."""

import pytest

from backend.tools.event_tools import (
    _build_rrule,
    create_event,
    delete_event,
    get_calendar_events,
    update_event,
)
from tests.support.clock import FUTURE, FUTURE_2, LONDON, TODAY, YESTERDAY


def create(**overrides):
    """Call the ``create_event`` tool with sensible defaults.

    Defaults: ``"Design review"`` on ``FUTURE`` at 15:00 for 60 minutes.

    Args:
        **overrides: Any ``create_event`` argument to change, e.g.
            ``start_time="09:00"`` or ``attendee_emails=[...]``.

    Returns:
        str: The tool's reply text.
    """
    args = {"title": "Design review", "date": FUTURE, "start_time": "15:00", "duration_minutes": 60}
    args.update(overrides)
    return create_event.invoke(args)


# --------------------------------------------------------------------------- #
# _build_rrule
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "freq, count, until, expected",
    [
        ("WEEKLY", 4, None, "RRULE:FREQ=WEEKLY;COUNT=4"),
        ("daily", 10, None, "RRULE:FREQ=DAILY;COUNT=10"),
        ("MONTHLY", None, None, "RRULE:FREQ=MONTHLY"),
    ],
)
def test_build_rrule_count_and_open_ended(freq, count, until, expected):
    """_build_rrule handles COUNT, open-ended rules and lowercase frequencies."""
    assert _build_rrule(freq, count, until) == expected


def test_build_rrule_until_has_rfc5545_format():
    """UNTIL is written in the RFC 5545 UTC format YYYYMMDDTHHMMSSZ."""
    rule = _build_rrule("WEEKLY", None, "2030-03-31")
    assert rule.startswith("RRULE:FREQ=WEEKLY;UNTIL=20300331T")
    assert rule.endswith("Z")


def test_build_rrule_until_is_end_of_day_ist_in_utc():
    """UNTIL is 23:59:59 IST on the end date, converted to UTC."""
    # 23:59:59 IST on 31 Mar == 18:29:59 UTC on 31 Mar.
    assert _build_rrule("DAILY", None, "2030-03-31") == "RRULE:FREQ=DAILY;UNTIL=20300331T182959Z"


def test_build_rrule_until_excludes_early_morning_meeting_next_day():
    """A daily 05:00 IST meeting 'until 31 Mar' must not also occur on 1 Apr.
    1 Apr 05:00 IST is 31 Mar 23:30 UTC, which the old 23:59:59Z UNTIL let through."""
    import datetime

    until = _build_rrule("DAILY", None, "2030-03-31").split("UNTIL=")[1]
    until_utc = datetime.datetime.strptime(until, "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc)
    last_wanted = datetime.datetime.fromisoformat("2030-03-31T05:00:00+05:30")
    first_unwanted = datetime.datetime.fromisoformat("2030-04-01T05:00:00+05:30")
    assert last_wanted <= until_utc < first_unwanted


# --------------------------------------------------------------------------- #
# create_event — happy path
# --------------------------------------------------------------------------- #
def test_create_event_inserts_correct_body(cal):
    """A valid request inserts an event with the right title, IST times and no extra fields."""
    result = create()
    assert "created" in result and "https://calendar.test/" in result
    assert len(cal.inserted) == 1
    body = cal.inserted[0]
    assert body["summary"] == "Design review"
    assert body["start"] == {"dateTime": "2030-01-17T15:00:00+05:30", "timeZone": "Asia/Kolkata"}
    assert body["end"] == {"dateTime": "2030-01-17T16:00:00+05:30", "timeZone": "Asia/Kolkata"}
    assert "attendees" not in body and "recurrence" not in body


def test_create_event_crossing_midnight(cal):
    """A meeting that runs past midnight ends on the next day."""
    create(start_time="23:30", duration_minutes=60)
    assert cal.inserted[0]["end"]["dateTime"] == "2030-01-18T00:30:00+05:30"


def test_create_event_later_today_is_allowed(cal):
    """A meeting later today is accepted by the past-date guard."""
    # Frozen now is 11:00 IST on TODAY.
    assert "created" in create(date=TODAY, start_time="11:30")


# --------------------------------------------------------------------------- #
# create_event — past-date guard
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("date, time", [(YESTERDAY, "15:00"), (TODAY, "10:59"), ("2020-01-01", "09:00")])
def test_create_event_rejects_past_times(cal, date, time):
    """Times before now (yesterday, earlier today, past years) are rejected."""
    result = create(date=date, start_time=time)
    assert "in the past" in result
    assert cal.inserted == []


# --------------------------------------------------------------------------- #
# create_event — conflicts
# --------------------------------------------------------------------------- #
def test_create_event_rejects_overlap_with_organizer_event(cal):
    """Booking over an existing event is refused and names the clashing event."""
    cal.add_event("1:1 with manager", FUTURE, "15:30", "16:00")
    result = create()
    assert "Conflict detected" in result and "1:1 with manager" in result
    assert cal.inserted == []


def test_create_event_allows_back_to_back(cal):
    """A meeting that exactly fills the gap between two events is allowed."""
    cal.add_event("Earlier", FUTURE, "14:00", "15:00")
    cal.add_event("Later", FUTURE, "16:00", "17:00")
    assert "created" in create()


def test_create_event_ignores_events_on_other_days(cal):
    """An event at the same time on another day is not a conflict."""
    cal.add_event("Same time, next day", FUTURE_2, "15:00", "16:00")
    assert "created" in create()


# --------------------------------------------------------------------------- #
# create_event — attendees
# --------------------------------------------------------------------------- #
def test_create_event_invites_free_attendees(cal):
    """Free attendees are added to the event's attendee list."""
    cal.set_visible("priya@x.com")
    cal.set_busy("rahul@x.com", FUTURE, "09:00", "10:00")
    result = create(attendee_emails=["priya@x.com", "rahul@x.com"])
    assert "created" in result and "priya@x.com" in result
    assert cal.inserted[0]["attendees"] == [{"email": "priya@x.com"}, {"email": "rahul@x.com"}]


def test_create_event_rejects_when_attendee_busy(cal):
    """Booking is refused when an attendee is busy, naming that attendee."""
    cal.set_busy("rahul@x.com", FUTURE, "15:30", "16:30")
    result = create(attendee_emails=["rahul@x.com"])
    assert "Conflict detected" in result and "rahul@x.com" in result
    assert cal.inserted == []


def test_create_event_skips_unreachable_attendee_calendar(cal):
    """An attendee with a hidden calendar is still invited and doesn't block booking."""
    # Hidden calendars can't be checked, so they don't block the booking.
    result = create(attendee_emails=["hidden@x.com"])
    assert "created" in result
    assert cal.inserted[0]["attendees"] == [{"email": "hidden@x.com"}]


def test_create_event_checks_organizer_before_querying_freebusy(cal):
    """An organizer conflict is found first, so no freebusy call is wasted."""
    cal.add_event("Busy", FUTURE, "15:00", "16:00")
    create(attendee_emails=["priya@x.com"])
    assert cal.freebusy_queries == []


# --------------------------------------------------------------------------- #
# create_event — recurrence
# --------------------------------------------------------------------------- #
def test_create_event_weekly_with_count(cal):
    """A weekly meeting with a count gets the right RRULE and a conflict-check warning."""
    result = create(repeat_frequency="weekly", repeat_count=4)
    assert cal.inserted[0]["recurrence"] == ["RRULE:FREQ=WEEKLY;COUNT=4"]
    assert "repeating weekly for 4 occurrences" in result
    assert "only the first occurrence was checked" in result


def test_create_event_daily_until(cal):
    """A daily meeting with an end date gets an UNTIL rule."""
    result = create(repeat_frequency="DAILY", repeat_until="2030-01-31")
    assert cal.inserted[0]["recurrence"][0].startswith("RRULE:FREQ=DAILY;UNTIL=20300131T")
    assert "until 2030-01-31" in result


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"repeat_frequency": "HOURLY"}, "Unsupported repeat_frequency"),
        ({"repeat_frequency": "WEEKLY", "repeat_count": 3, "repeat_until": "2030-02-01"}, "only one of"),
        ({"repeat_count": 3}, "repeat_frequency is required"),
        ({"repeat_until": "2030-02-01"}, "repeat_frequency is required"),
    ],
)
def test_create_event_rejects_invalid_recurrence(cal, kwargs, expected):
    """Bad frequency, both count and until, or a count/until without frequency are rejected."""
    assert expected in create(**kwargs)
    assert cal.inserted == []


def test_create_event_recurring_only_checks_first_occurrence(cal):
    """Known limitation: a clash on a later occurrence is not detected."""
    # Documents the known limitation: a clash on week 2 is not detected.
    cal.add_event("Clash in week 2", "2030-01-24", "15:00", "16:00")
    assert "created" in create(repeat_frequency="WEEKLY", repeat_count=4)


# --------------------------------------------------------------------------- #
# create_event — input validation
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("duration", [0, -30])
def test_create_event_rejects_non_positive_duration(cal, duration):
    """A zero or negative duration is rejected."""
    assert "Invalid duration" in create(duration_minutes=duration)
    assert cal.inserted == []


def test_create_event_rejects_zero_repeat_count(cal):
    """repeat_count=0 is rejected."""
    assert "Invalid repeat_count" in create(repeat_frequency="WEEKLY", repeat_count=0)
    assert cal.inserted == []


def test_create_event_rejects_until_before_first_occurrence(cal):
    """An end date before the first occurrence is rejected."""
    assert "before the first occurrence" in create(repeat_frequency="DAILY", repeat_until="2030-01-16")
    assert cal.inserted == []


def test_create_event_until_on_same_day_is_allowed(cal):
    """An end date equal to the first occurrence's date is allowed."""
    assert "created" in create(repeat_frequency="DAILY", repeat_until=FUTURE)


# --------------------------------------------------------------------------- #
# create_event — which events count as busy (shared rule with find_free_slots)
# --------------------------------------------------------------------------- #
def test_create_event_ignores_ordinary_all_day_event(cal):
    """An ordinary all-day event does not block booking."""
    cal.add_event("Birthday", FUTURE, all_day=True)
    assert "created" in create()


def test_create_event_blocked_by_all_day_out_of_office(cal):
    """An all-day out-of-office event blocks booking that day."""
    cal.add_event("On leave", FUTURE, all_day=True, eventType="outOfOffice")
    result = create()
    assert "Conflict detected" in result and "On leave" in result


def test_create_event_ignores_show_as_free_event(cal):
    """An event marked 'show as free' does not block booking."""
    cal.add_event("Optional webinar", FUTURE, "15:00", "16:00", transparency="transparent")
    assert "created" in create()


def test_create_event_ignores_invite_i_declined(cal):
    """A meeting the user declined doesn't block booking over it."""
    cal.add_event("Declined sync", FUTURE, "15:00", "16:00",
                  attendees=[{"email": "me@x.com", "self": True, "responseStatus": "declined"}])
    assert "created" in create()


def test_create_event_still_blocked_by_invite_i_accepted(cal):
    """A meeting the user accepted still blocks."""
    cal.add_event("Accepted sync", FUTURE, "15:00", "16:00",
                  attendees=[{"email": "me@x.com", "self": True, "responseStatus": "accepted"}])
    assert "Conflict detected" in create()


# --------------------------------------------------------------------------- #
# update_event
# --------------------------------------------------------------------------- #
def update(**args):
    """Call the ``update_event`` tool.

    Args:
        **args: ``update_event`` arguments; ``date`` and ``title`` are required.

    Returns:
        str: The tool's reply text.
    """
    return update_event.invoke(args)


def test_update_event_reschedules_time_and_keeps_duration(cal):
    """Changing only the start time keeps the original duration and title."""
    ev = cal.add_event("Sprint planning", FUTURE, "10:00", "11:30")
    result = update(date=FUTURE, title="sprint", new_start_time="14:00")
    assert "now on 2030-01-17 at 14:00 IST for 90 min" in result
    assert ev["start"]["dateTime"] == "2030-01-17T14:00:00+05:30"
    assert ev["end"]["dateTime"] == "2030-01-17T15:30:00+05:30"
    assert ev["summary"] == "Sprint planning"


def test_update_event_moves_to_new_date_keeping_time(cal):
    """Changing only the date keeps the original start time."""
    ev = cal.add_event("Sync", FUTURE, "10:00", "10:30")
    update(date=FUTURE, title="Sync", new_date=FUTURE_2)
    assert ev["start"]["dateTime"] == "2030-01-18T10:00:00+05:30"


def test_update_event_rename_only(cal):
    """Renaming leaves the time unchanged."""
    ev = cal.add_event("Sync", FUTURE, "10:00", "10:30")
    update(date=FUTURE, title="Sync", new_title="Design sync")
    assert ev["summary"] == "Design sync"
    assert ev["start"]["dateTime"] == "2030-01-17T10:00:00+05:30"


def test_update_event_change_duration(cal):
    """Changing only the duration moves just the end time."""
    ev = cal.add_event("Sync", FUTURE, "10:00", "10:30")
    update(date=FUTURE, title="Sync", new_duration_minutes=45)
    assert ev["end"]["dateTime"] == "2030-01-17T10:45:00+05:30"


def test_update_event_does_not_conflict_with_itself(cal):
    """Shifting a meeting into its own current slot is not a conflict."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00")
    assert "Event updated" in update(date=FUTURE, title="Sync", new_start_time="10:30")


def test_update_event_rejects_conflict_with_other_event(cal):
    """Rescheduling onto another event is refused and nothing is changed."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00")
    cal.add_event("Lunch", FUTURE, "13:00", "14:00")
    result = update(date=FUTURE, title="Sync", new_start_time="13:30")
    assert "Conflict detected" in result and "Lunch" in result
    assert cal.patched == []


def test_update_event_conflict_check_uses_new_date(cal):
    """Conflicts are checked on the new date, not the old one."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00")
    cal.add_event("Friday thing", FUTURE_2, "10:00", "11:00")
    assert "Conflict detected" in update(date=FUTURE, title="Sync", new_date=FUTURE_2)


def test_update_event_rejects_moving_into_the_past(cal):
    """Moving a meeting to a past date is refused."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00")
    assert "in the past" in update(date=FUTURE, title="Sync", new_date=YESTERDAY)
    assert cal.patched == []


def test_update_event_no_match(cal):
    """A title that matches nothing returns a 'No event matching' message."""
    assert "No event matching 'retro'" in update(date=FUTURE, title="retro", new_start_time="12:00")


def test_update_event_multiple_matches_asks_to_clarify(cal):
    """An ambiguous title lists the matches and changes nothing."""
    cal.add_event("Sync with Priya", FUTURE, "10:00", "10:30")
    cal.add_event("Sync with Rahul", FUTURE, "12:00", "12:30")
    result = update(date=FUTURE, title="sync", new_start_time="16:00")
    assert "Multiple events" in result and "Priya" in result and "Rahul" in result
    assert cal.patched == []


def test_update_event_refuses_all_day_event(cal):
    """All-day events cannot be rescheduled with this tool."""
    cal.add_event("Offsite", FUTURE, all_day=True)
    assert "all-day event" in update(date=FUTURE, title="Offsite", new_start_time="10:00")


def test_update_event_recurring_occurrence_note(cal):
    """Updating a recurring occurrence says only that occurrence changed."""
    cal.add_event("Standup", FUTURE, "09:30", "09:45", recurring_event_id="series1")
    result = update(date=FUTURE, title="Standup", new_start_time="10:00")
    assert "only this occurrence" in result


@pytest.mark.parametrize("duration", [0, -15])
def test_update_event_rejects_non_positive_duration(cal, duration):
    """A zero or negative new duration is rejected and nothing is changed."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00")
    assert "Invalid duration" in update(date=FUTURE, title="Sync", new_duration_minutes=duration)
    assert cal.patched == []


# --------------------------------------------------------------------------- #
# update_event — attendee re-check
# --------------------------------------------------------------------------- #
def test_update_event_rechecks_attendee_availability(cal):
    """Rescheduling checks the meeting's attendees and refuses if one is busy."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00", attendees=["rahul@x.com"])
    cal.set_busy("rahul@x.com", FUTURE, "14:00", "15:00")
    result = update(date=FUTURE, title="Sync", new_start_time="14:00")
    assert "Conflict detected: attendee rahul@x.com" in result
    assert cal.patched == []


def test_update_event_attendee_check_uses_new_date(cal):
    """Attendee availability is checked on the new date."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00", attendees=["rahul@x.com"])
    cal.set_busy("rahul@x.com", FUTURE_2, "10:00", "11:00")
    assert "Conflict detected: attendee" in update(date=FUTURE, title="Sync", new_date=FUTURE_2)


def test_update_event_meeting_does_not_clash_with_itself_for_attendees(cal):
    """An attendee's busy time caused by this same meeting is not a conflict."""
    # Freebusy shows Rahul busy 10-11 *because of this very meeting*.
    cal.add_event("Sync", FUTURE, "10:00", "11:00", attendees=["rahul@x.com"])
    cal.set_busy("rahul@x.com", FUTURE, "10:00", "11:00")
    assert "Event updated" in update(date=FUTURE, title="Sync", new_start_time="10:30")


def test_update_event_self_exclusion_keeps_adjacent_attendee_busy_time(cal):
    """Only this meeting's own slot is ignored; an adjacent busy block still blocks."""
    # Freebusy merges Rahul's 09-10 meeting and this 10-11 one into 09-11.
    # Only the 10-11 part belongs to this meeting; 09-10 must still block.
    cal.add_event("Sync", FUTURE, "10:00", "11:00", attendees=["rahul@x.com"])
    cal.set_busy("rahul@x.com", FUTURE, "09:00", "11:00")
    assert "Conflict detected: attendee" in update(date=FUTURE, title="Sync", new_start_time="09:30")


def test_update_event_skips_self_and_declined_attendees(cal):
    """The organizer and declined attendees are not checked for availability."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00", attendees=[
        {"email": "me@x.com", "self": True},
        {"email": "declined@x.com", "responseStatus": "declined"},
        {"email": "rahul@x.com"},
    ])
    cal.set_busy("me@x.com", FUTURE, "14:00", "15:00")
    cal.set_busy("declined@x.com", FUTURE, "14:00", "15:00")
    cal.set_visible("rahul@x.com")
    assert "Event updated" in update(date=FUTURE, title="Sync", new_start_time="14:00")
    assert cal.freebusy_queries[-1]["items"] == [{"id": "rahul@x.com"}]


def test_update_event_without_attendees_skips_freebusy(cal):
    """A meeting with no attendees makes no freebusy call."""
    cal.add_event("Solo focus time", FUTURE, "10:00", "11:00")
    update(date=FUTURE, title="Solo", new_start_time="14:00")
    assert cal.freebusy_queries == []


# --------------------------------------------------------------------------- #
# delete_event
# --------------------------------------------------------------------------- #
def test_delete_event_removes_unique_match(cal):
    """A unique title match is deleted from the calendar."""
    ev = cal.add_event("Retro", FUTURE)
    result = delete_event.invoke({"date": FUTURE, "title": "retro"})
    assert "has been deleted" in result
    assert cal.deleted == [ev["id"]] and cal.store == []


def test_delete_event_no_match(cal):
    """A title that matches nothing on that date deletes nothing."""
    cal.add_event("Retro", FUTURE)
    assert "No event matching" in delete_event.invoke({"date": FUTURE_2, "title": "Retro"})
    assert cal.deleted == []


def test_delete_event_multiple_matches_deletes_nothing(cal):
    """An ambiguous title deletes nothing."""
    cal.add_event("Sync A", FUTURE, "10:00", "10:30")
    cal.add_event("Sync B", FUTURE, "11:00", "11:30")
    assert "Multiple events" in delete_event.invoke({"date": FUTURE, "title": "sync"})
    assert cal.deleted == []


def test_delete_event_recurring_occurrence_note(cal):
    """Deleting a recurring occurrence says only that occurrence was cancelled."""
    cal.add_event("Standup", FUTURE, "09:30", "09:45", recurring_event_id="series1")
    assert "only this occurrence" in delete_event.invoke({"date": FUTURE, "title": "Standup"})


# --------------------------------------------------------------------------- #
# get_calendar_events
# --------------------------------------------------------------------------- #
def test_get_calendar_events_empty_day(cal):
    """An empty day returns a 'No events found' message."""
    assert get_calendar_events.invoke({"date": FUTURE}) == f"No events found on {FUTURE}."


def test_get_calendar_events_lists_sorted_events(cal):
    """Events are listed in start-time order with IST times."""
    cal.add_event("Lunch", FUTURE, "13:00", "14:00")
    cal.add_event("Standup", FUTURE, "09:30", "09:45")
    lines = get_calendar_events.invoke({"date": FUTURE}).splitlines()
    assert lines == [
        f"Events on {FUTURE}:",
        "  • Standup: 09:30 – 09:45 IST",
        "  • Lunch: 13:00 – 14:00 IST",
    ]


def test_get_calendar_events_all_day_event(cal):
    """All-day events are listed by name without crashing."""
    cal.add_event("Holiday", FUTURE, all_day=True)
    out = get_calendar_events.invoke({"date": FUTURE})
    assert "Holiday" in out


# --------------------------------------------------------------------------- #
# Attendee notifications (sendUpdates)
# --------------------------------------------------------------------------- #
def test_create_event_emails_invites(cal):
    """Creating an event asks Google to email the invitation to attendees."""
    create(attendee_emails=["priya@x.com"])
    assert cal.send_updates == [("insert", "all")]


def test_update_event_emails_attendees_about_the_change(cal):
    """Rescheduling asks Google to email attendees the updated time."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00", attendees=["priya@x.com"])
    cal.set_visible("priya@x.com")
    update(date=FUTURE, title="Sync", new_start_time="14:00")
    assert cal.send_updates == [("patch", "all")]


def test_delete_event_emails_cancellation(cal):
    """Cancelling asks Google to email attendees a cancellation notice."""
    cal.add_event("Sync", FUTURE, "10:00", "11:00", attendees=["priya@x.com"])
    delete_event.invoke({"date": FUTURE, "title": "Sync"})
    assert cal.send_updates == [("delete", "all")]


def test_no_email_is_sent_when_nothing_is_written(cal):
    """Rejected requests (conflict, past date, no match) never reach insert/patch/delete."""
    cal.add_event("Busy", FUTURE, "15:00", "16:00")
    create()                                            # conflict
    create(date=YESTERDAY)                              # past
    delete_event.invoke({"date": FUTURE, "title": "nope"})  # no match
    assert cal.send_updates == []


# --------------------------------------------------------------------------- #
# User in another time zone (London). FakeCalendar.add_event stores IST times,
# so these also check that other zones' events are converted correctly.
# Frozen now = 11:00 IST = 05:30 GMT on TODAY.
# --------------------------------------------------------------------------- #
@pytest.fixture
def london(set_user_tz):
    """Run the test as a user whose Google Calendar is set to Europe/London."""
    set_user_tz(LONDON)


def test_london_user_3pm_is_booked_as_3pm_london_time(cal, london):
    """'15:00' means 15:00 GMT for a London user, and the event carries their zone."""
    result = create(start_time="15:00")
    body = cal.inserted[0]
    assert body["start"] == {"dateTime": "2030-01-17T15:00:00+00:00", "timeZone": "Europe/London"}
    assert body["end"] == {"dateTime": "2030-01-17T16:00:00+00:00", "timeZone": "Europe/London"}
    assert "at 15:00 GMT" in result


def test_london_summer_booking_uses_bst(cal, london):
    """In summer the same request is booked at +01:00 and labelled BST."""
    result = create(date="2030-07-18", start_time="15:00")
    assert cal.inserted[0]["start"]["dateTime"] == "2030-07-18T15:00:00+01:00"
    assert "at 15:00 BST" in result


def test_london_past_date_guard_uses_london_now(cal, london):
    """At 05:30 GMT, 06:00 today is still in the future for London (it would be past in IST)."""
    assert "created" in create(date=TODAY, start_time="06:00")
    result = create(date=TODAY, start_time="05:00", title="Too early")
    assert "in the past" in result and "05:30 GMT" in result


def test_london_conflict_with_event_created_in_ist(cal, london):
    """An event at 20:30–21:30 IST is 15:00–16:00 GMT, so it clashes with a 15:00 London booking."""
    cal.add_event("India call", FUTURE, "20:30", "21:30")
    result = create(start_time="15:00")
    assert "Conflict detected" in result and "from 15:00 to 16:00 GMT" in result


def test_london_duration_is_correct_when_clocks_go_back(cal, london):
    """A 2-hour meeting at 00:30 on 27 Oct 2030 ends at 01:30 GMT: 2 real hours."""
    create(date="2030-10-27", start_time="00:30", duration_minutes=120)
    assert cal.inserted[0]["start"]["dateTime"] == "2030-10-27T00:30:00+01:00"
    assert cal.inserted[0]["end"]["dateTime"] == "2030-10-27T01:30:00+00:00"


@pytest.mark.parametrize(
    "until, expected",
    [("2030-01-31", "UNTIL=20300131T235959Z"),     # GMT: end of day is 23:59:59 UTC
     ("2030-07-31", "UNTIL=20300731T225959Z")],    # BST: end of day is 22:59:59 UTC
)
def test_london_rrule_until_is_end_of_day_london_time(london, until, expected):
    """'Until' means the end of that day in London, converted to UTC."""
    assert _build_rrule("DAILY", None, until).endswith(expected)


def test_london_update_keeps_duration_and_uses_london_time(cal, london):
    """Rescheduling an IST-created event moves it in London time and keeps its length."""
    ev = cal.add_event("Sync", FUTURE, "20:30", "21:30")       # 15:00–16:00 GMT
    result = update(date=FUTURE, title="Sync", new_start_time="17:00")
    assert ev["start"] == {"dateTime": "2030-01-17T17:00:00+00:00", "timeZone": "Europe/London"}
    assert ev["end"]["dateTime"] == "2030-01-17T18:00:00+00:00"
    assert "at 17:00 GMT for 60 min" in result


def test_london_event_list_shows_london_times(cal, london):
    """Events are listed in the user's zone with its label."""
    cal.add_event("India call", FUTURE, "20:30", "21:30")
    assert "  • India call: 15:00 – 16:00 GMT" in get_calendar_events.invoke({"date": FUTURE})


def test_london_day_boundary_follows_the_users_zone(cal, london):
    """02:00 IST on the 17th is 20:30 GMT on the 16th, so a London user sees it on the 16th."""
    cal.add_event("Early IST call", FUTURE, "02:00", "03:00")
    assert get_calendar_events.invoke({"date": FUTURE}) == f"No events found on {FUTURE}."
    assert "Early IST call: 20:30 – 21:30 GMT" in get_calendar_events.invoke({"date": "2030-01-16"})
