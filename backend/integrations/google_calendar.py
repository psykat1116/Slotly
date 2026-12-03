"""Low-level Google Calendar access: auth, raw event fetching, and the
shared date/conflict helpers used by both the event and scheduling tools.

All datetimes handled by this module are timezone-aware and expressed in
the **user's own time zone**, read once from their Google Calendar settings
(see :func:`load_user_timezone`). Functions prefixed with ``_`` are internal
helpers meant to be called only from inside the ``backend`` package.

Who is "the user"? Each person signs in with Google (see
:mod:`backend.integrations.google_oauth`). The backend wraps every agent turn in
``with signed_in_as(user):``, and everything in this module (the Calendar
client, the time zone) then uses *that* user's credentials and settings. The
value lives in a :class:`contextvars.ContextVar`, so concurrent requests
never see each other's user. Calendar access with no signed-in user raises
:class:`NotSignedInError`: there is no shared or saved fallback login.

Attributes:
    DEFAULT_TZ: ``Asia/Kolkata``. Used only until the user's time zone has
        been loaded, or if Google can't be reached.
    SCOPES: OAuth scopes requested from Google. Full read/write access to
        the user's calendars is needed to create, edit and delete events.
    DateStr: Type for tool parameters that take a date. The ``pattern``
        appears in the JSON schema sent to the LLM, and Pydantic rejects
        anything that isn't ``YYYY-MM-DD`` before the tool body runs.
        Impossible dates with the right shape (``2030-02-30``) are still
        caught later by ``strptime``.
    TimeStr: Same for times: 24-hour ``HH:MM`` with a two-digit hour
        (``"09:00"``, not ``"9:00"`` or ``"3pm"``).
"""

import datetime
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pydantic import Field
from typing import Annotated, Iterator
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from google.oauth2.credentials import Credentials
from google.auth.exceptions import GoogleAuthError
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TZ = ZoneInfo("Asia/Kolkata")
SCOPES = ['https://www.googleapis.com/auth/calendar']

# Time zone used by code running outside signed_in_as (only the tests do this).
# Signed-in users keep theirs on their own UserContext.
_user_tz: ZoneInfo | None = None

DateStr = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
TimeStr = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class NotSignedInError(RuntimeError):
    """Raised when calendar access is needed but no user is signed in."""


@dataclass
class UserContext:
    """One signed-in person: their Google credentials and cached settings.

    Attributes:
        credentials: OAuth credentials for this user's Google account.
        email: The account's email address, shown in the UI. ``None`` if
            it couldn't be read.
        tz: The user's calendar time zone, filled in on first use by
            :func:`load_user_timezone` and cached here (not globally).
    """

    credentials: Credentials
    email: str | None = None
    tz: ZoneInfo | None = None


_current_user: ContextVar[UserContext | None] = ContextVar("current_user", default=None)


@contextmanager
def signed_in_as(user: UserContext) -> Iterator[UserContext]:
    """Run a block of code on behalf of one signed-in user.

    Example:
        >>> with signed_in_as(user):
        ...     reply, history = agent(text, history)

    Every calendar call and time-zone lookup inside the block uses ``user``.
    The previous user (usually none) is restored afterwards, even on error.

    Args:
        user: The signed-in user.

    Yields:
        UserContext: The same ``user``.
    """
    token = _current_user.set(user)
    try:
        yield user
    finally:
        _current_user.reset(token)


def current_user() -> UserContext | None:
    """Return the user set by :func:`signed_in_as`, or ``None`` if nobody is signed in."""
    return _current_user.get()


def get_calendar_service():
    """Build an authenticated Google Calendar API v3 client for the current user.

    Uses the credentials of the user set by :func:`signed_in_as`. An expired
    access token is refreshed automatically by Google's client library.

    Returns:
        googleapiclient.discovery.Resource: A Calendar API client. Call e.g.
        ``service.events().list(...).execute()`` on it.

    Raises:
        NotSignedInError: If no user is signed in.
    """
    user = _current_user.get()
    if user is None:
        raise NotSignedInError("Please sign in with Google first.")
    return build("calendar", "v3", credentials = user.credentials)


def load_user_timezone(service=None) -> ZoneInfo:
    """Read the current user's time zone from Google Calendar settings, once.

    The first successful read is cached, so later calls make no API request:
    on the signed-in :class:`UserContext` (each user has their own). Changing
    the time zone in Google Calendar therefore takes effect after signing in
    again.

    Args:
        service: Calendar client from :func:`get_calendar_service`. If
            omitted (and nothing is cached yet), one is built.

    Returns:
        ZoneInfo: The user's zone, e.g. ``ZoneInfo("Europe/London")``. If it
        can't be read (no network, expired login, unknown zone name),
        :data:`DEFAULT_TZ` is returned **without** caching it, so the next
        call tries again.
    """
    global _user_tz
    user = _current_user.get()
    cached = user.tz if user is not None else _user_tz
    if cached is not None:
        return cached
    try:
        service = service or get_calendar_service()
        name = service.settings().get(setting = "timezone").execute()["value"]
        tz = ZoneInfo(name)
        if user is not None:
            user.tz = tz
        else:
            _user_tz = tz
        return tz
    except (HttpError, GoogleAuthError, OSError, KeyError, ValueError, ZoneInfoNotFoundError) as err:
        print(f"[Calendar] Couldn't read your time zone ({err}); using {DEFAULT_TZ.key} for now.")
        return DEFAULT_TZ


def user_tz() -> ZoneInfo:
    """Return the user's time zone for date/time conversions.

    Returns:
        ZoneInfo: The zone cached by :func:`load_user_timezone` for the
        current user, or :data:`DEFAULT_TZ` if it hasn't been loaded. Every
        tool loads it before doing any date work.
    """
    user = _current_user.get()
    if user is not None:
        return user.tz or DEFAULT_TZ
    return _user_tz or DEFAULT_TZ


def _tz_label(dt: datetime.datetime) -> str:
    """Short zone label for a specific moment, used in messages.

    Args:
        dt: An aware datetime.

    Returns:
        str: e.g. ``"IST"``, ``"GMT"`` in winter / ``"BST"`` in summer for
        London, or an offset like ``"+04"`` for zones without an abbreviation.
    """
    return dt.strftime("%Z")


def _add_minutes(dt: datetime.datetime, minutes: int) -> datetime.datetime:
    """Add real elapsed minutes, correct across daylight-saving changes.

    Plain ``dt + timedelta`` on an aware datetime adds *wall-clock* time, so
    a 2-hour meeting starting just before clocks go back would last 3 real
    hours. Doing the arithmetic in UTC avoids that.

    Args:
        dt: An aware start time.
        minutes: Duration to add.

    Returns:
        datetime.datetime: The end time, in the same zone as ``dt``.
    """
    utc = dt.astimezone(datetime.timezone.utc) + datetime.timedelta(minutes = minutes)
    return utc.astimezone(dt.tzinfo)


def _minutes_between(start: datetime.datetime, end: datetime.datetime) -> int:
    """Real elapsed minutes between two aware datetimes (DST-safe).

    Args:
        start: Start time.
        end: End time.

    Returns:
        int: Whole minutes from ``start`` to ``end``.
    """
    delta = end.astimezone(datetime.timezone.utc) - start.astimezone(datetime.timezone.utc)
    return int(delta.total_seconds() // 60)


def _day_window(date: str) -> tuple[datetime.datetime, datetime.datetime]:
    """Midnight-to-midnight window of one day in the user's time zone.

    Args:
        date: The day, ``YYYY-MM-DD``.

    Returns:
        tuple[datetime, datetime]: ``(date 00:00, next day 00:00)``. On a
        daylight-saving change day the window is 23 or 25 real hours long,
        which is correct.

    Raises:
        ValueError: If ``date`` is not a valid ``YYYY-MM-DD`` date.
    """
    day_start = datetime.datetime.strptime(date, "%Y-%m-%d").replace(tzinfo = user_tz())
    return day_start, day_start + datetime.timedelta(days = 1)


def _parse_dt(date: str, time: str) -> datetime.datetime:
    """Combine a date string and a time string into an aware datetime.

    Args:
        date: Calendar date in ``YYYY-MM-DD`` format, e.g. ``"2026-11-24"``.
        time: Wall-clock time in 24-hour ``HH:MM`` format, e.g. ``"14:30"``.

    Returns:
        datetime.datetime: That wall-clock time in the user's time zone,
        e.g. ``2026-11-24 14:30:00+05:30`` for IST.

    Raises:
        ValueError: If either string does not match the expected format.
    """
    naive = datetime.datetime.strptime(f"{date} {time}", "%Y-%m-%d %H:%M")
    return naive.replace(tzinfo = user_tz())


def _to_local(dt: datetime.datetime) -> datetime.datetime:
    """Normalise any datetime to the user's time zone.

    Args:
        dt: A naive or timezone-aware datetime. Naive values typically come
            from an all-day event's date-only field (e.g. ``"2026-11-24"``).

    Returns:
        datetime.datetime: If ``dt`` is naive, the same wall-clock time with
        the user's zone attached (no shift). If ``dt`` is aware, the same
        instant converted to the user's zone (e.g. ``04:30Z`` becomes
        ``10:00+05:30`` for IST).
    """
    if dt.tzinfo is None:
        return dt.replace(tzinfo = user_tz())
    return dt.astimezone(user_tz())


def _fetch_events_on_date(service, date: str) -> list[dict]:
    """Fetch every event on the user's primary calendar that touches one local day.

    The query window is midnight to midnight in the user's time zone.
    Google returns any event that overlaps this window, so events crossing
    midnight are included.

    Args:
        service: Calendar client from :func:`get_calendar_service`.
        date: The day to fetch, in ``YYYY-MM-DD`` format.

    Returns:
        list[dict]: Raw Google event resources sorted by start time, or an
        empty list if the day has no events. Recurring events are expanded
        into individual occurrences (``singleEvents=True``), so each item has
        its real date/time and moved or cancelled occurrences are already
        applied.

    Raises:
        ValueError: If ``date`` is not in ``YYYY-MM-DD`` format.
        googleapiclient.errors.HttpError: If the API request fails.

    Note:
        Only the first page of results (up to Google's default of 250 events)
        is read. That is enough for a single day.
    """
    day_start, day_end = _day_window(date)

    result = (
        service.events()
        .list(
            calendarId = "primary",
            timeMin = day_start.isoformat(),
            timeMax = day_end.isoformat(),
            singleEvents = True,
            orderBy = "startTime",
        )
        .execute()
    )

    return result.get("items", [])


def _overlaps(
    new_start: datetime.datetime,
    new_end: datetime.datetime,
    ev_start: datetime.datetime,
    ev_end: datetime.datetime,
) -> bool:
    """Check whether two time intervals overlap.

    Intervals are treated as half-open, ``[start, end)``, so back-to-back
    meetings do **not** overlap: 10:00–11:00 and 11:00–12:00 → ``False``.

    Args:
        new_start: Start of the proposed meeting.
        new_end: End of the proposed meeting.
        ev_start: Start of the existing event.
        ev_end: End of the existing event.

    Returns:
        bool: ``True`` if the intervals share any time, else ``False``.
    """
    return new_start < ev_end and new_end > ev_start


def _declined_by_user(ev: dict) -> bool:
    """Check whether the signed-in user declined this event.

    Google keeps declined invitations on the calendar. The user's own entry
    in ``attendees`` is the one marked ``"self": true``.

    Args:
        ev: A raw Google event resource.

    Returns:
        bool: ``True`` if the user's own attendee entry has
        ``responseStatus == "declined"``. Events without an attendee list
        (the user's own events) return ``False``.
    """
    return any(
        a.get("self") and a.get("responseStatus") == "declined"
        for a in ev.get("attendees", [])
    )


def _blocking_interval(ev: dict) -> tuple[datetime.datetime, datetime.datetime] | None:
    """Decide whether an event blocks time, and if so, when.

    This is the single rule for "is the user busy?", shared by
    :func:`_find_conflict` and :func:`find_free_slots`, so a slot that
    ``find_free_slots`` suggests can always be booked by ``create_event``.

    - Events marked "Show as: Free" (``transparency == "transparent"``) never
      block. Google's freebusy API ignores them too, so the user's own
      calendar follows the same rules as attendees' calendars.
    - Invitations the user **declined** never block: they aren't going.
    - All-day events (holidays, birthdays, reminders) don't block timed
      meetings, **except** Out-of-office events, which block the whole day.

    Args:
        ev: A raw Google event resource.

    Returns:
        tuple[datetime, datetime] | None: The ``(start, end)`` the event
        blocks, in the user's time zone, or ``None`` if it doesn't block
        time (or its start/end can't be parsed). An all-day Out-of-office
        event blocks midnight to midnight in the user's zone.
    """
    if ev.get("transparency") == "transparent" or _declined_by_user(ev):
        return None

    start_raw = ev["start"].get("dateTime")
    end_raw = ev["end"].get("dateTime")
    if not start_raw or not end_raw:
        if ev.get("eventType") != "outOfOffice":
            return None
        start_raw = ev["start"].get("date")
        end_raw = ev["end"].get("date")

    try:
        return (
            _to_local(datetime.datetime.fromisoformat(start_raw)),
            _to_local(datetime.datetime.fromisoformat(end_raw)),
        )
    except (TypeError, ValueError):
        return None


def _subtract_interval(
    intervals: list[tuple[datetime.datetime, datetime.datetime]],
    cut_start: datetime.datetime,
    cut_end: datetime.datetime,
) -> list[tuple[datetime.datetime, datetime.datetime]]:
    """Remove ``[cut_start, cut_end)`` from each interval, splitting where needed.

    Args:
        intervals: ``(start, end)`` busy intervals to cut from.
        cut_start: Start of the time to remove (inclusive).
        cut_end: End of the time to remove (exclusive).

    Returns:
        list[tuple[datetime, datetime]]: A new list. Intervals that don't
        overlap the cut are kept unchanged. Partly overlapping intervals are
        trimmed, an interval that contains the cut is split in two, and an
        interval fully inside the cut is dropped. The input is not modified.

    Example:
        Removing 10:00–11:00 from ``[(09:00, 12:00)]`` gives
        ``[(09:00, 10:00), (11:00, 12:00)]``.
    """
    result = []
    for s, e in intervals:
        if not _overlaps(s, e, cut_start, cut_end):
            result.append((s, e))
            continue
        if s < cut_start:
            result.append((s, cut_start))
        if e > cut_end:
            result.append((cut_end, e))
    return result


def _find_conflict(
    service,
    date: str,
    new_start: datetime.datetime,
    new_end: datetime.datetime,
    exclude_event_id: str = None,
) -> str | None:
    """Check the user's own calendar for a clash with a proposed time slot.

    Args:
        service: Calendar client from :func:`get_calendar_service`.
        date: Day to check, in ``YYYY-MM-DD`` format.
        new_start: Proposed start time (aware).
        new_end: Proposed end time (aware).
        exclude_event_id: Optional event ID to ignore. When rescheduling,
            pass the event's own ID so it isn't reported as clashing with
            its current slot.

    Returns:
        str | None: A message describing the **first** conflicting event
        found (title and local time range), or ``None`` if the slot is free.

    Note:
        Which events count as busy is decided by :func:`_blocking_interval`,
        the same rule :func:`find_free_slots` uses. Only the user's calendar
        is checked here; attendees are checked with
        :func:`_find_attendee_conflict`.
    """

    events = _fetch_events_on_date(service, date)
    for ev in events:
        if exclude_event_id and ev.get("id") == exclude_event_id:
            continue

        interval = _blocking_interval(ev)
        if interval is None:
            continue
        ev_start, ev_end = interval

        if _overlaps(new_start, new_end, ev_start, ev_end):
            return (
                f"Conflict detected: '{ev.get('summary', 'Unnamed event')}' is already "
                f"scheduled from {ev_start.strftime('%H:%M')} to {ev_end.strftime('%H:%M')} "
                f"{_tz_label(ev_start)} on {date}. "
                "Please choose a different time or ask for available slots."
            )
        
    return None


def _find_events_by_title(service, date: str, title: str) -> list[dict]:
    """Find events on a day whose title contains the given text.

    Args:
        service: Calendar client from :func:`get_calendar_service`.
        date: Day to search, in ``YYYY-MM-DD`` format.
        title: Text to look for. The match is a case-insensitive substring,
            so ``"stand"`` matches ``"Team Standup"``.

    Returns:
        list[dict]: Matching raw event resources, possibly empty. Callers
        should treat more than one match as ambiguous and ask the user.
    """
    events = _fetch_events_on_date(service, date)
    needle = title.lower()
    return [ev for ev in events if needle in ev.get("summary", "").lower()]


def _get_freebusy(
    service, date: str, emails: list[str]
) -> dict[str, list[tuple[datetime.datetime, datetime.datetime]]]:
    """Get other people's busy times on a day from the Calendar freebusy API.

    The freebusy API returns only *when* each person is busy, not event
    details. Only calendars shared with the signed-in user (e.g. colleagues
    in the same Google Workspace) are visible.

    Args:
        service: Calendar client from :func:`get_calendar_service`.
        date: Day to check (midnight to midnight in the user's time zone),
            in ``YYYY-MM-DD`` format.
        emails: Attendee email addresses to look up.

    Returns:
        dict[str, list[tuple[datetime, datetime]]]: Maps each **visible**
        email to its list of ``(start, end)`` busy intervals, converted to
        the user's time zone (Google returns them in UTC). An
        email whose calendar isn't visible is **left out of the dict**, not
        mapped to ``[]``, so callers can tell "unknown" apart from "free".

    Example:
        >>> _get_freebusy(service, "2026-11-24", ["a@x.com", "hidden@y.com"])
        {'a@x.com': [(datetime(2026, 11, 24, 10, 0, tzinfo=<user zone>),
                      datetime(2026, 11, 24, 11, 0, tzinfo=<user zone>))]}
    """
    day_start, day_end = _day_window(date)

    body = {
        "timeMin": day_start.isoformat(),
        "timeMax": day_end.isoformat(),
        "items": [{"id": email} for email in emails],
    }
    result = service.freebusy().query(body = body).execute()
    calendars = result.get("calendars", {})

    busy_by_email: dict[str, list[tuple[datetime.datetime, datetime.datetime]]] = {}
    for email in emails:
        cal = calendars.get(email, {})
        if cal.get("errors"):
            continue

        intervals = []
        for slot in cal.get("busy", []):
            try:
                s = _to_local(datetime.datetime.fromisoformat(slot["start"]))
                e = _to_local(datetime.datetime.fromisoformat(slot["end"]))
                intervals.append((s, e))
            except Exception:
                continue

        busy_by_email[email] = intervals

    return busy_by_email


def _find_attendee_conflict(
    service,
    date: str,
    new_start: datetime.datetime,
    new_end: datetime.datetime,
    emails: list[str],
    ignore_interval: tuple[datetime.datetime, datetime.datetime] | None = None,
) -> str | None:
    """Check attendees' calendars (via freebusy) for a clash with a proposed slot.

    Args:
        service: Calendar client from :func:`get_calendar_service`.
        date: Day to check, in ``YYYY-MM-DD`` format.
        new_start: Proposed start time (aware).
        new_end: Proposed end time (aware).
        emails: Attendee email addresses. Calendars that aren't visible are
            skipped, as in :func:`_get_freebusy`.
        ignore_interval: Optional ``(start, end)`` removed from everyone's
            busy time first. When rescheduling, pass the meeting's current
            slot: freebusy shows attendees as busy *because of this meeting*,
            and it must not clash with itself. Freebusy returns no event IDs,
            so excluding by ID (as :func:`_find_conflict` does) isn't possible.

    Returns:
        str | None: A message naming the first busy attendee and their busy
        range, or ``None`` if everyone visible is free.
    """
    if not emails:
        return None

    busy_by_email = _get_freebusy(service, date, emails)
    for email, intervals in busy_by_email.items():
        if ignore_interval:
            intervals = _subtract_interval(intervals, *ignore_interval)
        for s, e in intervals:
            if _overlaps(new_start, new_end, s, e):
                return (
                    f"Conflict detected: attendee {email} is already busy from "
                    f"{s.strftime('%H:%M')} to {e.strftime('%H:%M')} {_tz_label(s)} on {date}. "
                    "Please choose a different time or ask for available slots."
                )

    return None
