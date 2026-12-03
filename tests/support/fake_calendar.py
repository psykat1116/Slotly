"""An in-memory stand-in for the Google Calendar API client.

Implements exactly the calls the app makes (events list/insert/patch/delete,
freebusy query, settings get), records every write, and rejects invalid
``sendUpdates`` values like the real API.
"""

import datetime
import types

from tests.support.clock import IST


def _to_dt(value: str) -> datetime.datetime:
    """Parse an ISO date or datetime string into an aware datetime.

    Args:
        value: e.g. ``"2030-01-15T10:00:00+05:30"`` or ``"2030-01-15"``.

    Returns:
        datetime.datetime: The parsed value. If the string has no timezone
        (such as an all-day date), IST is attached.
    """
    dt = datetime.datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=IST)


def _event_bounds(ev: dict) -> tuple[datetime.datetime, datetime.datetime]:
    """Get an event's start and end, for both timed and all-day events.

    Args:
        ev: A Google-style event dict with ``start``/``end`` containing either
            ``dateTime`` (timed) or ``date`` (all-day).

    Returns:
        tuple[datetime, datetime]: ``(start, end)`` as aware datetimes.
    """
    start = ev["start"].get("dateTime") or ev["start"]["date"]
    end = ev["end"].get("dateTime") or ev["end"]["date"]
    return _to_dt(start), _to_dt(end)


class _Request:
    """Mimics googleapiclient's request object: call .execute() to run it."""

    def __init__(self, fn):
        """Store the work to do later.

        Args:
            fn: Zero-argument function that performs the fake API call.
        """
        self._fn = fn

    def execute(self):
        """Run the stored call, like ``request.execute()`` in googleapiclient.

        Returns:
            The value returned by ``fn``, normally the API's JSON reply as a dict.
        """
        return self._fn()


class _FreeBusyResource:
    """Fake of ``service.freebusy()``, backed by ``FakeCalendar.busy_by_email``."""

    def __init__(self, cal: "FakeCalendar"):
        """Bind the resource to a fake calendar.

        Args:
            cal: The :class:`FakeCalendar` that holds attendees' busy times.
        """
        self._cal = cal

    def query(self, body):
        """Fake ``freebusy().query(body=...)``.

        Args:
            body: ``{"timeMin": iso, "timeMax": iso, "items": [{"id": email}, ...]}``.

        Returns:
            _Request: Executing it records ``body`` in
            ``cal.freebusy_queries`` and returns
            ``{"calendars": {email: {"busy": [...]}}}``. Emails that were never
            registered with ``set_busy``/``set_visible`` get
            ``{"errors": [...]}``, like a calendar that isn't shared.
        """
        def run():
            self._cal.freebusy_queries.append(body)
            t_min, t_max = _to_dt(body["timeMin"]), _to_dt(body["timeMax"])
            calendars = {}
            for item in body["items"]:
                email = item["id"]
                if email not in self._cal.busy_by_email:
                    calendars[email] = {"errors": [{"domain": "global", "reason": "notFound"}]}
                    continue
                busy = [
                    {"start": s.isoformat(), "end": e.isoformat()}
                    for s, e in self._cal.busy_by_email[email]
                    if s < t_max and e > t_min
                ]
                calendars[email] = {"busy": busy}
            return {"calendars": calendars}

        return _Request(run)


_VALID_SEND_UPDATES = {
    None, 
    "all", 
    "externalOnly", 
    "none"
}


def _check_send_updates(value):
    """Reject values the real API would reject with a 400 error."""
    if value not in _VALID_SEND_UPDATES:
        raise ValueError(f"400: invalid sendUpdates value {value!r}")


class FakeCalendar:
    """In-memory stand-in for build("calendar", "v3", ...).

    Supports exactly the calls the app makes:
      events().list / insert / patch / delete, and freebusy().query.

    Attributes:
        store: All events currently "in the calendar" (Google-style dicts).
        busy_by_email: Attendee email → list of ``(start, end)`` busy times.
            An email that is missing here counts as a calendar that isn't shared.
        inserted: Every event created through ``insert``.
        patched: ``(event_id, body)`` for every ``patch`` call.
        deleted: IDs of every event removed through ``delete``.
        list_calls: ``{"timeMin", "timeMax"}`` of every ``list`` call.
        freebusy_queries: The request body of every freebusy query.

    Example:
        >>> cal.add_event("Standup", FUTURE, "10:00", "10:15")
        >>> create_event.invoke({...})
        >>> assert cal.inserted[0]["summary"] == "Planning"
    """

    def __init__(self):
        """Create an empty calendar with no events and no visible attendees."""
        self.timezone: str = "Asia/Kolkata"     # returned by settings().get("timezone")
        self.settings_calls: int = 0
        self.store: list[dict] = []
        self.busy_by_email: dict[str, list[tuple[datetime.datetime, datetime.datetime]]] = {}
        self.inserted: list[dict] = []
        self.patched: list[tuple[str, dict]] = []
        self.deleted: list[str] = []
        self.send_updates: list[tuple[str, str | None]] = []
        self.list_calls: list[dict] = []
        self.freebusy_queries: list[dict] = []
        self._next_id = 1

    # ---- test helpers --------------------------------------------------- #
    def _new_id(self) -> str:
        """Return the next unique event ID: ``"evt1"``, ``"evt2"``, ..."""
        eid = f"evt{self._next_id}"
        self._next_id += 1
        return eid

    def add_event(
        self,
        summary: str,
        date: str,
        start: str = "10:00",
        end: str = "11:00",
        *,
        all_day: bool = False,
        recurring_event_id: str | None = None,
        attendees: list[str | dict] | None = None,
        **extra,
    ) -> dict:
        """Put an event directly into the calendar (test setup, not an API call).

        Args:
            summary: Event title.
            date: Day of the event, ``YYYY-MM-DD``.
            start: Start time ``HH:MM`` IST (ignored if ``all_day``).
            end: End time ``HH:MM`` IST (ignored if ``all_day``).
            all_day: If true, create a date-only event covering the whole day.
            recurring_event_id: If set, the event is marked as one
                occurrence of that recurring series.
            attendees: Items may be email strings or full attendee dicts
                (e.g. ``{"email": ..., "responseStatus": "declined"}``).
            **extra: Copied onto the event as-is, e.g.
                ``transparency="transparent"`` or ``eventType="outOfOffice"``.

        Returns:
            dict: The stored event, including its generated ``id`` and ``htmlLink``.
        """
        eid = self._new_id()
        if all_day:
            d = datetime.date.fromisoformat(date)
            ev = {
                "start": {"date": d.isoformat()},
                "end": {"date": (d + datetime.timedelta(days=1)).isoformat()},
            }
        else:
            s = datetime.datetime.fromisoformat(f"{date}T{start}").replace(tzinfo=IST)
            e = datetime.datetime.fromisoformat(f"{date}T{end}").replace(tzinfo=IST)
            ev = {"start": {"dateTime": s.isoformat()}, "end": {"dateTime": e.isoformat()}}
        ev.update(id=eid, summary=summary, htmlLink=f"https://calendar.test/{eid}")
        if recurring_event_id:
            ev["recurringEventId"] = recurring_event_id
        if attendees:
            ev["attendees"] = [a if isinstance(a, dict) else {"email": a} for a in attendees]
        ev.update(extra)
        self.store.append(ev)
        return ev

    def set_busy(self, email: str, date: str, start: str, end: str):
        """Mark an attendee as busy, which also makes their calendar visible.

        Args:
            email: Attendee email.
            date: Day, ``YYYY-MM-DD``.
            start: Busy-from time, ``HH:MM`` IST.
            end: Busy-until time, ``HH:MM`` IST.
        """
        s = datetime.datetime.fromisoformat(f"{date}T{start}").replace(tzinfo=IST)
        e = datetime.datetime.fromisoformat(f"{date}T{end}").replace(tzinfo=IST)
        self.busy_by_email.setdefault(email, []).append((s, e))

    def set_visible(self, email: str):
        """Make an attendee's calendar visible without adding any busy time.

        Args:
            email: Attendee email. Freebusy then returns an empty busy list
                instead of an error.
        """
        self.busy_by_email.setdefault(email, [])

    def get(self, event_id: str) -> dict | None:
        """Look up a stored event by ID.

        Args:
            event_id: The event's ``id``.

        Returns:
            dict | None: The stored event (the live object, not a copy), or
            ``None`` if no event has that ID.
        """
        return next((e for e in self.store if e["id"] == event_id), None)

    # ---- API surface ---------------------------------------------------- #
    def events(self):
        """Fake ``service.events()``.

        Returns:
            FakeCalendar: This object, which provides ``list``/``insert``/``patch``/``delete``.
        """
        return self

    def settings(self):
        """Fake ``service.settings()``.

        Returns:
            types.SimpleNamespace: An object with ``get(setting)``. Executing
            ``get(setting="timezone")`` counts the call in ``settings_calls``
            and returns ``{"value": self.timezone}``.
        """
        def get(setting):
            """Fake ``settings().get(setting=...)``."""
            def run():
                self.settings_calls += 1
                return {"kind": "calendar#setting", "id": setting, "value": self.timezone}

            return _Request(run)

        return types.SimpleNamespace(get=get)

    def freebusy(self):
        """Fake ``service.freebusy()``.

        Returns:
            _FreeBusyResource: An object with a ``query(body)`` method.
        """
        return _FreeBusyResource(self)

    def list(self, calendarId, timeMin, timeMax, singleEvents=True, orderBy=None,
             maxResults=None, pageToken=None):
        """Fake ``events().list(...)``, paged like the real API.

        Args:
            calendarId: Accepted but ignored (there is only one calendar).
            timeMin: Window start, ISO string (inclusive).
            timeMax: Window end, ISO string (exclusive).
            singleEvents: Accepted but ignored. Stored events are already
                single occurrences.
            orderBy: Accepted but ignored; results are always sorted by start.
            maxResults: Page size. Defaults to 250, Google's default, so code
                that ignores ``nextPageToken`` misses events here too.
            pageToken: ``nextPageToken`` from the previous page, or ``None``
                for the first page.

        Returns:
            _Request: Executing it records the call in ``list_calls`` and
            returns ``{"items": [...]}`` with copies of one page of the events
            overlapping the window, sorted by start time. If more events
            remain, the reply also has ``"nextPageToken"``.
        """
        def run():
            self.list_calls.append({"timeMin": timeMin, "timeMax": timeMax, "pageToken": pageToken})
            t_min, t_max = _to_dt(timeMin), _to_dt(timeMax)
            items = [ev for ev in self.store if _event_bounds(ev)[0] < t_max and _event_bounds(ev)[1] > t_min]
            items.sort(key=lambda ev: _event_bounds(ev)[0])
            size = maxResults or 250
            offset = int(pageToken or 0)
            reply = {"items": [dict(ev) for ev in items[offset:offset + size]]}
            if offset + size < len(items):
                reply["nextPageToken"] = str(offset + size)
            return reply

        return _Request(run)

    def insert(self, calendarId, body, sendUpdates=None):
        """Fake ``events().insert(...)``.

        Args:
            calendarId: Accepted but ignored.
            body: The event to create.
            sendUpdates: Recorded in ``send_updates`` as ``("insert", value)``.

        Returns:
            _Request: Executing it stores ``body`` plus a new ``id`` and
            ``htmlLink``, records it in ``inserted``, and returns the new event.
        """
        _check_send_updates(sendUpdates)

        def run():
            self.send_updates.append(("insert", sendUpdates))
            eid = self._new_id()
            ev = dict(body, id=eid, htmlLink=f"https://calendar.test/{eid}")
            self.store.append(ev)
            self.inserted.append(ev)
            return ev

        return _Request(run)

    def patch(self, calendarId, eventId, body, sendUpdates=None):
        """Fake ``events().patch(...)``: update only the fields in ``body``.

        Args:
            calendarId: Accepted but ignored.
            eventId: ID of the event to change.
            body: Fields to overwrite.
            sendUpdates: Recorded in ``send_updates`` as ``("patch", value)``.

        Returns:
            _Request: Executing it updates the event, records
            ``(eventId, body)`` in ``patched``, and returns a copy of the
            updated event.

        Raises:
            RuntimeError: When executed, if no event has ``eventId`` (like a 404).
        """
        _check_send_updates(sendUpdates)

        def run():
            ev = self.get(eventId)
            if ev is None:
                raise RuntimeError(f"404: event {eventId} not found")
            ev.update(body)
            self.patched.append((eventId, body))
            self.send_updates.append(("patch", sendUpdates))
            return dict(ev)

        return _Request(run)

    def delete(self, calendarId, eventId, sendUpdates=None):
        """Fake ``events().delete(...)``.

        Args:
            calendarId: Accepted but ignored.
            eventId: ID of the event to remove.
            sendUpdates: Recorded in ``send_updates`` as ``("delete", value)``.

        Returns:
            _Request: Executing it removes the event, records the ID in
            ``deleted``, and returns ``""`` (Google returns an empty body).

        Raises:
            RuntimeError: When executed, if no event has ``eventId`` (like a 404).
        """
        _check_send_updates(sendUpdates)

        def run():
            ev = self.get(eventId)
            if ev is None:
                raise RuntimeError(f"404: event {eventId} not found")
            self.store.remove(ev)
            self.deleted.append(eventId)
            self.send_updates.append(("delete", sendUpdates))
            return ""

        return _Request(run)
