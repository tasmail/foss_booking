"""Shared helpers of the engine tests. Zone-dependent tests skip only when zoneinfo cannot load Europe/Kyiv."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from foss_booking.engine import Rules, Schedule, Specialist

UTC = ZoneInfo("UTC")


def _kyiv_available():
	try:
		ZoneInfo("Europe/Kyiv")
	except (ZoneInfoNotFoundError, ValueError):
		return False
	return True


needs_tzdata = pytest.mark.skipif(
	not _kyiv_available(), reason="zoneinfo cannot load Europe/Kyiv (no tzdata)"
)


def utc(*args):
	"""An aware UTC datetime: utc(2026, 3, 29, 1, 30)."""
	return datetime(*args, tzinfo=UTC)


def local(zone, *args):
	"""The UTC instant of a wall-clock time in `zone` (fold 0)."""
	return datetime(*args, tzinfo=ZoneInfo(zone)).astimezone(UTC)


def week(zone, start="09:00", end="17:00", days=range(5)):
	"""A schedule with the same window on the given weekdays."""
	t0, t1 = time.fromisoformat(start), time.fromisoformat(end)
	return Schedule(zone=zone, weekly=tuple((d, t0, t1) for d in days))


def rules(**kw):
	kw.setdefault("duration", 60)
	kw.setdefault("step", 60)
	return Rules(**kw)


def spec(id="a", schedule=None, **kw):
	return Specialist(id=id, schedule=schedule or week("UTC"), **kw)


EARLY = utc(2020, 1, 1)  # a `now` far before every test range


def starts(slots):
	return [s.start for s in slots]


__all__ = ["EARLY", "date", "local", "needs_tzdata", "rules", "spec", "starts", "timedelta", "utc", "week"]
