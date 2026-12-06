"""The days of a rental calendar: which starts and which ends a visitor can pick. Pure Python: standard library and the
engine only, no Frappe.

The answer is exactly the one the booking gives. A start `t` is offered when some unit can take at least one
interval `[t, e)` that `rental.check_interval` accepts (an end on the step grid, not in a clock gap, between the
minimum and the maximum) and that `rental.free_units` would give a unit: the horizon and the past (start only), the
notice, the working windows at the start and at the last minute (option B), time off, busy time and the bookings with
their buffers. The rules are the engine's own (`slots._seats_left` for the time rules, the same endpoint rule, the same
horizon); the tests compare every answer with `free_units` on random cases.

Speed. A month at a 30 minute step is about 1500 starts, so nothing here calls the slot engine per candidate. Per unit
the working windows are expanded once. Once an interval is blocked by a booking, time off or busy time, every longer
one from the same start is blocked too (the blocked range only grows with the end), so for a start only the FIRST end
that satisfies the endpoint rule has to be tried, and the ends of a given start are listed until the first conflict.
"""

from bisect import bisect_right
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from foss_booking.engine.rental import always, check_settings, wall_instants
from foss_booking.engine.slots import _seats_left, expand_windows
from foss_booking.engine.tz import first_instant, load_zone, local_date, next_day_start, require_utc

MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)


class _Unit:
	"""One unit (a Resource of the engine) with its working windows expanded for the span that is asked about."""

	def __init__(self, spec, rules, now, zone, low, high):
		self.spec, self.now = spec, now
		own = spec.rules or rules
		self.rules = replace(own, horizon_days=None, daily_limit=None)
		self.horizon_end = (
			None
			if own.horizon_days is None
			else next_day_start(zone, local_date(zone, now) + timedelta(days=min(own.horizon_days, 36500)))
		)
		self.windows = (
			None if spec.schedule == always(spec.schedule.zone) else expand_windows(spec.schedule, low, high)
		)
		self.lows = [begin for begin, _ in self.windows or ()]
		self.opens = [
			begin + MINUTE for begin in self.lows
		]  # the first end that can follow the start of a window

	def inside(self, instant):
		if self.windows is None:
			return True
		index = bisect_right(self.lows, instant) - 1
		return index >= 0 and instant < self.windows[index][1]

	def start_ok(self, start):
		"""The rules that look at the start only: not in the past, inside the horizon, inside a working window."""
		if start < self.now or (self.horizon_end is not None and start >= self.horizon_end):
			return False
		return self.inside(start)

	def end_ok(self, end):
		"""Option B: the last minute of the rental lies inside a working window."""
		return self.inside(end - MINUTE)

	def next_open(self, end):
		"""The earliest end after a refused `end` that the endpoint rule can accept, or None (no later window)."""
		index = bisect_right(self.opens, end)
		return self.opens[index] if index < len(self.opens) else None

	def free(self, start, end):
		"""Notice, time off, busy time, the bookings with their buffers: the engine's rules for `[start, end)`. Once
		false for an end it is false for every later end of the same start."""
		minutes = int((end - start).total_seconds() // 60)
		return (
			_seats_left(self.spec, replace(self.rules, duration=minutes, step=minutes), start, self.now, None)
			> 0
		)

	def takes(self, start, end):
		"""The same answer as `rental.free_units` gives for this one unit."""
		return self.start_ok(start) and self.end_ok(end) and self.free(start, end)


class Days:
	"""Starts and ends of a rental product for the days around `[low, high)` (aware UTC instants).

	`rules`: the engine `Rules` of the product (notice, buffers, horizon); `resources`: the engine `Resource`s whose
	schedule is the real one (`rental.always(zone)` for none), with their bookings, time off and busy time; `zone`: the
	business zone (name); `min_hours`, `max_hours` (empty or 0 = the cap) and `step_minutes` are the product's rental
	fields, checked by `rental.check_settings`. Every start that is asked about lies in `[low, high)`; the working
	windows are expanded for it and for the longest rental after it."""

	def __init__(self, rules, resources, now, zone, min_hours, max_hours, step_minutes, low, high):
		self.now = require_utc(now, "now")
		self.zone = load_zone(zone) if isinstance(zone, str) else zone
		maximum = check_settings(min_hours, max_hours, step_minutes)
		self.step = step_minutes
		self.shortest, self.longest = timedelta(hours=min_hours), timedelta(hours=maximum)
		low, high = require_utc(low, "low") - 2 * DAY, require_utc(high, "high") + self.longest + 2 * DAY
		self.units = [
			_Unit(spec, rules, self.now, self.zone, low, high)
			for spec in sorted(resources, key=lambda s: (s.sort_order, s.id))
		]

	# --- the grid of wall-clock times ------------------------------------------------------------------------------

	def _grid(self, instant):
		"""The instants, ascending, of the step grid at or after `instant`: wall-clock times of the business zone that
		are multiples of the step from local midnight, none in a clock gap, the first pass of a repeated hour (the form
		takes that one too)."""
		local = instant.astimezone(self.zone)
		day = local.date()
		index = -(-(local.hour * 60 + local.minute + bool(local.second or local.microsecond)) // self.step)
		while True:
			while index * self.step < 1440:
				found = wall_instants(
					self.zone, datetime.combine(day, time()) + timedelta(minutes=index * self.step)
				)
				if found and found[0] >= instant:
					yield found[0]
				index += 1
			day, index = day + DAY, 0

	def _ends(self, unit, lower, limit):
		"""The ends in `[lower, limit]` on the grid that satisfy the endpoint rule of the unit, ascending. A closed
		night or weekend is jumped over, not walked."""
		cursor = lower
		while cursor is not None and cursor <= limit:
			for end in self._grid(cursor):
				if end > limit:
					return
				if unit.end_ok(end):
					yield end
				else:
					cursor = unit.next_open(end)
					break

	# --- starts ----------------------------------------------------------------------------------------------------

	def _can_start(self, start):
		"""Whether some unit can take at least one interval that starts at `start`."""
		for unit in self.units:
			if not unit.start_ok(start):
				continue
			# the first end that the endpoint rule allows decides: a longer one is blocked wherever it is
			end = next(self._ends(unit, start + self.shortest, start + self.longest), None)
			if end is not None and unit.free(start, end):
				return True
		return False

	def starts(self, year, month):
		"""`{iso local date: [start instants]}` of a month of the business zone: the starts a visitor can pick."""
		found, day = {}, date(year, month, 1)
		while day.month == month:
			times = []
			for minute in range(0, 1440, self.step):
				wall = wall_instants(self.zone, datetime.combine(day, time()) + timedelta(minutes=minute))
				if wall and self._can_start(wall[0]):
					times.append(wall[0])
			if times:
				found[day.isoformat()] = times
			day += DAY
		return found

	# --- ends ------------------------------------------------------------------------------------------------------

	def ends(self, start, year, month):
		"""`{iso local date: [end instants]}` of a month of the business zone: the ends a visitor can pick for `start`
		(an instant of `starts`); empty when that start is not possible."""
		start = require_utc(start, "start")
		following = date(year + month // 12, month % 12 + 1, 1)
		first = first_instant(self.zone, datetime(year, month, 1))
		low = max(start + self.shortest, first)
		limit = min(
			start + self.longest, first_instant(self.zone, datetime.combine(following, time())) - MINUTE
		)
		found = set()
		for unit in self.units:
			if not unit.start_ok(start):
				continue
			for end in self._ends(unit, low, limit):
				if not unit.free(start, end):
					break
				found.add(end)
		days = {}
		for end in sorted(found):
			days.setdefault(end.astimezone(self.zone).date().isoformat(), []).append(end)
		return days


__all__ = ["Days"]
