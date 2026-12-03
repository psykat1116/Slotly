"""LangChain tools for creating, rescheduling, cancelling, and listing events.

Each tool uses ``@tool(parse_docstring=True)``: the docstring's summary
(the text before ``Args:``) becomes the tool description sent to the LLM,
and each ``Args:`` entry becomes that parameter's description in the JSON
schema. ``Returns:`` is not sent. Edit these docstrings carefully, because the
wording changes how the agent uses the tool. Every parameter must be
documented under ``Args:`` in Google style, or the import fails.

Attributes:
    _REPEAT_FREQUENCIES: Recurrence frequencies accepted by :func:`create_event`.
    _SEND_UPDATES: ``sendUpdates`` value passed on every insert, patch and
        delete, so Google emails attendees about new, moved and cancelled
        meetings.
"""

import datetime

from langchain_core.tools import tool

from backend.integrations.google_calendar import (
    DateStr,
    TimeStr,
    get_calendar_service,
    load_user_timezone,
    user_tz,
    _add_minutes,
    _minutes_between,
    _parse_dt,
    _to_local,
    _tz_label,
    _fetch_events_on_date,
    _find_conflict,
    _find_attendee_conflict,
    _find_events_by_title,
)

_REPEAT_FREQUENCIES = {"DAILY", "WEEKLY", "MONTHLY"}

# Ask Google to email attendees about invites, reschedules and cancellations.
# Without it the API sends no emails, so attendees are never told when a
# meeting is created, moved or cancelled.
_SEND_UPDATES = "all"


def _build_rrule(repeat_frequency: str, repeat_count: int, repeat_until: str) -> str:
    """Build an RFC 5545 ``RRULE`` string for Google Calendar's ``recurrence`` field.

    Args:
        repeat_frequency: ``"DAILY"``, ``"WEEKLY"`` or ``"MONTHLY"`` (any
            case). The caller must already have validated it.
        repeat_count: Total number of occurrences, including the first.
            Takes priority over ``repeat_until`` if both are given.
        repeat_until: Last date of the series, ``YYYY-MM-DD``, inclusive,
            in the user's time zone.

    Returns:
        str: The rule, e.g. (for a user in IST)

        - ``("WEEKLY", 4, None)``  → ``"RRULE:FREQ=WEEKLY;COUNT=4"``
        - ``("DAILY", None, "2026-12-31")`` →
          ``"RRULE:FREQ=DAILY;UNTIL=20261231T182959Z"``
        - ``("MONTHLY", None, None)`` → ``"RRULE:FREQ=MONTHLY"`` (repeats forever)

    Raises:
        ValueError: If ``repeat_until`` is not in ``YYYY-MM-DD`` format.

    Note:
        RFC 5545 requires ``UNTIL`` to be in UTC (the trailing ``Z``) when the
        event start has a time zone. "Until 31 Dec" means up to 23:59:59 on
        31 Dec *in the user's zone*: ``18:29:59Z`` for IST, ``23:59:59Z`` for
        London in winter. Getting this wrong adds or drops an occurrence for
        meetings near midnight.
    """
    rule = f"RRULE:FREQ={repeat_frequency.upper()}"
    if repeat_count:
        rule += f";COUNT={repeat_count}"
    elif repeat_until:
        until_local = datetime.datetime.strptime(repeat_until, "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=user_tz()
        )
        until_utc = until_local.astimezone(datetime.timezone.utc)
        rule += f";UNTIL={until_utc.strftime('%Y%m%dT%H%M%SZ')}"
    return rule


@tool(parse_docstring=True)
def create_event(
    title: str,
    date: DateStr,
    start_time: TimeStr,
    duration_minutes: int,
    attendee_emails: list[str] = None,
    repeat_frequency: str = None,
    repeat_count: int = None,
    repeat_until: DateStr | None = None,
) -> str:
    """
    Creates a meeting in Google Calendar after validating date/time and checking
    for conflicts on the organizer's calendar and, if given, every attendee's
    calendar (where visible via freebusy).

    Args:
        title: Meeting title / subject.
        date: Date of the FIRST occurrence, in YYYY-MM-DD format.
        start_time: Start time in HH:MM (24-hour) format.
        duration_minutes: Duration of the meeting in minutes.
        attendee_emails: Optional list of attendee email addresses to invite.
        repeat_frequency: Optional recurrence frequency — "DAILY", "WEEKLY", or
            "MONTHLY". Leave unset for a one-off event.
        repeat_count: Number of occurrences (including the first), e.g. 4 for
            "the next 4 weeks". Requires repeat_frequency; mutually exclusive
            with repeat_until.
        repeat_until: Last date (YYYY-MM-DD, inclusive) the recurrence should
            run through. Requires repeat_frequency; mutually exclusive with
            repeat_count.

    Returns:
        A confirmation message with the event link, or an error message if the
        slot is in the past or conflicts with an existing event (organizer's
        or an attendee's). Conflict checks only cover the first occurrence —
        later occurrences of a recurring series are not individually checked.
    """
    service = get_calendar_service()
    tz = load_user_timezone(service)

    if duration_minutes <= 0:
        return f"Invalid duration: {duration_minutes} min. Duration must be a positive number of minutes."
    if repeat_frequency and repeat_frequency.upper() not in _REPEAT_FREQUENCIES:
        return (
            f"Unsupported repeat_frequency '{repeat_frequency}'. "
            "Use DAILY, WEEKLY, or MONTHLY."
        )
    if repeat_count and repeat_until:
        return "Specify only one of repeat_count or repeat_until, not both."
    if (repeat_count or repeat_until) and not repeat_frequency:
        return "repeat_frequency is required when repeat_count or repeat_until is given."
    if repeat_count is not None and repeat_count < 1:
        return f"Invalid repeat_count: {repeat_count}. It must be at least 1."
    if repeat_until and repeat_until < date:
        return f"repeat_until ({repeat_until}) is before the first occurrence ({date})."

    new_start = _parse_dt(date, start_time)
    new_end = _add_minutes(new_start, duration_minutes)
    now = datetime.datetime.now(tz=tz)

    if new_start < now:
        return (
            f"Cannot create event: {date} {start_time} {_tz_label(new_start)} is in the past "
            f"(current time: {now.strftime('%Y-%m-%d %H:%M')} {_tz_label(now)}). "
            "Please choose a future date and time."
        )

    conflict = _find_conflict(service, date, new_start, new_end)
    if conflict:
        return conflict

    conflict = _find_attendee_conflict(service, date, new_start, new_end, attendee_emails)
    if conflict:
        return conflict

    body = {
        "summary": title,
        "start": {
            "dateTime": new_start.isoformat(),
            "timeZone": tz.key,
        },
        "end": {
            "dateTime": new_end.isoformat(),
            "timeZone": tz.key,
        },
    }
    if attendee_emails:
        body["attendees"] = [{"email": email} for email in attendee_emails]
    if repeat_frequency:
        body["recurrence"] = [_build_rrule(repeat_frequency, repeat_count, repeat_until)]

    created = service.events().insert(calendarId="primary", body=body, sendUpdates=_SEND_UPDATES).execute()
    link = created.get("htmlLink")
    attendee_note = f" with {', '.join(attendee_emails)}" if attendee_emails else ""

    recurrence_note = ""
    if repeat_frequency:
        recurrence_note = f", repeating {repeat_frequency.lower()}"
        if repeat_count:
            recurrence_note += f" for {repeat_count} occurrences"
        elif repeat_until:
            recurrence_note += f" until {repeat_until}"
        recurrence_note += " (only the first occurrence was checked for conflicts)"

    return (
        f"Event '{title}' created on {date} at {start_time} {_tz_label(new_start)} for {duration_minutes} min"
        f"{attendee_note}{recurrence_note}. Link: {link}"
    )


@tool(parse_docstring=True)
def update_event(
    date: DateStr,
    title: str,
    new_date: DateStr | None = None,
    new_start_time: TimeStr | None = None,
    new_duration_minutes: int = None,
    new_title: str = None,
) -> str:
    """
    Finds an existing event on `date` whose title matches `title` and updates
    it — reschedule (date/time/duration) and/or rename. Validates the new
    time against the past-date guard and checks for conflicts on the user's
    calendar and every invited attendee's calendar (via freebusy) before saving.
    If the matched event is one occurrence of a recurring series, only that
    single occurrence is changed — the rest of the series is untouched.

    Args:
        date: Date the event is currently on, in YYYY-MM-DD format.
        title: Text to match against the event's current title (case-insensitive substring).
        new_date: New date in YYYY-MM-DD format, if rescheduling to a different day.
        new_start_time: New start time in HH:MM (24h), if changing the time.
        new_duration_minutes: New duration in minutes, if changing the length.
        new_title: New title, if renaming.

    Returns:
        A confirmation message, or an error if no/multiple matching events are
        found, the new time is in the past, or it conflicts with another event.
    """
    service = get_calendar_service()
    tz = load_user_timezone(service)

    if new_duration_minutes is not None and new_duration_minutes <= 0:
        return f"Invalid duration: {new_duration_minutes} min. Duration must be a positive number of minutes."

    matches = _find_events_by_title(service, date, title)
    if not matches:
        return f"No event matching '{title}' found on {date}."
    if len(matches) > 1:
        names = ", ".join(f"'{m.get('summary', 'Unnamed event')}'" for m in matches)
        return f"Multiple events on {date} match '{title}': {names}. Please be more specific."

    ev = matches[0]
    ev_start_raw = ev["start"].get("dateTime")
    ev_end_raw = ev["end"].get("dateTime")
    if not ev_start_raw or not ev_end_raw:
        return f"Event '{title}' on {date} is an all-day event and cannot be rescheduled by this tool."

    current_start = _to_local(datetime.datetime.fromisoformat(ev_start_raw))
    current_end = _to_local(datetime.datetime.fromisoformat(ev_end_raw))
    current_duration = _minutes_between(current_start, current_end)

    target_date = new_date or date
    target_time = new_start_time or current_start.strftime("%H:%M")
    target_duration = new_duration_minutes if new_duration_minutes is not None else current_duration

    new_start = _parse_dt(target_date, target_time)
    new_end = _add_minutes(new_start, target_duration)
    now = datetime.datetime.now(tz=tz)

    if new_start < now:
        return (
            f"Cannot reschedule event: {target_date} {target_time} {_tz_label(new_start)} is in the past "
            f"(current time: {now.strftime('%Y-%m-%d %H:%M')} {_tz_label(now)}). "
            "Please choose a future date and time."
        )

    conflict = _find_conflict(service, target_date, new_start, new_end, exclude_event_id=ev["id"])
    if conflict:
        return conflict

    # Re-check invitees. Skip the organizer's own entry ("self") and anyone who
    # declined. Ignore the meeting's current slot, because freebusy shows
    # attendees as busy then *because of this meeting*.
    attendee_emails = [
        a["email"]
        for a in ev.get("attendees", [])
        if a.get("email") and not a.get("self") and a.get("responseStatus") != "declined"
    ]
    conflict = _find_attendee_conflict(
        service, target_date, new_start, new_end, attendee_emails,
        ignore_interval=(current_start, current_end),
    )
    if conflict:
        return conflict

    body = {
        "summary": new_title or ev.get("summary", title),
        "start": {"dateTime": new_start.isoformat(), "timeZone": tz.key},
        "end": {"dateTime": new_end.isoformat(), "timeZone": tz.key},
    }
    updated = (
        service.events()
        .patch(calendarId="primary", eventId=ev["id"], body=body, sendUpdates=_SEND_UPDATES)
        .execute()
    )
    link = updated.get("htmlLink")
    series_note = " (only this occurrence of the recurring series was changed)" if ev.get("recurringEventId") else ""
    return (
        f"Event updated: '{body['summary']}' now on {target_date} at {target_time} {_tz_label(new_start)} "
        f"for {target_duration} min{series_note}. Link: {link}"
    )


@tool(parse_docstring=True)
def delete_event(date: DateStr, title: str) -> str:
    """
    Finds an existing event on `date` whose title matches `title` and deletes it.
    If the matched event is one occurrence of a recurring series, only that
    single occurrence is cancelled — the rest of the series is untouched.

    Args:
        date: Date the event is on, in YYYY-MM-DD format.
        title: Text to match against the event's title (case-insensitive substring).

    Returns:
        A confirmation message, or an error if no/multiple matching events are found.
    """
    service = get_calendar_service()
    load_user_timezone(service)

    matches = _find_events_by_title(service, date, title)
    if not matches:
        return f"No event matching '{title}' found on {date}."
    if len(matches) > 1:
        names = ", ".join(f"'{m.get('summary', 'Unnamed event')}'" for m in matches)
        return f"Multiple events on {date} match '{title}': {names}. Please be more specific."

    ev = matches[0]
    service.events().delete(calendarId="primary", eventId=ev["id"], sendUpdates=_SEND_UPDATES).execute()
    series_note = " (only this occurrence of the recurring series was cancelled)" if ev.get("recurringEventId") else ""
    return f"Event '{ev.get('summary', title)}' on {date} has been deleted{series_note}."


@tool(parse_docstring=True)
def get_calendar_events(date: DateStr) -> str:
    """
    Fetches all events on a specific date from Google Calendar.

    Args:
        date: Date in YYYY-MM-DD format.

    Returns:
        A human-readable list of events (name, start time, end time) or a
        message if no events exist.
    """
    service = get_calendar_service()
    load_user_timezone(service)
    events = _fetch_events_on_date(service, date)

    if not events:
        return f"No events found on {date}."

    lines = [f"Events on {date}:"]
    for ev in events:
        name = ev.get("summary", "Unnamed event")
        start_raw = ev["start"].get("dateTime")
        end_raw = ev["end"].get("dateTime")
        if not start_raw or not end_raw:
            lines.append(f"  • {name} (all day)")
            continue
        try:
            start = _to_local(datetime.datetime.fromisoformat(start_raw))
            end = _to_local(datetime.datetime.fromisoformat(end_raw))
            lines.append(f"  • {name}: {start.strftime('%H:%M')} – {end.strftime('%H:%M')} {_tz_label(start)}")
        except ValueError:
            lines.append(f"  • {name} (time unavailable)")

    return "\n".join(lines)
