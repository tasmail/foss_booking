"""The answer of `foss_booking.pages.api.rental_days`: the starts and ends of a rental product for a month, as UTC
instants, from the engine (`engine/rental_days.py`). Pure Python, no Frappe: the caller loads the context
(`booking_core.loader.load_context`) over `window(...)` and passes it in.

No personal data is in it: instants, the business zone name and the rental fields of the product."""

from datetime import date, datetime, time, timedelta

from foss_booking.engine import rental
from foss_booking.engine.rental_days import Days
from foss_booking.engine.tz import UTC, first_instant, load_zone, local_date

MAX_MONTHS = 24  # how far ahead a product with no horizon shows months
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def stamp(instant):
	"""An aware instant as `2026-12-07T06:00:00Z`."""
	return instant.astimezone(UTC).strftime(STAMP)


def parse_stamp(value):
	"""An instant of `stamp` as an aware UTC datetime, else None."""
	try:
		return datetime.strptime(value, STAMP).replace(tzinfo=UTC) if isinstance(value, str) else None
	except ValueError:
		return None


def _month_index(year, month):
	return year * 12 + month - 1


def _key(index):
	return f"{index // 12:04d}-{index % 12 + 1:02d}"


def months(event, zone, now):
	"""`(first, last)` month indexes shown for the product: this month of the business zone up to the month of the
	loosest booking horizon of its units, at most `MAX_MONTHS` ahead."""
	today = local_date(load_zone(zone), now)
	first = _month_index(today.year, today.month)
	horizon = rental.loosest_horizon(event.horizon_days, [row.get("horizon_days") for row in event.resources])
	last = first + MAX_MONTHS
	if horizon is not None:
		end = today + timedelta(days=min(horizon, 36500))
		last = min(last, _month_index(end.year, end.month))
	return first, last


def _longest(event):
	return rental.check_settings(event.rental_min_hours or 1, event.rental_max_hours, event.slot_step_minutes)


def window(zone, year, month, start=None):
	"""`(low, high)`: the instants a month asks about, widened to the start of its ends when there is one. The
	longest rental after the last of them is left to the caller (`loosest` and the buffers of `load_context`)."""
	zone = load_zone(zone)
	following = _month_index(year, month) + 1
	low = first_instant(zone, datetime(year, month, 1))
	high = first_instant(zone, datetime.combine(date(following // 12, following % 12 + 1, 1), time()))
	return (min(low, start), high) if start else (low, high)


def load_range(event, zone, year, month, start=None):
	"""`(low, high)` to load the bookings over for `answer`: the month (and the start of its ends) plus the longest
	rental after its last start."""
	low, high = window(zone, year, month, start)
	return low, high + timedelta(hours=_longest(event))


def shell(event, zone, year, month, start, now):
	"""The answer for a month with no days: the zone, the shown range and the rental fields of the product."""
	first, last = months(event, zone, now)
	return {
		"zone": zone,
		"month": f"{year:04d}-{month:02d}",
		"first": _key(first),
		"last": _key(last),
		"step": event.slot_step_minutes,
		"min_hours": event.rental_min_hours or 1,
		"max_hours": _longest(event),
		"ends" if start else "starts": {},
	}


def wanted(event, zone, year, month, start, now):
	"""Whether the month can have days: it is in the shown range and, with a `start`, that start is not in the past and
	lies at most the longest rental before the end of the month. Checked before anything is loaded, so a guest cannot
	make the server read years of bookings."""
	first, last = months(event, zone, now)
	if not first <= _month_index(year, month) <= last:
		return False
	if start is None:
		return True
	low, high = window(zone, year, month)
	return max(now, low - timedelta(hours=_longest(event))) <= start < high


def answer(context, year, month, start, now):
	"""The JSON answer for a month: `starts` is `{local date: [instants]}` of the business zone; with `start` (an
	instant of those starts) `ends` is the same for the ends that start can have in the month, instead of the starts.
	A month outside the shown range has no days. `context` is a loaded `Context` of the product."""
	event = context.event
	step = event.slot_step_minutes
	minimum = event.rental_min_hours or 1
	maximum = _longest(event)
	reply = shell(event, context.zone, year, month, start, now)
	if not context.resources or not wanted(event, context.zone, year, month, start, now):
		return reply
	low, high = window(context.zone, year, month, start)
	days = Days(context.rules, context.resources, now, context.zone, minimum, maximum, step, low, high)
	found = days.ends(start, year, month) if start else days.starts(year, month)
	reply["ends" if start else "starts"] = {day: [stamp(i) for i in at] for day, at in found.items()}
	return reply
