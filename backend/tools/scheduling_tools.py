"""LangChain tools for finding availability and analysing booking habits.

Each tool uses ``@tool(parse_docstring=True)``: the docstring's summary
(the text before ``Args:``) becomes the tool description sent to the LLM,
and each ``Args:`` entry becomes that parameter's description in the JSON
schema. ``Returns:`` is not sent. Edit these docstrings carefully, because the
wording changes how the agent uses the tool. Every parameter must be
documented under ``Args:`` in Google style, or the import fails.
"""

import datetime

from langchain_core.tools import tool

from backend.integrations.google_calendar import (
    DateStr,
    get_calendar_service,
    load_user_timezone,
    _minutes_between,
    _to_local,
    _tz_label,
    _blocking_interval,
    _declined_by_user,
    _fetch_events_on_date,
    _get_freebusy,
)

_SLOT_STEP_MINUTES = 30

# Pattern analysis reads events page by page: 250 per page (Google's default)
# and at most 10 pages, i.e. 2,500 events in 30 days, far beyond normal use.
_PATTERN_PAGE_SIZE = 250
_MAX_PATTERN_PAGES = 10

_WORKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]


def _next_slot_boundary(now: datetime.datetime) -> datetime.datetime:
    """Round a time up to the next slot boundary (:00 or :30).

    Used so that, for today, free slots start no earlier than the current
    time and stay aligned to the half-hour grid.

    Args:
        now: The time to round (timezone-aware or naive; tzinfo is kept).

    Returns:
        datetime.datetime: ``now`` unchanged if it is already exactly on a
        boundary; otherwise the next boundary, with seconds and microseconds
        set to zero. For example 11:10 → 11:30, 11:00 → 11:00,
        11:00:05 → 11:30, 11:45 → 12:00.
    """
    floored = now.replace(minute=now.minute - now.minute % _SLOT_STEP_MINUTES, second=0, microsecond=0)
    return floored if floored == now else floored + datetime.timedelta(minutes=_SLOT_STEP_MINUTES)


@tool(parse_docstring=True)
def find_free_slots(
    date: DateStr, duration_minutes: int, attendee_emails: list[str] = None
) -> str:
    """
    Finds all free time slots on a given date that can accommodate a meeting
    of the requested duration. Scans working hours (9 AM – 6 PM in the
    user's own time zone); for today, only slots that haven't started yet
    are returned. If
    attendee_emails is given, only returns slots free on the user's calendar
    AND every attendee's calendar (where visible via freebusy).

    Args:
        date: Date to scan in YYYY-MM-DD format.
        duration_minutes: Required meeting duration in minutes.
        attendee_emails: Optional list of attendee email addresses to check
            mutual availability against.

    Returns:
        A list of available time slots, or a message if none exist.
    """
    if duration_minutes <= 0:
        return f"Invalid duration: {duration_minutes} min. Duration must be a positive number of minutes."

    service = get_calendar_service()
    tz = load_user_timezone(service)

    work_start = datetime.datetime.strptime(date, "%Y-%m-%d").replace(
        hour=9, minute=0, tzinfo=tz
    )
    work_end = datetime.datetime.strptime(date, "%Y-%m-%d").replace(
        hour=18, minute=0, tzinfo=tz
    )
    delta = datetime.timedelta(minutes=duration_minutes)
    label = _tz_label(work_start)

    # Never offer slots that have already started: create_event would reject them.
    now = datetime.datetime.now(tz=tz)
    if now >= work_end:
        return (
            f"Working hours on {date} (9 AM – 6 PM {label}) are already over "
            f"(current time: {now.strftime('%Y-%m-%d %H:%M')} {_tz_label(now)}). Please pick a later date."
        )
    work_start = max(work_start, _next_slot_boundary(now))

    events = _fetch_events_on_date(service, date)

    busy: list[tuple[datetime.datetime, datetime.datetime]] = []
    for ev in events:
        # Same busy rule as create_event's conflict check, so every slot
        # suggested here can actually be booked.
        interval = _blocking_interval(ev)
        if interval is None:
            continue
        s, e = interval
        clamped_start = max(s, work_start)
        clamped_end = min(e, work_end)
        if clamped_start < clamped_end:
            busy.append((clamped_start, clamped_end))

    unreachable_attendees = []
    if attendee_emails:
        busy_by_email = _get_freebusy(service, date, attendee_emails)
        for email in attendee_emails:
            if email not in busy_by_email:
                unreachable_attendees.append(email)
                continue
            for s, e in busy_by_email[email]:
                clamped_start = max(s, work_start)
                clamped_end = min(e, work_end)
                if clamped_start < clamped_end:
                    busy.append((clamped_start, clamped_end))

    busy.sort(key=lambda x: x[0])

    free_slots = []
    cursor = work_start
    for b_start, b_end in busy:
        if cursor + delta <= b_start:
            # There's a gap before this busy block
            slot_end = cursor + delta
            while slot_end <= b_start:
                free_slots.append(
                    f"{cursor.strftime('%H:%M')} – {slot_end.strftime('%H:%M')} {label}"
                )
                cursor += datetime.timedelta(minutes=30)
                slot_end = cursor + delta
        cursor = max(cursor, b_end)

    slot_end = cursor + delta
    while slot_end <= work_end:
        free_slots.append(
            f"{cursor.strftime('%H:%M')} – {slot_end.strftime('%H:%M')} {label}"
        )
        cursor += datetime.timedelta(minutes=30)
        slot_end = cursor + delta

    note = ""
    if unreachable_attendees:
        note = (
            f"\n(Could not check availability for: {', '.join(unreachable_attendees)} "
            "— their calendar isn't shared/visible.)"
        )

    if not free_slots:
        return (
            f"No free {duration_minutes}-min slots available on {date} during working "
            f"hours (9 AM – 6 PM {label}){' that work for everyone' if attendee_emails else ''}."
            + note
        )

    header = f"Free {duration_minutes}-min slots on {date}"
    if attendee_emails:
        checked = [e for e in attendee_emails if e not in unreachable_attendees]
        if checked:
            header += f" (mutual with: {', '.join(checked)})"
    header += ":\n"

    return header + "\n".join(f"  • {s}" for s in free_slots) + note


@tool(parse_docstring=True)
def analyse_booking_patterns() -> str:
    """
    Analyses the user's Google Calendar over the past 30 days to identify
    scheduling habits: busiest day, lightest working day (Monday–Friday),
    preferred meeting hours, and average meeting duration. Declined
    invitations and all-day events are not counted.

    Returns:
        A structured summary of the user's booking patterns.
    """
    service = get_calendar_service()
    tz = load_user_timezone(service)

    now = datetime.datetime.now(tz=tz)
    thirty_days_ago = now - datetime.timedelta(days=30)

    # Read every page. A single request returns at most one page, oldest
    # first, so a busy calendar would otherwise lose its most recent weeks.
    events: list[dict] = []
    page_token = None
    for _ in range(_MAX_PATTERN_PAGES):
        result = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=thirty_days_ago.isoformat(),
                timeMax=now.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=_PATTERN_PAGE_SIZE,
                pageToken=page_token,
            )
            .execute()
        )
        events.extend(result.get("items", []))
        page_token = result.get("nextPageToken")
        if not page_token:
            break

    if not events:
        return "No events found in the past 30 days to analyse."

    day_counts: dict[str, int] = {}
    hour_counts: dict[int, int] = {}
    durations: list[float] = []

    for ev in events:
        start_raw = ev["start"].get("dateTime")
        end_raw = ev["end"].get("dateTime")
        if not start_raw or not end_raw:
            continue  # skip all-day events
        if _declined_by_user(ev):
            continue  # the user didn't attend, so it isn't one of their habits
        try:
            s = _to_local(datetime.datetime.fromisoformat(start_raw))
            e = _to_local(datetime.datetime.fromisoformat(end_raw))
        except ValueError:
            continue

        weekday = s.strftime("%A")
        day_counts[weekday] = day_counts.get(weekday, 0) + 1

        hour = s.hour
        hour_counts[hour] = hour_counts.get(hour, 0) + 1

        duration_min = _minutes_between(s, e)
        if 0 < duration_min <= 480:  # ignore all-day or weird events
            durations.append(duration_min)

    busiest_day = max(day_counts, key=day_counts.get) if day_counts else "N/A"
    # Pick the lightest *working* day, counting days with no meetings as 0.
    # Looking only at days that have meetings would never pick a free
    # Friday, and could suggest a Saturday. Ties go to the earlier weekday.
    lightest_day = (
        min(_WORKDAYS, key=lambda d: day_counts.get(d, 0)) if day_counts else "N/A"
    )
    most_common_hour = max(hour_counts, key=hour_counts.get) if hour_counts else None
    preferred_time = (
        f"{most_common_hour:02d}:00 – {most_common_hour + 1:02d}:00 {_tz_label(now)}"
        if most_common_hour is not None
        else "N/A"
    )
    avg_duration = round(sum(durations) / len(durations)) if durations else 0

    all_days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    day_summary = ", ".join(
        f"{d}: {day_counts.get(d, 0)}" for d in all_days if d in day_counts
    )

    return (
        f"Booking pattern summary (last 30 days, {len(durations)} timed events):\n"
        f"  Busiest day      : {busiest_day} ({day_counts.get(busiest_day, 0)} meetings)\n"
        f"  Lightest day     : {lightest_day} ({day_counts.get(lightest_day, 0)} meetings)\n"
        f"  Preferred hour   : {preferred_time}\n"
        f"  Avg. duration    : {avg_duration} min\n"
        f"  Meetings per day : {day_summary}"
    )
