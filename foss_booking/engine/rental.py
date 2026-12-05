"""Rental by the hour: the interval a customer picks (start and end, wall clock in the business zone) and who can take
it. Pure Python: standard library and the engine only, no Frappe.

Time. The customer enters two wall-clock times in the business zone. Both are resolved with the same policy as the
rest of the engine (`foss_booking.engine.tz`):
- a wall time in a spring-forward gap does not exist: refused, for the start AND for the end;
- a wall time in the repeated autumn hour exists twice: the FIRST pass is taken unless the caller says the second one
  (`start_second`, `end_second`); the result says that the time was ambiguous, so the form can show the offset and ask;
- billed and blocked time is real elapsed time (the UTC difference): 12:00 to 12:00 the next day over the spring
  change is 23 h.

Availability. `get_slots` needs the whole service inside ONE working window, which a multi-day rental never is. So the
engine is asked with a CLONE of every unit whose schedule is round the clock (only time off, busy time, bookings with
their buffers and the notice are checked there; `range_end` is the end of the rental, so the window covers the whole
span), and the real schedule is applied by a separate rule, option B: the START and the LAST MINUTE of the rental
(`end - 1 min`) must each lie inside a working window (hand-over needs staff); the unit stays held in between, nights
and weekends included. A unit with no schedule is `always(zone)` and has no such limit. The horizon limits the START
only (the engine's own horizon would cut the window and refuse a rental that starts inside it and ends after it).
"""

from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta

from foss_booking.engine.slots import Schedule, expand_windows, get_slots
from foss_booking.engine.tz import UTC, load_zone, local_date, next_day_start, require_utc
from foss_booking.rules import RuleError

MAX_HOURS = 744  # 31 days: the longest rental
MAX_STEP = 1440
CELL = 5  # minutes, the unit of the cell table (see `rules.CELL`)
MAX_BLOCKED_MINUTES = (
	9600 * CELL - CELL
)  # what one booking may block: `booking_core.logic.MAX_CELLS` cells, one off the grid
CAP_DAYS = MAX_BLOCKED_MINUTES // 1440

MSG_NO_START = "The start time does not exist (the clocks change then). Choose another time."
MSG_NO_END = "The end time does not exist (the clocks change then). Choose another time."
MSG_START_STEP = "The start time must be on a {step}-minute step."
MSG_END_STEP = "The end time must be on a {step}-minute step."
MSG_BAD_START = "Enter a valid start date and time."
MSG_BAD_END = "Enter a valid end date and time."
MSG_ENDS_BEFORE = "The end must be after the start."
MSG_TOO_SHORT = "The rental is shorter than the minimum of {hours} h."
MSG_TOO_LONG = "The rental is longer than the maximum of {hours} h."
MSG_SET_WHOLE = "Minimum hours and the step must be whole numbers."
MSG_SET_MIN = "Minimum hours must be at least 1."
MSG_SET_STEP = "The step must be a multiple of {cell} minutes, up to a day."
MSG_SET_MAX = "Maximum hours must be a whole number up to {hours}."
MSG_SET_ORDER = "Maximum hours must not be below the minimum."
MSG_PAST = "The start must be in the future."
MSG_TOO_FAR = "The start is too far ahead to be booked."
MSG_NO_COLLECTIVE = "A rental cannot be assigned to all resources at once."
MSG_CAP = "The longest rental and the buffers together must fit in {days} days."
MSG_END_REQUIRED = "Choose the end of the rental."
MSG_END_FOR_APPOINTMENT = "This service has a fixed duration: there is no end to choose."
MSG_ITEM_USED = "The item {item} already has the booking offer {offer}."
MSG_ITEM_REQUIRED = "A rental offer needs an Item: choose the Item that is rented out."
MSG_ITEM_STOCK = "The item {item} is kept in stock: a rental item must be a non-stock item."
MSG_MODE_LOCKED = "The booking mode cannot be changed while the service has open bookings."
BY_END = {
	"start": {"gap": MSG_NO_START, "step": MSG_START_STEP, "bad": MSG_BAD_START},
	"end": {"gap": MSG_NO_END, "step": MSG_END_STEP, "bad": MSG_BAD_END},
}


class RentalError(RuleError):
	"""A refused interval or setting (a `RuleError`, so the Desk and the booking core show it translated). `code` names
	the reason, `template` is a `MSG_*` constant and `params` fill it."""

	def __init__(self, code, template, **params):
		super().__init__(template, **params)
		self.code = code


@dataclass(frozen=True)
class Interval:
	"""A checked rental interval: UTC instants, real elapsed `minutes`, and whether the wall time of the start or the
	end was in the repeated autumn hour (so the form shows the offset and may ask which pass)."""

	start: datetime
	end: datetime
	minutes: int
	start_ambiguous: bool = False
	end_ambiguous: bool = False


# --- wall clock -----------------------------------------------------------------------------------------------------


def wall_instants(zone, naive):
	"""The UTC instants whose local time in `zone` is exactly the wall-clock `naive`, earliest first: none in a
	spring-forward gap, two in the repeated autumn hour, otherwise one."""
	found = []
	for fold in (0, 1):
		instant = naive.replace(tzinfo=zone, fold=fold).astimezone(UTC)
		if instant.astimezone(zone).replace(tzinfo=None) == naive and instant not in found:
			found.append(instant)
	return tuple(sorted(found))


def resolve_wall(zone, naive, second_pass=False, which="start"):
	"""`(instant, ambiguous)` of a wall-clock time: refused (`RentalError` code `no_such_time`) in a gap, the first pass
	of a repeated hour unless `second_pass`."""
	found = wall_instants(zone, naive)
	if not found:
		raise RentalError("no_such_time", BY_END[which]["gap"], which=which)
	if len(found) == 2:
		return found[1 if second_pass else 0], True
	return found[0], False


def on_step(naive, step_minutes):
	"""True when a wall-clock time is a whole minute on the grid of `step_minutes` counted from local midnight."""
	return (
		naive.second == 0 and naive.microsecond == 0 and (naive.hour * 60 + naive.minute) % step_minutes == 0
	)


# --- ONE check for the form and for `book` --------------------------------------------------------------------------


def check_settings(min_hours, max_hours, step_minutes):
	"""The rental fields of a product: whole `min_hours` >= 1, `max_hours` (empty or 0 = the cap of 744 h) not below the
	minimum and not above 744, `step_minutes` a multiple of 5 up to a day. Returns the effective maximum."""
	for value in (min_hours, step_minutes):
		if not isinstance(value, int) or isinstance(value, bool):
			raise RentalError("settings", MSG_SET_WHOLE)
	if min_hours < 1:
		raise RentalError("settings", MSG_SET_MIN)
	if step_minutes < CELL or step_minutes > MAX_STEP or step_minutes % CELL:
		raise RentalError("settings", MSG_SET_STEP, cell=CELL)
	if max_hours is None or (type(max_hours) is int and max_hours == 0):
		maximum = MAX_HOURS
	elif not isinstance(max_hours, int) or isinstance(max_hours, bool) or not 0 < max_hours <= MAX_HOURS:
		raise RentalError("settings", MSG_SET_MAX, hours=MAX_HOURS)
	else:
		maximum = max_hours
	if maximum < min_hours:
		raise RentalError("settings", MSG_SET_ORDER)
	return maximum


def check_product(assignment, min_hours, max_hours, step_minutes, buffer_before=0, buffer_after=0):
	"""The ONE rule for the rental fields of a service, used by the Desk form: not a collective service, the settings of
	`check_settings`, and the longest rental with both buffers within the cell cap of one booking. Returns the
	effective maximum hours."""
	if assignment == "Collective":
		raise RentalError("collective", MSG_NO_COLLECTIVE)
	maximum = check_settings(min_hours, max_hours, step_minutes)
	if maximum * 60 + (buffer_before or 0) + (buffer_after or 0) > MAX_BLOCKED_MINUTES:
		raise RentalError("cap", MSG_CAP, days=CAP_DAYS)
	return maximum


def loosest_horizon(product_days, row_days=()):
	"""The horizon (days) that never refuses a start any unit would accept: each unit has its own override (non-zero) or
	the product's (empty or 0 = no limit); the loosest of them, `None` when any unit has no limit."""
	effective = [(days or product_days or None) for days in (row_days or [None])]
	return None if None in effective else max(effective)


def check_span(start, end, now, zone, max_hours, horizon_days, structural=False):
	"""The cheap checks of a requested interval on UTC instants, made BEFORE anything is read from the database: it ends
	after it starts, is not longer than the maximum (empty or 0 = 744 h, the cap), the start is not in the past and not
	beyond the booking horizon (`horizon_days` None = no limit). `structural` keeps only the first two (staff booking
	with an override skips notice, horizon and the past, as for an appointment). Raises `RentalError`."""
	start, end, now = require_utc(start, "start"), require_utc(end, "end"), require_utc(now, "now")
	if end <= start:
		raise RentalError("ends_before", MSG_ENDS_BEFORE)
	longest = min(max_hours or MAX_HOURS, MAX_HOURS)
	if (end - start) > timedelta(hours=longest):
		raise RentalError("too_long", MSG_TOO_LONG, hours=longest)
	if structural:
		return
	if start < now:
		raise RentalError("past", MSG_PAST)
	if horizon_days is not None:
		zone = load_zone(zone) if isinstance(zone, str) else zone
		if start >= next_day_start(zone, local_date(zone, now) + timedelta(days=min(horizon_days, 36500))):
			raise RentalError("too_far", MSG_TOO_FAR)


def check_interval(
	zone, start_naive, end_naive, min_hours, max_hours, step_minutes, start_second=False, end_second=False
):
	"""The ONE rule for a requested interval, used by the Desk form and by `book`. `zone` is the business zone (name or
	`ZoneInfo`), the times are naive wall-clock values in it. Returns an `Interval`, or raises `RentalError`:
	`bad_time` (not a naive datetime), `not_on_step`, `no_such_time` (start or end in a gap), `ends_before`, `too_short`, `too_long`."""
	zone = load_zone(zone) if isinstance(zone, str) else zone
	maximum = check_settings(min_hours, max_hours, step_minutes)
	for which, naive in (("start", start_naive), ("end", end_naive)):
		if (
			not isinstance(naive, datetime) or naive.tzinfo is not None
		):  # a wall-clock time has no zone of its own
			raise RentalError("bad_time", BY_END[which]["bad"], which=which)
	for which, naive in (("start", start_naive), ("end", end_naive)):
		if not on_step(naive, step_minutes):
			raise RentalError("not_on_step", BY_END[which]["step"], which=which, step=step_minutes)
	start, start_ambiguous = resolve_wall(zone, start_naive, start_second, "start")
	end, end_ambiguous = resolve_wall(zone, end_naive, end_second, "end")
	if end <= start:
		raise RentalError("ends_before", MSG_ENDS_BEFORE)
	minutes = int((end - start).total_seconds() // 60)
	if minutes < min_hours * 60:
		raise RentalError("too_short", MSG_TOO_SHORT, hours=min_hours)
	if minutes > maximum * 60:
		raise RentalError("too_long", MSG_TOO_LONG, hours=maximum)
	return Interval(start, end, minutes, start_ambiguous, end_ambiguous)


# --- who can take it ------------------------------------------------------------------------------------------------


def always(zone):
	"""A round-the-clock schedule in `zone` (a unit with no schedule, and the clone the engine is asked with)."""
	return Schedule(zone, weekly=tuple((day, time(0, 0), time(0, 0)) for day in range(7)))


def endpoints_ok(schedule, start, end):
	"""Option B: the start instant and the last minute of the rental lie inside working windows of the schedule.
	A round-the-clock schedule always passes."""
	if schedule == always(schedule.zone):
		return True
	windows = expand_windows(schedule, start, end)

	def inside(instant):
		return any(low <= instant < high for low, high in windows)

	return inside(start) and inside(end - timedelta(minutes=1))


def _step_to(anchor, start):
	"""A step (minutes) that puts `start` on the grid `anchor + k * step` of the engine's candidates."""
	return int((start - anchor).total_seconds() // 60)


def free_units(rules, resources, now, start, end, business_zone):
	"""The ids, in sort order, of the units that can take `[start, end)` (UTC instants, whole minutes).

	`rules`: `Rules` of the product (its `duration` and `step` are ignored: the interval decides; notice, buffers and
	horizon apply, the daily limit does not). `resources`: `Resource`s whose `schedule` is the real one, or
	`always(zone)` for none. Equivalent to the engine's rules on the clone plus `endpoints_ok` and the horizon of the
	START. The caller has run `check_interval` first: there is no span cap here (the 744 h cap and the step grid are
	its rules)."""
	now, start, end = require_utc(now, "now"), require_utc(start, "start"), require_utc(end, "end")
	if end <= start or (end - start).total_seconds() % 60 or start.second or start.microsecond:
		raise ValueError("a rental is whole minutes and ends after it starts")
	duration = int((end - start).total_seconds() // 60)
	free = []
	for spec in sorted(resources, key=lambda s: (s.sort_order, s.id)):
		own = spec.rules or rules
		horizon = own.horizon_days
		if horizon is not None:
			zone = load_zone(business_zone)
			if start >= next_day_start(zone, local_date(zone, now) + timedelta(days=min(horizon, 36500))):
				continue
		# `start < now` is an early exit only: the engine refuses a past start by itself (notice counts from `now`)
		if start < now or not endpoints_ok(spec.schedule, start, end):
			continue
		clone_schedule = always(spec.schedule.zone)
		clone_rules = replace(spec.rules, horizon_days=None, daily_limit=None) if spec.rules else None
		window_start = next(
			low for low, high in expand_windows(clone_schedule, start, end) if low <= start < high
		)
		step = _step_to(window_start, start) or duration
		engine_rules = replace(rules, duration=duration, step=step, horizon_days=None, daily_limit=None)
		clone = replace(spec, schedule=clone_schedule, rules=clone_rules)
		slots = get_slots(engine_rules, [clone], "single", now, start, end, business_zone)
		if any(slot.start == start for slot in slots):
			free.append(spec.id)
	return tuple(free)


__all__ = [
	"MAX_HOURS",
	"Interval",
	"RentalError",
	"always",
	"check_interval",
	"check_product",
	"check_settings",
	"check_span",
	"endpoints_ok",
	"free_units",
	"loosest_horizon",
	"on_step",
	"resolve_wall",
	"wall_instants",
]
