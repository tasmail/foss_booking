"""Time zone helpers of the slot engine. Standard library only (`zoneinfo`), no Frappe.

DST policy (plan 2.1, step 3). A working window is a wall-clock interval `[from, to)` on a local date of the schedule
zone. It is converted to EXACTLY the set of UTC instants whose local time lies inside it, as a list of UTC intervals
(one per stretch of constant UTC offset, touching intervals merged):

- Spring forward (a gap of non-existent local times): the gap has no instants, so a window that crosses it is shorter
  in wall-clock terms, a window inside the gap is empty, and a non-existent local time is never offered.
- Fall back (a repeated hour): a window that contains the whole repeated hour covers both passes (one hour longer in
  real time, one merged interval). A window that starts, ends or lies INSIDE the repeated hour covers only the passes
  whose local time is inside it, so it may give two separate intervals (for example 03:30-04:30 on the day Kyiv falls
  back gives 03:30-04:00 at +03:00 and 03:30-04:30 at +02:00); the 03:00-03:30 second pass is outside and is not offered.
- The intervals partition the UTC timeline: the same instant is never offered twice.
- Candidate starts are produced by stepping in UTC from the start of each interval, so a window never shifts in the
  middle, and a service never spans a gap between two intervals.

Naive datetimes here are wall-clock values of a zone; aware datetimes are UTC instants.
"""

from datetime import datetime, time, timedelta, timezone
from itertools import pairwise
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
		mid = low + timedelta(seconds=int((high - low).total_seconds()) // 2)
		if mid.astimezone(zone).utcoffset() == after:
			high = mid
		else:
			low = mid
	return high


def local_date(zone, instant):
	"""Return the local calendar date in `zone` of a UTC instant."""
	return instant.astimezone(zone).date()


def _segments(zone, low, high):
	"""Split the UTC range `[low, high)` into `(start, end, offset)` stretches of constant UTC offset."""
	step = timedelta(hours=6)
	points = [low]
	while points[-1] + step < high:
		points.append(points[-1] + step)
	points.append(high)
	result, seg_start = [], low
	for before, after in pairwise(points):
		offset = seg_start.astimezone(zone).utcoffset()
		if after.astimezone(zone).utcoffset() != offset:
			lo, hi = (
				before,
				after,
			)  # the change lies in (before, after]; find the first instant with the new offset
			while hi - lo > timedelta(seconds=1):
				mid = lo + timedelta(seconds=int((hi - lo).total_seconds()) // 2)
				if mid.astimezone(zone).utcoffset() == offset:
					lo = mid
				else:
					hi = mid
			result.append((seg_start, hi, offset))
			seg_start = hi
	result.append((seg_start, high, seg_start.astimezone(zone).utcoffset()))
	return result


def window_to_utc(zone, day, start, end):
	"""Convert the wall-clock window `[start, end)` of local `day` to the list of UTC intervals `(start, end)` of the
	instants whose local time lies inside it (see the module docstring); the list is empty for a window swallowed
	whole by a spring-forward gap.

	An `end` of 00:00 means midnight at the end of the day. Any other window with `end <= start` (including one that
	crosses midnight, such as 22:00-02:00) raises `ValueError`: split it into two windows.
	"""
	if end == time(0, 0):
		end_naive = datetime.combine(day + timedelta(days=1), end)
	else:
		end_naive = datetime.combine(day, end)
	start_naive = datetime.combine(day, start)
	if end_naive <= start_naive:
		raise ValueError(f"a window must end after it starts and within its day: {start}-{end}")
	margin = timedelta(hours=15)  # larger than any UTC offset
	low = start_naive.replace(tzinfo=UTC) - margin
	high = end_naive.replace(tzinfo=UTC) + margin
	found = []
	for seg_start, seg_end, offset in _segments(zone, low, high):
		shift = offset
		local_lo = max(start_naive, (seg_start + shift).replace(tzinfo=None))
		local_hi = min(end_naive, (seg_end + shift).replace(tzinfo=None))
		if local_hi > local_lo:
			found.append((local_lo.replace(tzinfo=UTC) - shift, local_hi.replace(tzinfo=UTC) - shift))
	merged = []
	for lo, hi in found:
		if merged and lo <= merged[-1][1]:
			merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
		else:
			merged.append((lo, hi))
	return merged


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
