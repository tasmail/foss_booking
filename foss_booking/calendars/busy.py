"""The busy-time reader of an iCal feed (plan 3.2, risk R5). Standard library and the engine only, no Frappe.

`parse_busy(text, low, high, zone, tentative_busy)` returns the merged busy intervals that overlap `[low, high)` (aware
UTC) as `Busy(intervals, skipped, events)`. Only times are read: titles, descriptions and attendees are never kept.

What it reads: VEVENT with DTSTART and DTEND or DURATION, as UTC (`...Z`), with a TZID (an IANA name, or one of the
common Windows names in `WINDOWS_ZONES`), floating (read in `zone`, the zone of the specialist's schedule) or as a
date (an all-day event covers the whole local days in `zone`); RRULE with FREQ DAILY, WEEKLY, MONTHLY, YEARLY,
INTERVAL, COUNT, UNTIL, BYDAY (MONTHLY may use `2MO` or `-1FR`), BYMONTHDAY (MONTHLY), EXDATE, and the RECURRENCE-ID
overrides of one occurrence. A recurrence is expanded in the event's LOCAL time and each occurrence is converted to
UTC, so a daily 09:00 event stays at 09:00 across a change of the clock; a local time that does not exist takes the
instant of the change, a repeated one its first pass (the rule of `engine.tz.first_instant`).

Free time: `STATUS:CANCELLED`, `TRANSP:TRANSPARENT`, and `STATUS:TENTATIVE` when `tentative_busy` is false.

What it does NOT read is never guessed: an event with a rule it does not support (BYSETPOS, BYMONTH, a unit smaller
than a day, RDATE, `RANGE=THISANDFUTURE`, ...), an unknown zone, or a broken time is skipped and counted in
`skipped` under a code, so the owner sees that the calendar was not read completely. A feed with too many relevant
events or intervals is refused as a whole (`FeedError("too_big")`): a partial list would show busy time as free.
"""

import calendar
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from foss_booking.calendars.netguard import FeedError
from foss_booking.engine.ics import _split
from foss_booking.engine.tz import UTC, first_instant, load_zone

MAX_EVENTS = 5000  # relevant events (those that overlap the range or repeat) in one feed
MAX_INTERVALS = 50_000  # busy intervals in one feed
MAX_LINES = 300_000  # physical lines of a feed; more is a fold bomb and refused
MAX_LOGICAL = (
	65_536  # characters kept of one unfolded line (a long DESCRIPTION is cut, the times are at its start)
)
MAX_STEPS = 12_000  # candidate dates examined for one repeating event
MAX_PER_EVENT = 3000  # occurrences of one repeating event inside the range
MIN_YEAR, MAX_YEAR = 1990, 2100
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
SUPPORTED_PARTS = frozenset({"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "WKST"})
# the skip codes
UNSUPPORTED, UNKNOWN_ZONE, INVALID, LIMIT = "unsupported_rule", "unknown_zone", "invalid", "recurrence_limit"
WINDOWS_ZONES = {
	"UTC": "UTC",
	"GMT Standard Time": "Europe/London",
	"W. Europe Standard Time": "Europe/Berlin",
	"Central Europe Standard Time": "Europe/Budapest",
	"Central European Standard Time": "Europe/Warsaw",
	"Romance Standard Time": "Europe/Paris",
	"E. Europe Standard Time": "Europe/Chisinau",
	"FLE Standard Time": "Europe/Kyiv",
	"GTB Standard Time": "Europe/Bucharest",
	"Russian Standard Time": "Europe/Moscow",
	"Turkey Standard Time": "Europe/Istanbul",
	"Eastern Standard Time": "America/New_York",
	"Central Standard Time": "America/Chicago",
	"Mountain Standard Time": "America/Denver",
	"Pacific Standard Time": "America/Los_Angeles",
}


@dataclass
class Busy:
	intervals: list  # [(start, end)] aware UTC, merged, clipped to the range
	skipped: Counter = field(default_factory=Counter)
	events: int = 0  # relevant events read


class _Skip(Exception):
	def __init__(self, code):
		super().__init__(code)
		self.code = code


# --- values ------------------------------------------------------------------------------------------------------


def _zone(params, default):
	name = params.get("TZID")
	if not name:
		return default
	name = WINDOWS_ZONES.get(name, name)
	try:
		return load_zone(name)
	except ValueError:
		raise _Skip(UNKNOWN_ZONE) from None


def _local(value):
	"""`(naive datetime or date, is_utc)` of an iCal DATE or DATE-TIME text."""
	value = value.strip()
	try:
		if len(value) == 8:
			return datetime.strptime(value, "%Y%m%d").date(), False
		if value.endswith(("Z", "z")):
			return datetime.strptime(value[:-1], "%Y%m%dT%H%M%S"), True
		return datetime.strptime(value, "%Y%m%dT%H%M%S"), False
	except ValueError:
		raise _Skip(INVALID) from None


def _point(value, params, default):
	"""`(naive local, zone, all_day)` of a DTSTART, DTEND, RECURRENCE-ID or EXDATE value."""
	naive, is_utc = _local(value)
	if isinstance(naive, date) and not isinstance(naive, datetime):
		if not MIN_YEAR <= naive.year <= MAX_YEAR:
			raise _Skip(INVALID)
		return naive, default, True
	if not MIN_YEAR <= naive.year <= MAX_YEAR:
		raise _Skip(INVALID)
	return naive, (UTC if is_utc else _zone(params, default)), False


def _instant(zone, naive):
	return first_instant(zone, naive) if zone is not UTC else naive.replace(tzinfo=UTC)


def _duration(text):
	"""A timedelta of an iCal DURATION (`P1D`, `PT1H30M`, `P1W`); not a duration is `_Skip(INVALID)`."""
	text = text.strip()
	sign = -1 if text.startswith("-") else 1
	text = text.lstrip("+-")
	if not text.startswith("P"):
		raise _Skip(INVALID)
	total, number, in_time = timedelta(), "", False
	for ch in text[1:]:
		if ch == "T":
			in_time = True
		elif ch.isdigit():
			number += ch
		elif ch in "WDHMS" and number:
			unit = {"W": 604800, "D": 86400, "H": 3600, "M": 60, "S": 1}[ch]
			if ch == "M" and not in_time:
				raise _Skip(INVALID)
			total += timedelta(seconds=int(number) * unit)
			number = ""
		else:
			raise _Skip(INVALID)
	if number:
		raise _Skip(INVALID)
	return sign * total


# --- the events of the text --------------------------------------------------------------------------------------


def _unfold(text):
	"""The logical lines of a feed (RFC 5545 folding), in linear time: the parts of a line are joined once, a line is kept
	to `MAX_LOGICAL` characters, and more than `MAX_LINES` physical lines is `FeedError("too_big")`."""
	lines, parts, size = [], [], 0
	for count, raw in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
		if count > MAX_LINES:
			raise FeedError("too_big")
		if raw[:1] in (" ", "\t") and parts:
			if size < MAX_LOGICAL:
				parts.append(raw[1:])
				size += len(raw) - 1
		elif raw:
			if parts:
				lines.append("".join(parts))
			parts, size = [raw[:MAX_LOGICAL]], min(len(raw), MAX_LOGICAL)
	if parts:
		lines.append("".join(parts))
	return lines


def _events(text):
	"""The VEVENT blocks as lists of `(name, params, value)`; nested components (an alarm) and time zone definitions are
	left out, so their DTSTART or TRIGGER can never be taken for an event's."""
	if "BEGIN:VCALENDAR" not in text.upper():
		raise FeedError("not_calendar")
	stack, current = [], None
	for line in _unfold(text):
		name, params, value = _split(line)
		if name == "BEGIN":
			stack.append(value.upper())
			if stack == ["VCALENDAR", "VEVENT"]:
				current = []
		elif name == "END":
			if stack == ["VCALENDAR", "VEVENT"] and current is not None:
				yield current
				current = None
			if stack:
				stack.pop()
		elif current is not None and stack == ["VCALENDAR", "VEVENT"]:
			current.append((name, params, value))


@dataclass
class _Event:
	uid: str
	start: tuple  # (naive local or date, zone, all_day)
	length: timedelta  # of a timed event; for an all-day event the number of days as a timedelta
	rule: dict
	exdates: list
	recurrence_id: tuple
	busy: bool
	unsupported_range: bool = False


def _read(props, default, tentative_busy):
	by = {}
	for name, params, value in props:
		by.setdefault(name, []).append((params, value))
	if "DTSTART" not in by:
		raise _Skip(INVALID)
	params, value = by["DTSTART"][0]
	start = _point(value, params, default)
	if "DTEND" in by:
		end = _point(by["DTEND"][0][1], by["DTEND"][0][0], default)
		if end[2] != start[2]:
			raise _Skip(INVALID)
		if start[2]:
			length = end[0] - start[0]
		else:
			length = _instant(end[1], end[0]) - _instant(start[1], start[0])
	elif "DURATION" in by:
		length = _duration(by["DURATION"][0][1])
	else:
		length = timedelta(days=1) if start[2] else timedelta()
	if length < timedelta() or (start[2] and length < timedelta(days=1) and "DTEND" in by):
		raise _Skip(INVALID)
	status = (by.get("STATUS", [({}, "")])[0][1]).strip().upper()
	transp = (by.get("TRANSP", [({}, "")])[0][1]).strip().upper()
	free = status == "CANCELLED" or transp == "TRANSPARENT" or (status == "TENTATIVE" and not tentative_busy)
	rule = _rule(by["RRULE"][0][1]) if "RRULE" in by else None
	if "RDATE" in by:
		raise _Skip(UNSUPPORTED)
	exdates = []
	for params, text in by.get("EXDATE", []):
		for piece in text.split(","):
			if piece.strip():
				exdates.append(_point(piece, params, default))
	recurrence = None
	ranged = False
	if "RECURRENCE-ID" in by:
		params, text = by["RECURRENCE-ID"][0]
		recurrence = _point(text, params, default)
		ranged = (params.get("RANGE") or "").upper() == "THISANDFUTURE"
	return _Event(
		uid=(by.get("UID", [({}, "")])[0][1]),
		start=start,
		length=length,
		rule=rule,
		exdates=exdates,
		recurrence_id=recurrence,
		busy=not free,
		unsupported_range=ranged,
	)


# --- RRULE -------------------------------------------------------------------------------------------------------


def _rule(text):
	"""The parts of an RRULE as a dict; anything this reader does not support is `_Skip(UNSUPPORTED)`."""
	parts = {}
	for piece in text.split(";"):
		key, _sep, value = piece.partition("=")
		key = key.strip().upper()
		if key not in SUPPORTED_PARTS or key in parts or not value:
			raise _Skip(UNSUPPORTED)
		parts[key] = value.strip().upper()
	if parts.get("FREQ") not in FREQS:
		raise _Skip(UNSUPPORTED)
	try:
		parts["INTERVAL"] = int(parts.get("INTERVAL", 1))
		parts["COUNT"] = int(parts["COUNT"]) if "COUNT" in parts else None
	except ValueError:
		raise _Skip(UNSUPPORTED) from None
	if parts["INTERVAL"] < 1 or (parts["COUNT"] is not None and parts["COUNT"] < 1):
		raise _Skip(UNSUPPORTED)
	if parts["COUNT"] is not None and "UNTIL" in parts:
		raise _Skip(UNSUPPORTED)  # not allowed together by the standard
	freq = parts["FREQ"]
	parts["BYDAY"] = _byday(parts.get("BYDAY"), freq)
	parts["BYMONTHDAY"] = _bymonthday(parts.get("BYMONTHDAY"), freq)
	if parts["BYDAY"] and parts["BYMONTHDAY"]:
		raise _Skip(UNSUPPORTED)
	if parts.get("WKST", "MO") != "MO" and freq == "WEEKLY" and parts["INTERVAL"] > 1 and parts["BYDAY"]:
		raise _Skip(UNSUPPORTED)  # the week start matters there and is not read
	return parts


def _byday(text, freq):
	if not text:
		return []
	found = []
	for piece in text.split(","):
		day = piece[-2:]
		order = piece[:-2]
		if day not in WEEKDAYS:
			raise _Skip(UNSUPPORTED)
		if order:
			if freq != "MONTHLY":
				raise _Skip(UNSUPPORTED)
			try:
				number = int(order)
			except ValueError:
				raise _Skip(UNSUPPORTED) from None
			if number == 0 or not -5 <= number <= 5:
				raise _Skip(UNSUPPORTED)
			found.append((number, WEEKDAYS.index(day)))
		else:
			found.append((0, WEEKDAYS.index(day)))
	if freq in ("YEARLY",):
		raise _Skip(UNSUPPORTED)
	return found


def _bymonthday(text, freq):
	if not text:
		return []
	if freq != "MONTHLY":
		raise _Skip(UNSUPPORTED)
	try:
		days = [int(piece) for piece in text.split(",")]
	except ValueError:
		raise _Skip(UNSUPPORTED) from None
	if any(d == 0 or not -31 <= d <= 31 for d in days):
		raise _Skip(UNSUPPORTED)
	return days


def _month_days(year, month, rule, first):
	"""The dates of one month for MONTHLY: BYMONTHDAY, BYDAY (with an order or without) or the start's day."""
	last = calendar.monthrange(year, month)[1]
	days = set()
	if rule["BYDAY"]:
		for order, weekday in rule["BYDAY"]:
			same = [d for d in range(1, last + 1) if date(year, month, d).weekday() == weekday]
			if order == 0:
				days.update(same)
			elif -len(same) <= order <= len(same):
				days.add(same[order - 1] if order > 0 else same[order])
	elif rule["BYMONTHDAY"]:
		for number in rule["BYMONTHDAY"]:
			day = number if number > 0 else last + 1 + number
			if 1 <= day <= last:
				days.add(day)
	elif first.day <= last:
		days.add(first.day)
	return [date(year, month, d) for d in sorted(days)]


def _candidates(rule, first, low_day):
	"""Local dates of the occurrences from the start on, in order (an iterator; the caller stops it). `low_day` lets
	DAILY and WEEKLY rules without COUNT jump to the range instead of walking every day from the start."""
	freq, step = rule["FREQ"], rule["INTERVAL"]
	if freq == "DAILY":
		k = 0
		if rule["COUNT"] is None and low_day > first:
			k = max((low_day - first).days // step - 1, 0)
		while True:
			day = first + timedelta(days=k * step)
			if not rule["BYDAY"] or any(day.weekday() == wd for _o, wd in rule["BYDAY"]):
				yield day
			k += 1
	elif freq == "WEEKLY":
		week = first - timedelta(days=first.weekday())
		k = 0
		if rule["COUNT"] is None and low_day > first:
			k = max((low_day - week).days // (7 * step) - 1, 0)
		weekdays = sorted({wd for _o, wd in rule["BYDAY"]}) or [first.weekday()]
		while True:
			base = week + timedelta(weeks=k * step)
			for wd in weekdays:
				day = base + timedelta(days=wd)
				if day >= first:
					yield day
			k += 1
	elif freq == "MONTHLY":
		year, month = first.year, first.month
		while year <= MAX_YEAR:
			for day in _month_days(year, month, rule, first):
				if day >= first:
					yield day
			month += step
			year += (month - 1) // 12
			month = (month - 1) % 12 + 1
	else:
		year = first.year
		while year <= MAX_YEAR:
			try:
				yield date(year, first.month, first.day)
			except ValueError:
				pass  # 29 February in a year that has none
			year += step


def _until(rule, zone, all_day):
	"""The UNTIL of a rule as an inclusive limit: `(kind, value)` with kind `date`, `utc` or `naive`, or None."""
	if "UNTIL" not in rule:
		return None
	naive, is_utc = _local(rule["UNTIL"])
	if isinstance(naive, date) and not isinstance(naive, datetime):
		return ("date", naive)
	return ("utc", naive.replace(tzinfo=UTC)) if is_utc else ("naive", naive)


def _occurrences(event, low, high):
	"""`(start, end)` aware UTC of the occurrences of an event that touch `[low, high)`; a non-repeating event gives at
	most one. Raises `_Skip(LIMIT)` when the walk would take too long."""
	naive, zone, all_day = event.start
	days = event.length.days if all_day else 0

	def span(day_or_naive):
		if all_day:
			begin = first_instant(zone, datetime.combine(day_or_naive, time(0, 0)))
			end = first_instant(zone, datetime.combine(day_or_naive + timedelta(days=days), time(0, 0)))
			return begin, end
		begin = _instant(zone, day_or_naive)
		return begin, begin + event.length

	if event.rule is None:
		begin, end = span(naive)
		if end > low and begin < high or (end == begin and low <= begin < high):
			yield begin, end
		return
	rule = event.rule
	until = _until(rule, zone, all_day)
	clock = time(0, 0) if all_day else naive.time()
	first = naive if all_day else naive.date()
	found = 0
	local_low = (low - timedelta(days=2)).astimezone(zone).date()
	for count, day in enumerate(_candidates(rule, first, local_low), start=1):
		if count > MAX_STEPS:
			raise _Skip(LIMIT)
		if until is not None:
			stamp = datetime.combine(day, clock)
			if (
				(until[0] == "date" and day > until[1])
				or (until[0] == "naive" and stamp > until[1])
				or (until[0] == "utc" and _instant(zone, stamp) > until[1])
			):
				return
		if rule["COUNT"] is not None and count > rule["COUNT"]:
			return
		begin, end = span(day if all_day else datetime.combine(day, clock))
		if begin >= high:
			return
		if end > low or (end == begin and begin >= low):
			found += 1
			if found > MAX_PER_EVENT:
				raise _Skip(LIMIT)
			yield begin, end


def _excluded(event, begin):
	"""Whether an occurrence starting at `begin` is one of the EXDATEs."""
	_naive, zone, _all_day = event.start
	for naive, ex_zone, ex_all_day in event.exdates:
		if ex_all_day:
			if begin.astimezone(zone).date() == naive:
				return True
		elif _instant(ex_zone, naive) == begin:
			return True
	return False


# --- the whole feed ----------------------------------------------------------------------------------------------


def _merge(spans):
	merged = []
	for start, end in sorted(spans):
		if merged and start <= merged[-1][1]:
			if end > merged[-1][1]:
				merged[-1] = (merged[-1][0], end)
		else:
			merged.append((start, end))
	return merged


def _relevant(event, low):
	"""Whether the event can matter at all: a repeating one, or one that has not ended before `low`."""
	if event.rule is not None or event.recurrence_id is not None:
		return True
	naive, zone, all_day = event.start
	try:
		if all_day:
			end = first_instant(zone, datetime.combine(naive + event.length, time(0, 0)))
		else:
			end = _instant(zone, naive) + event.length
	except (OverflowError, ValueError):
		return True
	return end >= low


def parse_busy(text, low, high, zone, tentative_busy=True):
	"""See the module docstring. `low` and `high` are aware datetimes, `zone` a `ZoneInfo` (the schedule's zone)."""
	low, high = low.astimezone(UTC), high.astimezone(UTC)
	result = Busy([])
	events, overridden, relevant = [], set(), 0
	for props in _events(text):
		try:
			event = _read(props, zone, tentative_busy)
		except _Skip as skip:
			result.skipped[skip.code] += 1
			continue
		except (OverflowError, ValueError):
			result.skipped[INVALID] += 1
			continue
		if event.unsupported_range:
			result.skipped[UNSUPPORTED] += 1
			continue
		if not _relevant(event, low):
			continue
		relevant += 1
		if relevant > MAX_EVENTS:
			raise FeedError("too_big")
		if event.recurrence_id is not None:
			naive, rzone, all_day = event.recurrence_id
			overridden.add((event.uid, naive if all_day else _instant(rzone, naive), all_day))
		events.append(event)
	spans = []
	for event in events:
		if not event.busy and event.recurrence_id is None:
			continue
		try:
			found = []
			if event.busy:
				for begin, end in _occurrences(event, low, high):
					if event.recurrence_id is None and _suppressed(event, begin, overridden):
						continue
					found.append((max(begin, low), min(end, high)))
					if len(spans) + len(found) > MAX_INTERVALS:
						raise FeedError("too_big")
			spans += [(a, b) for a, b in found if a < b or (a == b and low <= a < high)]
			result.events += 1
		except _Skip as skip:
			result.skipped[skip.code] += 1
		except (OverflowError, ValueError):
			result.skipped[INVALID] += 1
	result.intervals = _merge([(a, b) for a, b in spans if b > a])
	return result


def _suppressed(event, begin, overridden):
	"""A master's occurrence that is EXDATEd or replaced by a RECURRENCE-ID override of the same UID."""
	if _excluded(event, begin):
		return True
	if event.uid and event.rule is not None:
		_naive, zone, _all = event.start
		return (event.uid, begin, False) in overridden or (
			event.uid,
			begin.astimezone(zone).date(),
			True,
		) in overridden
	return False
