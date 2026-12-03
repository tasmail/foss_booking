"""Availability expansion and slot calculation (plan 2.1). Pure Python: standard library only, no Frappe.

All times that cross the API are timezone-aware datetimes in UTC; all durations are whole minutes. The functions are
deterministic: the same input gives the same output. The DST policy is in `foss_booking.engine.tz`.

Rules per candidate start `s` of a specialist (service = `[s, s + duration)`, extended = `[s - buffer_before,
s + duration + buffer_after)`):
- the service lies inside a working window (weekly rows, replaced per date by an override, minus closed days);
- `s >= now + min_notice`; `s <` the start of the business-zone date `today + horizon_days + 1`;
- the service (or the extended range when `buffers_may_overlap_time_off` is off) does not touch time off;
- the extended range does not touch a busy interval (external busy time);
- fewer than `capacity` existing bookings overlap the extended range (their own blocked range already holds buffers);
- fewer than `daily_limit` bookings start on the same local date of the schedule zone.
Candidates step in UTC from the start of each merged window, so the grid never shifts.

Team modes: `single` (each specialist separately), `round_robin` (a slot is offered if ANY specialist is free; the
booking picks one with `pick_specialist`), `collective` (a slot is offered only if ALL specialists are free at once; the
candidates are generated inside the intersection of all their windows, each one then checks its own rules).
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from foss_booking.engine.tz import (
	UTC,
	day_range,
	load_zone,
	local_date,
	next_day_start,
	require_utc,
	window_to_utc,
)

MODES = ("single", "round_robin", "collective")
MAX_RANGE = timedelta(
	days=366
)  # the longest span of starts one call expands; a longer request is cut to this
_NEVER = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Rules:
	"""Rules of an event type, all in minutes except `horizon_days` (days).

	`duration` and `step` are positive; `min_notice`, the buffers, `daily_limit` and `horizon_days` must not be
	negative (`ValueError`). `daily_limit` None or 0 = no limit; `horizon_days` None = no horizon, 0 = today only
	(the business-zone date of `now`), 1 = today and tomorrow."""

	duration: int
	step: int
	buffer_before: int = 0
	buffer_after: int = 0
	min_notice: int = 0
	horizon_days: int | None = None
	daily_limit: int | None = None
	buffers_may_overlap_time_off: bool = False

	def __post_init__(self):
		if self.duration <= 0 or self.step <= 0:
			raise ValueError("duration and step must be positive minutes")
		for name in ("min_notice", "buffer_before", "buffer_after", "daily_limit", "horizon_days"):
			value = getattr(self, name)
			if value is not None and value < 0:
				raise ValueError(f"{name} must not be negative")


@dataclass(frozen=True)
class Schedule:
	"""Working time in the schedule's own IANA zone.

	`weekly`: tuples `(weekday, from_time, to_time)`, weekday 0 = Monday; several rows per day are merged.
	`overrides`: `{date: ((from_time, to_time), ...)}`; a date present here REPLACES the weekly rows of that date
	(an empty tuple = unavailable that day). `closed_days`: dates with no windows at all.
	"""

	zone: str
	weekly: tuple = ()
	overrides: dict = field(default_factory=dict)
	closed_days: frozenset = frozenset()


@dataclass(frozen=True)
class Booked:
	"""An active booking or unexpired hold, UTC instants. The blocked range includes the buffers applied at booking
	time and defaults to `[start, end)`. `start` decides the local date for the daily limit."""

	start: datetime
	end: datetime
	blocked_start: datetime | None = None
	blocked_end: datetime | None = None

	def __post_init__(self):
		for value in (self.start, self.end, self.blocked_start, self.blocked_end):
			if value is not None:
				require_utc(value, "Booked time")

	@property
	def blocked(self):
		return (self.blocked_start or self.start, self.blocked_end or self.end)


@dataclass(frozen=True)
class Specialist:
	"""A specialist for the engine. `time_off` and `busy` are tuples of `(start_utc, end_utc)`; `bookings` are
	`Booked`; `capacity` = seats per slot; `rules` optionally overrides buffers, notice, horizon, daily limit (the
	duration and step always come from the event type)."""

	id: str
	schedule: Schedule
	sort_order: int = 0
	capacity: int = 1
	time_off: tuple = ()
	busy: tuple = ()
	bookings: tuple = ()
	rules: Rules | None = None

	def __post_init__(self):
		for start, end in (*self.time_off, *self.busy):
			require_utc(start, "interval start")
			require_utc(end, "interval end")


@dataclass(frozen=True)
class Slot:
	"""An offered start (UTC) and the specialists free then, in sort order (one for `single`, the free candidates for
	`round_robin`, all for `collective`). `seats_left` = free seats: of that specialist for `single`, the largest among
	the candidates for `round_robin`, the smallest among all for `collective`."""

	start: datetime
	specialists: tuple
	seats_left: int = 1


def _overlap(a_start, a_end, b_start, b_end):
	return a_start < b_end and b_start < a_end


def merge_intervals(intervals):
	"""Return the sorted union of `(start, end)` intervals; touching intervals are merged. Empty ones are dropped."""
	merged = []
	for start, end in sorted(i for i in intervals if i[1] > i[0]):
		if merged and start <= merged[-1][1]:
			if end > merged[-1][1]:
				merged[-1] = (merged[-1][0], end)
		else:
			merged.append((start, end))
	return merged


def intersect_intervals(first, second):
	"""Return the intersection of two sorted merged interval lists."""
	result, i, j = [], 0, 0
	while i < len(first) and j < len(second):
		start, end = max(first[i][0], second[j][0]), min(first[i][1], second[j][1])
		if end > start:
			result.append((start, end))
		if first[i][1] < second[j][1]:
			i += 1
		else:
			j += 1
	return result


def expand_windows(schedule, range_start, range_end):
	"""Return the merged UTC windows `(start, end)` of a schedule that may touch `[range_start, range_end)`.

	Local dates are walked in the schedule's zone (one day of margin on both sides), so a window never depends on the
	booker's zone. Time off is NOT subtracted here (it is checked per candidate with the buffers)."""
	zone = load_zone(schedule.zone)
	weekly = {}
	for weekday, start, end in schedule.weekly:
		weekly.setdefault(weekday, []).append((start, end))
	windows = []
	for day in day_range(zone, range_start, range_end):
		if day in schedule.closed_days:
			continue
		rows = schedule.overrides[day] if day in schedule.overrides else weekly.get(day.weekday(), ())
		for start, end in rows:
			windows.extend(window_to_utc(zone, day, start, end))
	return merge_intervals(windows)


def _candidates(windows, rules, range_start, range_end):
	"""Yield start instants stepping `rules.step` minutes from each window start, service fully inside the window."""
	step, duration = timedelta(minutes=rules.step), timedelta(minutes=rules.duration)
	for w_start, w_end in windows:
		skip = 0
		if range_start > w_start:
			skip = -((w_start - range_start) // step)  # ceil((range_start - w_start) / step)
		start = w_start + skip * step
		while start + duration <= w_end and start < range_end:
			yield start
			start += step


def _seats_left(spec, rules, start, now, horizon_end):
	"""Return free seats (>= 1) when `start` is allowed for the specialist, otherwise 0. Rules: see module docstring."""
	if start < now + timedelta(minutes=rules.min_notice):
		return 0
	if horizon_end is not None and start >= horizon_end:
		return 0
	end = start + timedelta(minutes=rules.duration)
	ext_start = start - timedelta(minutes=rules.buffer_before)
	ext_end = end + timedelta(minutes=rules.buffer_after)
	off_start, off_end = (start, end) if rules.buffers_may_overlap_time_off else (ext_start, ext_end)
	if any(_overlap(off_start, off_end, a, b) for a, b in spec.time_off):
		return 0
	if any(_overlap(ext_start, ext_end, a, b) for a, b in spec.busy):
		return 0
	left = spec.capacity - sum(1 for b in spec.bookings if _overlap(ext_start, ext_end, *b.blocked))
	if left <= 0:
		return 0
	if rules.daily_limit:
		zone = load_zone(spec.schedule.zone)
		day = local_date(zone, start)
		if sum(1 for b in spec.bookings if local_date(zone, b.start) == day) >= rules.daily_limit:
			return 0
	return left


def _effective_rules(base, spec):
	if spec.rules is None:
		return base
	return replace(spec.rules, duration=base.duration, step=base.step)


def get_slots(rules, specialists, mode, now, range_start, range_end, business_zone):
	"""Return the offered `Slot`s with start in `[range_start, range_end)`, sorted by start (then sort order).

	`rules.duration`/`rules.step` are minutes; `now`, `range_start`, `range_end` are aware datetimes (converted to
	UTC). The range is cut to start no earlier than `now`, to end no later than the latest horizon of the specialists
	(when all have one) and to span at most `MAX_RANGE` (366 days), so a huge range is cheap and never overflows; `business_zone` is the IANA zone whose date `today` defines the booking horizon. `specialists` are the
	candidates: for `single` each one is listed separately (the caller passes the one the customer chose, or several to
	list all); for the team modes they are the team. Unknown `mode` raises `ValueError`.
	"""
	if mode not in MODES:
		raise ValueError(f"unknown mode: {mode!r}")
	now, range_start, range_end = (
		require_utc(now, "now"),
		require_utc(range_start, "range_start"),
		require_utc(range_end, "range_end"),
	)
	ordered = sorted(specialists, key=lambda s: (s.sort_order, s.id))
	horizons = {}
	range_start = max(range_start, now)  # nothing can be offered in the past
	if range_end - range_start > MAX_RANGE:
		range_end = range_start + MAX_RANGE

	def horizon_end(days):
		if days is None:
			return None
		if days not in horizons:
			zone = load_zone(business_zone)
			horizons[days] = next_day_start(zone, local_date(zone, now) + timedelta(days=min(days, 36500)))
		return horizons[days]

	def seats(spec, start):
		eff = _effective_rules(rules, spec)
		return _seats_left(spec, eff, start, now, horizon_end(eff.horizon_days))

	ends = [horizon_end(_effective_rules(rules, s).horizon_days) for s in ordered]
	if ends and None not in ends:
		range_end = min(range_end, max(ends))  # no specialist offers anything beyond its horizon
	windows = {s.id: expand_windows(s.schedule, range_start, range_end) for s in ordered}
	found = {}  # start -> {specialist id: seats}
	if mode == "collective":
		common = None
		for spec in ordered:
			common = windows[spec.id] if common is None else intersect_intervals(common, windows[spec.id])
		for start in _candidates(common or [], rules, range_start, range_end):
			free = {spec.id: seats(spec, start) for spec in ordered}
			if all(free.values()):
				found[start] = free
	else:
		for spec in ordered:
			for start in _candidates(windows[spec.id], rules, range_start, range_end):
				if free := seats(spec, start):
					found.setdefault(start, {})[spec.id] = free
	result = []
	for start in sorted(found):
		free = found[start]
		ids = tuple(s.id for s in ordered if s.id in free)
		if mode == "single":
			result.extend(Slot(start, (i,), free[i]) for i in ids)
		elif mode == "collective":
			result.append(Slot(start, ids, min(free.values())))
		else:
			result.append(Slot(start, ids, max(free.values())))
	return result


def pick_specialist(candidates, last_booked, sort_order=None):
	"""Round robin: return the id of the candidate booked LEAST recently.

	`candidates`: ids free for the slot; `last_booked`: `{id: start of the latest active booking of the event type
	(aware datetime) or None}`; a missing id or None counts as never booked (picked first). Ties go to the lowest
	`sort_order` (`{id: int}`, missing = 0), then to the id, so the result is deterministic. Empty input raises
	`ValueError`."""
	if not candidates:
		raise ValueError("no candidates")
	order = sort_order or {}
	return min(candidates, key=lambda c: (last_booked.get(c) or _NEVER, order.get(c, 0), c))


__all__ = [
	"MODES",
	"Booked",
	"Rules",
	"Schedule",
	"Slot",
	"Specialist",
	"expand_windows",
	"get_slots",
	"intersect_intervals",
	"merge_intervals",
	"pick_specialist",
]
