"""Unit tests for the deterministic helpers in backend/integrations/google_calendar.py."""

import datetime

import pytest

from googleapiclient.errors import HttpError

import backend.integrations.google_calendar as calendar_client
from backend.integrations.google_calendar import (
    DEFAULT_TZ,
    _add_minutes,
    _blocking_interval,
    _day_window,
    _fetch_events_on_date,
    _find_attendee_conflict,
    _find_conflict,
    _find_events_by_title,
    _get_freebusy,
    _minutes_between,
    _overlaps,
    _parse_dt,
    _subtract_interval,
    _to_local,
    _tz_label,
    load_user_timezone,
    user_tz,
)
from tests.support.clock import FUTURE, IST, LONDON


def at(time: str, date: str = FUTURE) -> datetime.datetime:
    """Shorthand for a datetime in the user's zone (IST by default), e.g. ``at("10:30")``.

    Args:
        time: ``HH:MM`` in 24-hour local time.
        date: ``YYYY-MM-DD``; defaults to ``FUTURE``.

    Returns:
        datetime.datetime: Aware datetime in the current user time zone.
    """
    return _parse_dt(date, time)


# --------------------------------------------------------------------------- #
# load_user_timezone / user_tz
# --------------------------------------------------------------------------- #
def test_load_user_timezone_reads_google_calendar_settings(cal, set_user_tz):
    """The zone comes from settings().get('timezone') and becomes the active zone."""
    set_user_tz(None)
    cal.timezone = "Europe/London"
    assert load_user_timezone(cal) == LONDON
    assert user_tz() == LONDON
    assert cal.settings_calls == 1


def test_load_user_timezone_is_cached_after_first_read(cal, set_user_tz):
    """A second call makes no API request."""
    set_user_tz(None)
    load_user_timezone(cal)
    load_user_timezone(cal)
    assert cal.settings_calls == 1


def test_load_user_timezone_falls_back_without_caching_on_api_error(set_user_tz, capsys):
    """If Google can't be reached, IST is used for now and the next call tries again."""
    import httplib2
    import types

    set_user_tz(None)

    def failing_get(setting):
        """Raise like the real client does on a 500."""
        raise HttpError(httplib2.Response({"status": 500}), b"boom")

    broken = types.SimpleNamespace(settings=lambda: types.SimpleNamespace(get=failing_get))
    assert load_user_timezone(broken) == DEFAULT_TZ
    assert calendar_client._user_tz is None          # not cached
    assert "Couldn't read your time zone" in capsys.readouterr().out


def test_load_user_timezone_falls_back_on_unknown_zone_name(cal, set_user_tz):
    """An unrecognised zone name falls back to the default instead of crashing."""
    set_user_tz(None)
    cal.timezone = "Mars/Olympus_Mons"
    assert load_user_timezone(cal) == DEFAULT_TZ
    assert calendar_client._user_tz is None


def test_user_tz_defaults_to_ist_before_loading(set_user_tz):
    """Before the zone is loaded, conversions use the default (IST)."""
    set_user_tz(None)
    assert user_tz() == DEFAULT_TZ == IST


@pytest.mark.parametrize(
    "tz, date, label",
    [(IST, "2030-01-17", "IST"), (LONDON, "2030-01-17", "GMT"), (LONDON, "2030-07-18", "BST")],
)
def test_tz_label_uses_the_zone_abbreviation_for_that_date(tz, date, label):
    """Labels follow the zone and daylight-saving time (GMT in winter, BST in summer)."""
    dt = datetime.datetime.fromisoformat(f"{date}T12:00").replace(tzinfo=tz)
    assert _tz_label(dt) == label


def test_add_minutes_is_correct_across_clocks_going_back():
    """A 2-hour London meeting at 00:30 on 27 Oct 2030 ends at 01:30 GMT (2 real hours), not 02:30."""
    start = datetime.datetime(2030, 10, 27, 0, 30, tzinfo=LONDON)   # BST
    end = _add_minutes(start, 120)
    assert end.isoformat() == "2030-10-27T01:30:00+00:00"
    assert _minutes_between(start, end) == 120


def test_day_window_on_daylight_saving_day_is_23_hours(set_user_tz):
    """The London day when clocks go forward (31 Mar 2030) is 23 real hours long."""
    set_user_tz(LONDON)
    start, end = _day_window("2030-03-31")
    assert (start.isoformat(), end.isoformat()) == ("2030-03-31T00:00:00+00:00", "2030-04-01T00:00:00+01:00")
    assert _minutes_between(start, end) == 23 * 60


# --------------------------------------------------------------------------- #
# _parse_dt / _to_local
# --------------------------------------------------------------------------- #
def test_parse_dt_returns_ist_aware_datetime():
    """_parse_dt combines date and time into a datetime with the +05:30 IST offset."""
    dt = _parse_dt("2030-01-17", "14:30")
    assert (dt.year, dt.month, dt.day, dt.hour, dt.minute) == (2030, 1, 17, 14, 30)
    assert dt.utcoffset() == datetime.timedelta(hours=5, minutes=30)


@pytest.mark.parametrize("date, time", [("17-01-2030", "10:00"), ("2030-01-17", "3pm"), ("2030-02-30", "10:00")])
def test_parse_dt_rejects_bad_formats(date, time):
    """_parse_dt raises ValueError for wrong formats and impossible dates."""
    with pytest.raises(ValueError):
        _parse_dt(date, time)


def test_parse_dt_uses_the_users_zone(set_user_tz):
    """For a London user, 14:30 means 14:30 GMT (+00:00), not IST."""
    set_user_tz(LONDON)
    assert _parse_dt("2030-01-17", "14:30").isoformat() == "2030-01-17T14:30:00+00:00"
    assert _parse_dt("2030-07-18", "14:30").isoformat() == "2030-07-18T14:30:00+01:00"


def test_to_local_attaches_zone_to_naive_datetime():
    """A naive datetime gets the user's zone attached without shifting the clock time."""
    naive = datetime.datetime(2030, 1, 17)
    assert _to_local(naive).tzinfo == IST
    assert _to_local(naive).hour == 0


def test_to_local_converts_aware_datetime():
    """An aware datetime is converted to the user's zone and still represents the same instant."""
    utc_noon = datetime.datetime(2030, 1, 17, 12, 0, tzinfo=datetime.timezone.utc)
    converted = _to_local(utc_noon)
    assert (converted.hour, converted.minute) == (17, 30)
    assert converted == utc_noon  # same instant


def test_to_local_converts_to_london_when_that_is_the_users_zone(set_user_tz):
    """The same UTC instant shows as 12:00 for a London user in winter."""
    set_user_tz(LONDON)
    utc_noon = datetime.datetime(2030, 1, 17, 12, 0, tzinfo=datetime.timezone.utc)
    assert _to_local(utc_noon).hour == 12


# --------------------------------------------------------------------------- #
# _overlaps  —  new_start < ev_end and new_end > ev_start
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "new, existing, expected",
    [
        (("10:00", "11:00"), ("10:00", "11:00"), True),   # identical
        (("10:30", "11:30"), ("10:00", "11:00"), True),   # partial overlap at end
        (("09:30", "10:30"), ("10:00", "11:00"), True),   # partial overlap at start
        (("10:15", "10:45"), ("10:00", "11:00"), True),   # new inside existing
        (("09:00", "12:00"), ("10:00", "11:00"), True),   # new contains existing
        (("11:00", "12:00"), ("10:00", "11:00"), False),  # back-to-back after
        (("09:00", "10:00"), ("10:00", "11:00"), False),  # back-to-back before
        (("13:00", "14:00"), ("10:00", "11:00"), False),  # disjoint
    ],
)
def test_overlaps(new, existing, expected):
    """_overlaps detects every kind of overlap but treats back-to-back meetings as free."""
    assert _overlaps(at(new[0]), at(new[1]), at(existing[0]), at(existing[1])) is expected


def test_overlaps_is_symmetric():
    """Swapping the two intervals does not change the result of _overlaps."""
    a, b = (at("10:00"), at("11:00")), (at("10:30"), at("12:00"))
    assert _overlaps(*a, *b) == _overlaps(*b, *a)


# --------------------------------------------------------------------------- #
# _blocking_interval  —  the single "is this busy?" rule
# --------------------------------------------------------------------------- #
def _timed(start="10:00", end="11:00", **extra):
    """Build a timed Google event dict on ``FUTURE``.

    Args:
        start: Start time ``HH:MM`` IST.
        end: End time ``HH:MM`` IST.
        **extra: Extra event fields, e.g. ``transparency="transparent"``.

    Returns:
        dict: ``{"start": {"dateTime": ...}, "end": {"dateTime": ...}, **extra}``.
    """
    return {
        "start": {"dateTime": at(start).isoformat()},
        "end": {"dateTime": at(end).isoformat()},
        **extra,
    }


def _all_day(**extra):
    """Build an all-day Google event dict covering ``FUTURE`` (2030-01-17).

    Args:
        **extra: Extra event fields, e.g. ``eventType="outOfOffice"``.

    Returns:
        dict: ``{"start": {"date": ...}, "end": {"date": next day}, **extra}``.
    """
    return {"start": {"date": "2030-01-17"}, "end": {"date": "2030-01-18"}, **extra}


def test_blocking_interval_timed_event():
    """A normal timed event blocks exactly its start-to-end time."""
    assert _blocking_interval(_timed()) == (at("10:00"), at("11:00"))


def test_blocking_interval_explicit_opaque_blocks():
    """An event explicitly marked 'busy' (opaque) blocks its time."""
    assert _blocking_interval(_timed(transparency="opaque")) == (at("10:00"), at("11:00"))


def test_blocking_interval_show_as_free_never_blocks():
    """An event marked 'show as free' (transparent) never blocks, even out-of-office."""
    assert _blocking_interval(_timed(transparency="transparent")) is None
    assert _blocking_interval(_all_day(eventType="outOfOffice", transparency="transparent")) is None


@pytest.mark.parametrize(
    "my_status, blocks",
    [("declined", False), ("accepted", True), ("tentative", True), ("needsAction", True)],
)
def test_blocking_interval_respects_my_response(my_status, blocks):
    """An invite blocks time unless *I* declined it (not yet answered still blocks)."""
    ev = _timed(attendees=[{"email": "me@x.com", "self": True, "responseStatus": my_status},
                           {"email": "boss@x.com", "responseStatus": "accepted"}])
    assert (_blocking_interval(ev) is not None) is blocks


def test_blocking_interval_someone_else_declining_still_blocks():
    """Another attendee declining doesn't free my time."""
    ev = _timed(attendees=[{"email": "me@x.com", "self": True, "responseStatus": "accepted"},
                           {"email": "rahul@x.com", "responseStatus": "declined"}])
    assert _blocking_interval(ev) == (at("10:00"), at("11:00"))


def test_blocking_interval_ordinary_all_day_does_not_block():
    """An ordinary all-day event (e.g. a birthday) does not block time."""
    assert _blocking_interval(_all_day()) is None


def test_blocking_interval_out_of_office_all_day_blocks_whole_day():
    """An all-day out-of-office event blocks the whole day, midnight to midnight IST."""
    assert _blocking_interval(_all_day(eventType="outOfOffice")) == (
        at("00:00"), at("00:00", "2030-01-18"),
    )


def test_blocking_interval_timed_out_of_office_uses_its_times():
    """A timed out-of-office event blocks only its own hours."""
    assert _blocking_interval(_timed("14:00", "18:00", eventType="outOfOffice")) == (at("14:00"), at("18:00"))


def test_blocking_interval_unparseable_event_is_skipped():
    """Events with missing or invalid times are ignored instead of raising."""
    assert _blocking_interval({"start": {"dateTime": "garbage"}, "end": {"dateTime": "garbage"}}) is None
    assert _blocking_interval({"start": {}, "end": {}, "eventType": "outOfOffice"}) is None


def test_blocking_interval_converts_other_timezones_to_ist():
    """Event times in UTC are converted to IST."""
    ev = {"start": {"dateTime": "2030-01-17T04:30:00Z"}, "end": {"dateTime": "2030-01-17T05:30:00Z"}}
    assert _blocking_interval(ev) == (at("10:00"), at("11:00"))


# --------------------------------------------------------------------------- #
# _subtract_interval
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "busy, cut, expected",
    [
        ([("09:00", "12:00")], ("10:00", "11:00"), [("09:00", "10:00"), ("11:00", "12:00")]),  # split
        ([("10:00", "11:00")], ("10:00", "11:00"), []),                                         # exact
        ([("09:00", "11:00")], ("10:00", "11:00"), [("09:00", "10:00")]),                       # trim end
        ([("10:00", "12:00")], ("10:00", "11:00"), [("11:00", "12:00")]),                       # trim start
        ([("10:15", "10:45")], ("10:00", "11:00"), []),                                         # swallowed
        ([("08:00", "09:00"), ("11:00", "12:00")], ("10:00", "11:00"),
         [("08:00", "09:00"), ("11:00", "12:00")]),                                             # untouched
    ],
)
def test_subtract_interval(busy, cut, expected):
    """Removing a time range trims, splits, drops or keeps busy intervals correctly."""
    to_dt = lambda pairs: [(at(s), at(e)) for s, e in pairs]
    assert _subtract_interval(to_dt(busy), at(cut[0]), at(cut[1])) == to_dt(expected)


# --------------------------------------------------------------------------- #
# _find_attendee_conflict
# --------------------------------------------------------------------------- #
def test_attendee_conflict_no_emails_makes_no_api_call(cal):
    """With no attendees, no freebusy query is made and there is no conflict."""
    assert _find_attendee_conflict(cal, FUTURE, at("10:00"), at("11:00"), []) is None
    assert _find_attendee_conflict(cal, FUTURE, at("10:00"), at("11:00"), None) is None
    assert cal.freebusy_queries == []


def test_attendee_conflict_reports_busy_attendee(cal):
    """A busy attendee is reported by email with their busy time."""
    cal.set_visible("free@x.com")
    cal.set_busy("busy@x.com", FUTURE, "10:30", "11:30")
    msg = _find_attendee_conflict(cal, FUTURE, at("10:00"), at("11:00"), ["free@x.com", "busy@x.com"])
    assert "busy@x.com" in msg and "10:30" in msg


def test_attendee_conflict_ignore_interval(cal):
    """Busy time inside ignore_interval (the meeting's own slot) does not count as a conflict."""
    cal.set_busy("a@x.com", FUTURE, "10:00", "11:00")
    assert _find_attendee_conflict(
        cal, FUTURE, at("10:30"), at("11:30"), ["a@x.com"], ignore_interval=(at("10:00"), at("11:00"))
    ) is None


# --------------------------------------------------------------------------- #
# _fetch_events_on_date
# --------------------------------------------------------------------------- #
def test_fetch_events_on_date_queries_full_ist_day(cal):
    """The events query covers midnight to midnight IST of the given date."""
    _fetch_events_on_date(cal, FUTURE)
    call = cal.list_calls[-1]
    assert call["timeMin"] == "2030-01-17T00:00:00+05:30"
    assert call["timeMax"] == "2030-01-18T00:00:00+05:30"


def test_fetch_events_on_date_only_returns_that_day(cal):
    """Only events on the requested date are returned."""
    cal.add_event("Thursday", FUTURE)
    cal.add_event("Friday", "2030-01-18")
    assert [e["summary"] for e in _fetch_events_on_date(cal, FUTURE)] == ["Thursday"]


# --------------------------------------------------------------------------- #
# _find_conflict
# --------------------------------------------------------------------------- #
def test_find_conflict_none_on_empty_day(cal):
    """An empty day has no conflicts."""
    assert _find_conflict(cal, FUTURE, at("10:00"), at("11:00")) is None


def test_find_conflict_reports_overlapping_event(cal):
    """An overlapping event is reported with its title and time range."""
    cal.add_event("Standup", FUTURE, "10:00", "10:30")
    msg = _find_conflict(cal, FUTURE, at("10:15"), at("11:00"))
    assert "Conflict detected" in msg
    assert "Standup" in msg and "10:00" in msg and "10:30" in msg


def test_find_conflict_allows_back_to_back(cal):
    """A meeting that starts exactly when another ends is not a conflict."""
    cal.add_event("Standup", FUTURE, "10:00", "10:30")
    assert _find_conflict(cal, FUTURE, at("10:30"), at("11:00")) is None


def test_find_conflict_excludes_given_event_id(cal):
    """The event being rescheduled does not conflict with its own current slot."""
    ev = cal.add_event("Sync", FUTURE, "10:00", "11:00")
    assert _find_conflict(cal, FUTURE, at("10:15"), at("11:15"), exclude_event_id=ev["id"]) is None


def test_find_conflict_still_checks_other_events_when_excluding(cal):
    """Excluding one event still detects conflicts with other events."""
    ev = cal.add_event("Sync", FUTURE, "10:00", "11:00")
    cal.add_event("Lunch", FUTURE, "11:00", "12:00")
    msg = _find_conflict(cal, FUTURE, at("10:30"), at("11:30"), exclude_event_id=ev["id"])
    assert "Lunch" in msg


# --------------------------------------------------------------------------- #
# _find_events_by_title
# --------------------------------------------------------------------------- #
def test_find_events_by_title_is_case_insensitive_substring(cal):
    """Title matching is a case-insensitive substring search."""
    cal.add_event("Weekly Sync with Priya", FUTURE)
    cal.add_event("Lunch", FUTURE, "13:00", "14:00")
    found = _find_events_by_title(cal, FUTURE, "sync")
    assert [e["summary"] for e in found] == ["Weekly Sync with Priya"]


def test_find_events_by_title_handles_missing_summary(cal):
    """Events without a title are skipped instead of raising KeyError."""
    ev = cal.add_event("placeholder", FUTURE)
    del ev["summary"]
    assert _find_events_by_title(cal, FUTURE, "sync") == []


# --------------------------------------------------------------------------- #
# _get_freebusy
# --------------------------------------------------------------------------- #
def test_get_freebusy_returns_busy_intervals_in_ist(cal):
    """Freebusy results are returned as IST-aware (start, end) tuples per email."""
    cal.set_busy("a@x.com", FUTURE, "14:00", "15:00")
    result = _get_freebusy(cal, FUTURE, ["a@x.com"])
    assert result == {"a@x.com": [(at("14:00"), at("15:00"))]}
    assert result["a@x.com"][0][0].tzinfo == IST


def test_get_freebusy_skips_unreachable_calendars(cal):
    """Calendars that aren't shared are left out of the result, not treated as free."""
    cal.set_visible("a@x.com")
    result = _get_freebusy(cal, FUTURE, ["a@x.com", "hidden@x.com"])
    assert result == {"a@x.com": []}


def test_get_freebusy_sends_all_emails_in_one_query(cal):
    """All attendee emails are checked in a single freebusy API call."""
    _get_freebusy(cal, FUTURE, ["a@x.com", "b@x.com"])
    assert len(cal.freebusy_queries) == 1
    assert cal.freebusy_queries[0]["items"] == [{"id": "a@x.com"}, {"id": "b@x.com"}]
