"""The frozen "current time" every test sees, and handy dates around it.

Attributes:
    IST: ZoneInfo for Asia/Kolkata.
    LONDON: ZoneInfo for Europe/London (GMT in winter, BST in summer).
    NOW: Tue 15 Jan 2030, 11:00 IST (05:30 GMT in London).
    TODAY: ``NOW``'s date as ``YYYY-MM-DD``.
    YESTERDAY: The day before ``TODAY``; use it for past-date tests.
    FUTURE: A Thursday two days after ``TODAY``.
    FUTURE_2: The Friday after ``FUTURE``.
    FROZEN_DATETIME_MODULE: Stand-in for the ``datetime`` module whose
        ``datetime.now()`` returns :data:`NOW`. The ``frozen_clock`` fixture
        installs it in the backend modules that read the clock.
"""

import datetime
import types
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
LONDON = ZoneInfo("Europe/London")

# Frozen "now" for every test: Tuesday 15 Jan 2030, 11:00 IST.
NOW = datetime.datetime(2030, 1, 15, 11, 0, tzinfo=IST)
TODAY = "2030-01-15"      # Tuesday
YESTERDAY = "2030-01-14"  # Monday
FUTURE = "2030-01-17"     # Thursday
FUTURE_2 = "2030-01-18"   # Friday


class FrozenDateTime(datetime.datetime):
    """``datetime.datetime`` subclass whose ``now()`` always returns :data:`NOW`.

    Every other method (``strptime``, ``fromisoformat``, arithmetic, ...)
    behaves exactly like the real ``datetime``.
    """

    @classmethod
    def now(cls, tz=None):
        """Return the frozen time instead of the real clock.

        Args:
            tz: Optional timezone, as in ``datetime.now(tz)``.

        Returns:
            datetime.datetime: :data:`NOW` converted to ``tz`` if given;
            otherwise :data:`NOW` as a naive datetime (IST wall-clock time).
        """
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


FROZEN_DATETIME_MODULE = types.SimpleNamespace(
    datetime=FrozenDateTime,
    timedelta=datetime.timedelta,
    date=datetime.date,
    timezone=datetime.timezone,
)
