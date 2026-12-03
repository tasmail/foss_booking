"""Time zone helpers of the slot engine. Standard library only (`zoneinfo`), no Frappe.

DST policy (plan 2.1, step 3). A working window is a wall-clock interval `[from, to)` on a local date of the schedule
zone. It is converted to ONE UTC interval `[first_instant(from), first_instant(to))`, where `first_instant(x)` is the
first instant whose local time is greater than or equal to `x`:

- Spring forward (a gap of non-existent local times): a boundary inside the gap moves to the instant of the change, so a
  window that crosses the gap is shorter in wall-clock terms and no non-existent local time is ever offered.
- Fall back (a repeated hour): a window that contains the whole repeated hour covers both passes, so it is one hour
  longer in real time. A boundary that falls INSIDE the repeated hour is resolved to its FIRST pass (the earlier
  instant), for the start and for the end alike. The result is always one interval: the same instant is never offered
  twice and no instant is skipped inside the interval.
- Candidate starts are produced by stepping in UTC from the window start, so a window never shifts in the middle.

Naive datetimes here are wall-clock values of a zone; aware datetimes are UTC instants.
"""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc


def load_zone(name):
	"""Return the `ZoneInfo` for an IANA name; raise `ValueError` for an unknown or empty name."""
	try:
		return ZoneInfo(name)
	except (ZoneInfoNotFoundError, ValueError, TypeError, OSError) as exc:
		raise ValueError(f"unknown time zone: {name!r}") from exc


def resolve_zone(name, fallback):
	"""Return the zone `name`, or the zone `fallback` (the business zone) when `name` is unknown. Never a fixed default."""
	try:
		return load_zone(name)
	except ValueError:
		return load_zone(fallback)


def require_utc(value, label):
	"""Return `value` (an aware datetime) converted to UTC; raise `ValueError` for a naive datetime."""
	if value.tzinfo is None or value.utcoffset() is None:
		raise ValueError(f"{label} must be a timezone-aware datetime")
	return value.astimezone(UTC)


def first_instant(zone, naive):
	"""Return the first UTC instant whose local time in `zone` is >= the wall-clock `naive` (see the module docstring)."""
	first = naive.replace(tzinfo=zone, fold=0).astimezone(UTC)
	if first.astimezone(zone).replace(tzinfo=None) == naive:
		return first  # exists; fold=0 is the first pass of a repeated time
	# `naive` lies in a spring-forward gap: the answer is the instant of the change, found between the two readings.
	low = naive.replace(tzinfo=zone, fold=1).astimezone(UTC)
	high = first
	after = high.astimezone(zone).utcoffset()
	while high - low > timedelta(seconds=1):
		mid = low + (high - low) // 2
		if mid.astimezone(zone).utcoffset() == after:
			high = mid
		else:
			low = mid
	return high


def local_date(zone, instant):
	"""Return the local calendar date in `zone` of a UTC instant."""
	return instant.astimezone(zone).date()


def window_to_utc(zone, day, start, end):
	"""Convert the wall-clock window `[start, end)` of local `day` to a UTC interval `(start, end)` or None if empty.

	An `end` of 00:00 means midnight at the end of the day. Any other window with `end <= start`, or one swallowed whole
	by a spring-forward gap, gives None.
	"""
	if end == time(0, 0):
		end_naive = datetime.combine(day + timedelta(days=1), end)
	else:
		end_naive = datetime.combine(day, end)
	start_naive = datetime.combine(day, start)
	if end_naive <= start_naive:
		return None
	lo, hi = first_instant(zone, start_naive), first_instant(zone, end_naive)
	return (lo, hi) if hi > lo else None


def day_range(zone, range_start, range_end):
	"""Yield the local dates of `zone` from one day before `range_start` to one day after `range_end` (UTC instants)."""
	day = local_date(zone, range_start) - timedelta(days=1)
	last = local_date(zone, range_end) + timedelta(days=1)
	while day <= last:
		yield day
		day += timedelta(days=1)


def next_day_start(zone, day):
	"""Return the UTC instant at which the local date after `day` begins in `zone`."""
	return first_instant(zone, datetime.combine(day + timedelta(days=1), time(0, 0)))


__all__ = [
	"UTC",
	"day_range",
	"first_instant",
	"load_zone",
	"local_date",
	"next_day_start",
	"require_utc",
	"resolve_zone",
	"window_to_utc",
]
