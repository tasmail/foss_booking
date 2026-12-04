"""The pure part of the reports (plan 0b): periods, counts, rates, lead time and the load of a specialist. Standard
library and the engine only, no Frappe. Everything is counted in the business zone: a booking belongs to the local
date of its start in that zone (a day with a clock change is 23 or 25 hours long, never miscounted), and the available
time of a specialist is the working windows of the schedule in the schedule's own zone, converted to instants, less
the time off.
"""

import re
from datetime import date, datetime, time, timedelta
from statistics import median

from foss_booking.engine.slots import expand_windows, intersect_intervals, merge_intervals
from foss_booking.engine.tz import UTC, first_instant, load_zone, local_date, next_day_start

BOOKED = ("Confirmed", "Needs attention", "Completed", "No-show")  # the time was taken
OPEN = ("Confirmed", "Needs attention")  # still to happen
STATUSES = (*BOOKED, "Cancelled")  # what the period counts show; holds and expired holds are not bookings
GROUPS = ("Day", "Week", "Month")
BUCKETS = ((0, 1), (1, 3), (3, 8), (8, 31), (31, None))  # lead time in days, [low, high)


def aware(naive):
	"""The aware UTC instant of a naive UTC datetime read from the database."""
	return naive.replace(tzinfo=UTC)


def to_local(naive_utc, zone_name):
	"""The naive wall-clock datetime of a naive UTC value in the business zone."""
	return aware(naive_utc).astimezone(load_zone(zone_name)).replace(tzinfo=None)


def day_bounds(zone_name, first, last):
	"""`(low, high)` naive UTC datetimes of the local dates `first` to `last` inclusive: the first instant of `first`
	and the first instant of the day after `last`. The range is half open, so a day of 23 or 25 hours is exact."""
	zone = load_zone(zone_name)
	low = first_instant(zone, datetime(first.year, first.month, first.day))
	high = next_day_start(zone, last)
	return low.replace(tzinfo=None), high.replace(tzinfo=None)


def card(value, fieldtype, report, **route_options):
	"""The result of a Number Card method: the number, how to show it and the report that the click opens."""
	result = {
		"value": value,
		"fieldtype": fieldtype,
		"route": ["query-report", report],
		"route_options": route_options,
	}
	if fieldtype == "Percent":
		result["precision"] = 1  # "6.7%", not "7%"
	return result


def day_counts(counts):
	"""`(day of the month, total)` per period: a short label that stays readable with thirty bars."""
	return [(str(c["start"].day), c["total"]) for c in counts]


def runs_over_days(start, end):
	"""True when the local `end` is on a later day than the local `start` and is not just an appointment that ends
	at midnight (`23:30-00:00` stays a time range; a rental of 24 hours or more always shows the date). Naive local datetimes."""
	if end.date() <= start.date():
		return False
	return not (end.time() == time(0) and end - start < timedelta(days=1))


def time_text(start, end):
	"""`10:00-12:00`; `10:00 - 04.03 12:00` (the date of the end too, day.month) for a rental that runs over days.
	`start`, `end` are `YYYY-MM-DD HH:MM`."""
	first, last = (datetime.strptime(v, "%Y-%m-%d %H:%M") for v in (start, end))
	if runs_over_days(first, last):
		return f"{start[11:]} - {end[8:10]}.{end[5:7]} {end[11:]}"
	return f"{start[11:]}-{end[11:]}"


# --- periods -------------------------------------------------------------------------------------------------------


def period_start(day, group):
	"""The first date of the period of `group` (Day, Week from Monday, Month) that holds `day`."""
	if group == "Week":
		return day - timedelta(days=day.weekday())
	if group == "Month":
		return day.replace(day=1)
	return day


def period_label(first, group):
	if group == "Week":
		year, week, _day = first.isocalendar()
		return f"{year}-W{week:02d}"
	if group == "Month":
		return f"{first.year}-{first.month:02d}"
	return first.isoformat()


def periods(first, last, group):
	"""The start dates of every period of `group` that touches the dates `first` to `last`, so empty ones show up."""
	if group not in GROUPS:
		raise ValueError(f"unknown group: {group!r}")
	current, result = period_start(first, group), []
	while current <= last:
		result.append(current)
		if group == "Month":
			current = (current + timedelta(days=32)).replace(day=1)
		else:
			current += timedelta(days=7 if group == "Week" else 1)
	return result


def count_by_period(rows, zone_name, first, last, group):
	"""One dict per period: `start`, `label`, and the counts of `STATUSES` plus `total`. `rows` are `(start_utc,
	status)` with a naive UTC start; each booking is counted ONCE, in the period of its local start date."""
	table = {p: dict.fromkeys(STATUSES, 0) for p in periods(first, last, group)}
	for start, status in rows:
		if status not in STATUSES:
			continue
		day = period_start(local_date(load_zone(zone_name), aware(start)), group)
		if day in table:
			table[day][status] += 1
	return [
		{"start": day, "label": period_label(day, group), **counts, "total": sum(counts.values())}
		for day, counts in table.items()
	]


def count_by_key(rows):
	"""`[(key, count)]` of the keys in `rows`, the largest first, then by key."""
	counts = {}
	for key in rows:
		counts[key] = counts.get(key, 0) + 1
	return sorted(counts.items(), key=lambda item: (-item[1], str(item[0])))


# --- rates and lead time ---------------------------------------------------------------------------------------------


def no_show_rate(completed, no_show):
	"""Percent of the visits that were marked afterwards (Completed or No-show) that were No-show; 0 with none."""
	done = completed + no_show
	return round(100 * no_show / done, 1) if done else 0.0


def lead_days(created, start):
	"""Days between the creation and the start of a booking (naive UTC values), one decimal; a booking entered after
	its start (a staff entry of a past visit) has lead time 0. None when the creation time is not known."""
	if created is None:
		return None
	return max(0.0, round((start - created).total_seconds() / 86400, 1))


def lead_summary(values):
	"""`{"count", "average", "median"}` of the lead times (None entries are skipped)."""
	values = [v for v in values if v is not None]
	if not values:
		return {"count": 0, "average": 0.0, "median": 0.0}
	return {
		"count": len(values),
		"average": round(sum(values) / len(values), 1),
		"median": round(median(values), 1),
	}


def lead_bucket(days):
	"""The index into `BUCKETS` of a lead time."""
	for index, (low, high) in enumerate(BUCKETS):
		if days >= low and (high is None or days < high):
			return index
	return len(BUCKETS) - 1


# --- load ----------------------------------------------------------------------------------------------------------


def overlap_minutes(start, end, low, high):
	"""Whole minutes of `[start, end)` inside `[low, high)` (aware instants)."""
	seconds = (min(end, high) - max(start, low)).total_seconds()
	return int(max(0, seconds) // 60)


def subtract_intervals(windows, cuts):
	"""The merged `windows` with the merged `cuts` taken out (all `(start, end)` aware instants)."""
	result = []
	for start, end in windows:
		pieces = [(start, end)]
		for cut_start, cut_end in cuts:
			next_pieces = []
			for a, b in pieces:
				if cut_end <= a or cut_start >= b:
					next_pieces.append((a, b))
					continue
				if cut_start > a:
					next_pieces.append((a, cut_start))
				if cut_end < b:
					next_pieces.append((cut_end, b))
			pieces = next_pieces
		result.extend(pieces)
	return result


def available_minutes(schedule, time_off, low, high, capacity=1):
	"""The working minutes of a specialist between `low` and `high` (aware instants), times its seats: the windows of
	the schedule (overrides and closed days applied, clock changes exact), cut to the range, less the time off."""
	windows = intersect_intervals(expand_windows(schedule, low, high), [(low, high)])
	free = subtract_intervals(windows, merge_intervals(time_off))
	return sum(int((end - start).total_seconds() // 60) for start, end in free) * max(1, capacity or 1)


def booked_minutes(bookings, low, high):
	"""The minutes of the `(start, end)` aware bookings that lie inside `[low, high)`; each booking counts in full
	(a booking of a room with several seats is one booking per seat, as in the cell table)."""
	return sum(overlap_minutes(start, end, low, high) for start, end in bookings)


def load_percent(booked, available):
	"""Booked over available minutes in percent, one decimal; None when nothing was available."""
	return round(100 * booked / available, 1) if available else None


def clip_range(first, last):
	"""`(first, last)` as dates, swapped when they are the wrong way round."""
	return (first, last) if first <= last else (last, first)


def parse_day(value):
	if isinstance(value, date):
		return value
	return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


_NUMBERLIKE = re.compile(r"[+-][\d\s().-]*")


def csv_safe(value):
	"""A text for a report cell that a spreadsheet cannot run as a formula. A text that starts with `=`, `@`, a tab or a
	carriage return, or with `+` or `-` that is not a phone number or a figure, gets a leading apostrophe. This is done
	here so the CSV export is safe whatever the Frappe patch level."""
	text = "" if value is None else str(value)
	if text[:1] in ("=", "@", "\t", "\r") or (text[:1] in ("+", "-") and not _NUMBERLIKE.fullmatch(text)):
		return "'" + text
	return text
