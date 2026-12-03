"""The pure part of "Preview slots": plain values in, the offered slots of one business-zone day out (plan 8, M2).

It only calls the M1 engine (`get_slots`); nothing is written anywhere. `foss_booking.online_booking.preview` loads
the values from the database and calls `preview`. Times with no zone are wall-clock values of the schedule's zone
(time off) or UTC (bookings, busy intervals).
"""

from datetime import datetime, time, timedelta

from foss_booking.engine import Booked, Rules, Schedule, Specialist, get_slots
from foss_booking.engine.tz import UTC, first_instant, load_zone, next_day_start
from foss_booking.rules import ENGINE_MODES, WEEKDAYS, parse_date, parse_datetime, parse_time

OVERRIDE_KEYS = ("buffer_before", "buffer_after", "min_notice", "horizon_days", "daily_limit")


def _utc(value):
	return parse_datetime(value).replace(tzinfo=UTC)


def schedule_of(data):
	"""Build the engine `Schedule` from `{"zone", "weekly": [(day name, from, to)], "overrides": [(date,
	unavailable, from, to)], "closed_days": [date]}`."""
	weekly = tuple(
		(WEEKDAYS.index(day), parse_time(start), parse_time(end)) for day, start, end in data["weekly"]
	)
	overrides = {}
	for day, unavailable, start, end in data["overrides"]:
		rows = overrides.setdefault(parse_date(day), [])
		if not unavailable:
			rows.append((parse_time(start), parse_time(end)))
	return Schedule(
		zone=data["zone"],
		weekly=weekly,
		overrides={day: tuple(rows) for day, rows in overrides.items()},
		closed_days=frozenset(parse_date(day) for day in data["closed_days"]),
	)


def time_off_utc(zone, rows):
	"""Convert time off rows `(from, to, all_day)`, wall-clock in the schedule zone, to UTC intervals. An all-day row
	covers the whole dates from the first to the last one, inclusive."""
	zone = load_zone(zone)
	result = []
	for start, end, all_day in rows:
		start, end = parse_datetime(start), parse_datetime(end)
		if all_day:
			start = datetime.combine(start.date(), time(0, 0))
			end = datetime.combine(end.date() + timedelta(days=1), time(0, 0))
		result.append((first_instant(zone, start), first_instant(zone, end)))
	return tuple(result)


def _rules(base, override):
	"""The event type's rules with the non-zero values of a per-specialist override (0 = use the event type's)."""
	values = {key: override.get(key) for key in OVERRIDE_KEYS if override.get(key)}
	if not values:
		return None
	return Rules(
		duration=base.duration,
		step=base.step,
		buffers_may_overlap_time_off=base.buffers_may_overlap_time_off,
		**{
			"buffer_before": base.buffer_before,
			"buffer_after": base.buffer_after,
			"min_notice": base.min_notice,
			"horizon_days": base.horizon_days,
			"daily_limit": base.daily_limit,
			**values,
		},
	)


def base_rules(event, may_overlap_time_off=False):
	"""The engine `Rules` of an event type given as the `event` dict of `preview`."""
	return Rules(
		duration=event["duration"],
		step=event["step"],
		buffer_before=event.get("buffer_before") or 0,
		buffer_after=event.get("buffer_after") or 0,
		min_notice=event.get("min_notice") or 0,
		horizon_days=event.get("horizon_days") or None,
		daily_limit=event.get("daily_limit") or None,
		buffers_may_overlap_time_off=bool(may_overlap_time_off),
	)


def engine_specialists(base, people):
	"""The engine `Specialist`s of the `members` dicts of `preview`, in the given order (their sort order)."""
	result = []
	for order, member in enumerate(people):
		schedule = schedule_of(member["schedule"])
		result.append(
			Specialist(
				id=member["id"],
				schedule=schedule,
				sort_order=order,
				capacity=member.get("capacity") or 1,
				time_off=time_off_utc(schedule.zone, member.get("time_off", ())),
				busy=tuple((_utc(a), _utc(b)) for a, b in member.get("busy", ())),
				bookings=tuple(
					Booked(_utc(a), _utc(b), _utc(c) if c else None, _utc(d) if d else None)
					for a, b, c, d in member.get("bookings", ())
				),
				rules=_rules(base, member.get("override") or {}),
			)
		)
	return result


def preview(
	event, members, business_zone, day, now, visitor_zone=None, may_overlap_time_off=False, only=None
):
	"""Return the slots of the business-zone date `day` as a list of dicts.

	`event`: `{"assignment", "duration", "step", "buffer_before", "buffer_after", "min_notice", "horizon_days",
	"daily_limit"}`. `members`: one dict per specialist of the event type, in sort order: `{"id", "capacity",
	"schedule", "time_off", "bookings": [(start, end, blocked_start, blocked_end)], "busy": [(start, end)],
	"override": {...}}`. `only`: the one specialist a "Customer chooses" service is previewed for. `now`: aware UTC.
	Each slot: `start` (business zone, "YYYY-MM-DD HH:MM"), `start_visitor` (visitor zone or None), `start_utc`
	(ISO), `specialists` (ids), `seats_left`."""
	zone = load_zone(business_zone)
	day = parse_date(day)
	base = base_rules(event, may_overlap_time_off)
	mode = ENGINE_MODES[event["assignment"]]
	people = [m for m in members if only is None or m["id"] == only] if mode == "single" else members
	engine_people = engine_specialists(base, people)
	start = first_instant(zone, datetime.combine(day, time(0, 0)))
	slots = get_slots(base, engine_people, mode, now, start, next_day_start(zone, day), business_zone)
	visitor = load_zone(visitor_zone) if visitor_zone else None
	return [
		{
			"start": slot.start.astimezone(zone).strftime("%Y-%m-%d %H:%M"),
			"start_visitor": slot.start.astimezone(visitor).strftime("%Y-%m-%d %H:%M") if visitor else None,
			"start_utc": slot.start.isoformat(),
			"specialists": list(slot.specialists),
			"seats_left": slot.seats_left,
		}
		for slot in slots
	]
