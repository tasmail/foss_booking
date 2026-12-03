"""Validation rules of the data model (plan 1.2, M2). Pure Python: standard library and the engine only, no Frappe.

Every check raises `RuleError` with an English message TEMPLATE (a `MSG_*` constant) and its parameters. The
controllers translate the template with `_()` and format it, so each message is a translatable source string with an
entry in `translations/uk.csv` and `translations/ru.csv`.
"""

import itertools
import re
from datetime import date, datetime, time, timedelta

from foss_booking.engine.tz import load_zone

CELL = 5  # minutes; the unit of the cell table (plan 2.3)
DAY = 24 * 60
LANGUAGES = ("uk", "ru", "en")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
KINDS = (
	"confirmation",
	"reminder",
	"cancelled",
	"rescheduled",
	"owner_new",
	"owner_cancelled",
	"confirm_link",
	"manage_link",
)
CUSTOMER_CHOOSES, ROUND_ROBIN, COLLECTIVE = "Customer chooses", "Round robin", "Collective"
ENGINE_MODES = {CUSTOMER_CHOOSES: "single", ROUND_ROBIN: "round_robin", COLLECTIVE: "collective"}

MSG_CELL = "{field} must be a multiple of {cell} minutes."
MSG_NEGATIVE = "{field} must not be negative."
MSG_POSITIVE = "{field} must be more than zero."
MSG_FIT_IN_DAY = "The duration and the buffers together must fit in one day."
MSG_WINDOW_ORDER = (
	"The window {start}-{end} must end after it starts and stay within one day; "
	"enter a window that crosses midnight as two windows."
)
MSG_WINDOW_OVERLAP = "The windows {first} and {second} on {day} overlap."
MSG_WINDOW_TIMES = "Enter the start and the end time for {day}."
MSG_UNAVAILABLE_CONFLICT = "{day} is marked unavailable and also has working time."
MSG_ZONE = "{zone} is not a valid time zone name, for example Europe/Kyiv."
MSG_LANGUAGE = "{language} is not a language of this app; use uk, ru or en."
MSG_NO_LANGUAGE = "Choose at least one language."
MSG_DEFAULT_LANGUAGE = "The default language must be one of the offered languages."
MSG_TEAM_MIN = "A collective service needs at least two specialists."
MSG_TEAM_CAPACITY = (
	"In a collective service every specialist must have one seat per slot; {specialist} has {seats}."
)
MSG_DUPLICATE_SPECIALIST = "{specialist} is listed more than once."
MSG_NO_SPECIALIST = "Add at least one specialist before the service is published."
MSG_NO_SCHEDULE = "Choose a schedule for the specialist."
MSG_TIME_OFF_ORDER = "A time off must end after it starts."
MSG_SLUG = "The address part {slug} may use only lower-case letters, digits and single hyphens."
MSG_SLUG_EMPTY = "Enter the address part (slug); it cannot be made from this title."
MSG_NEEDS_ZONE = "Choose the business time zone before the public pages are opened."
MSG_REMINDER = "A reminder must be a positive number of minutes before the start, and each one only once."
MSG_EMAIL_KIND = "{kind} is not a kind of e-mail text."
MSG_EMAIL_DUPLICATE = "There is more than one {kind} text for the language {language}."
MSG_ORIGIN = "{origin} is not a site address like https://example.com."
MSG_BOOKING_ORDER = "A booking must end after it starts."
MSG_BLOCKED_RANGE = "The blocked time must contain the booking."
MSG_SEAT = "The seat number must be at least 1."
MSG_DATE = "{date} is not a date."


class RuleError(ValueError):
	"""A broken rule. `template` is a `MSG_*` constant, `params` fill its `{}` placeholders."""

	def __init__(self, template, **params):
		super().__init__(template.format(**params))
		self.template = template
		self.params = params


def parse_time(value):
	"""Return a `datetime.time` from a Frappe Time value (`time`, `timedelta` or `HH:MM[:SS]` text); None for empty."""
	if value in (None, ""):
		return None
	if isinstance(value, time):
		return value
	if isinstance(value, timedelta):
		seconds = int(value.total_seconds()) % (DAY * 60)
		return time(seconds // 3600, seconds // 60 % 60)
	return time.fromisoformat(str(value))


def parse_date(value):
	if isinstance(value, datetime):
		return value.date()
	return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def parse_datetime(value):
	return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def check_minutes(field, value, positive=False, cell=False):
	"""Check a number of minutes (or hours, days): not negative, optionally positive and a multiple of `CELL`."""
	value = value or 0
	if positive and value <= 0:
		raise RuleError(MSG_POSITIVE, field=field)
	if value < 0:
		raise RuleError(MSG_NEGATIVE, field=field)
	if cell and value % CELL:
		raise RuleError(MSG_CELL, field=field, cell=CELL)


def check_service_rules(duration, step, buffer_before, buffer_after, labels):
	"""Duration and step are positive and, with both buffers, multiples of the 5-minute cell, so the cell lock is
	exact; the buffers must not make the blocked range longer than a day. `labels` maps the names to field labels."""
	check_minutes(labels["duration"], duration, positive=True, cell=True)
	check_minutes(labels["step"], step, positive=True, cell=True)
	check_minutes(labels["buffer_before"], buffer_before, cell=True)
	check_minutes(labels["buffer_after"], buffer_after, cell=True)
	if duration + (buffer_before or 0) + (buffer_after or 0) > DAY:
		raise RuleError(MSG_FIT_IN_DAY)


def _minutes(start, end):
	"""Return the window as minutes of the day; an end of 00:00 means midnight at the end of the day."""
	first = start.hour * 60 + start.minute
	last = end.hour * 60 + end.minute
	if last == 0 and first > 0:
		last = DAY
	if last <= first:
		raise RuleError(MSG_WINDOW_ORDER, start=start.strftime("%H:%M"), end=end.strftime("%H:%M"))
	return first, last


def _text(first, last):
	return f"{first // 60:02d}:{first % 60:02d}-{last % DAY // 60:02d}:{last % 60:02d}"


def check_windows(rows, day_label=str):
	"""Rows are `(day, start, end)`; each window ends after it starts within its day (midnight crossing and
	`end <= start` are refused, the engine cannot expand them) and windows of one day do not overlap (touching is fine)."""
	by_day = {}
	for day, start, end in rows:
		by_day.setdefault(day, []).append(_minutes(start, end))
	for day, windows in by_day.items():
		windows.sort()
		for before, after in itertools.pairwise(windows):
			if after[0] < before[1]:
				raise RuleError(
					MSG_WINDOW_OVERLAP, first=_text(*before), second=_text(*after), day=day_label(day)
				)


def check_overrides(rows):
	"""Rows are `(date, unavailable, start, end)`. A date is either unavailable (its times are ignored) or has windows
	that obey `check_windows`; both on one date is a conflict."""
	windows, unavailable = [], {}
	for day, off, start, end in rows:
		if off:
			unavailable[day] = True
		elif not (start and end):
			raise RuleError(MSG_WINDOW_TIMES, day=day)
		else:
			windows.append((day, start, end))
	for day, _start, _end in windows:
		if day in unavailable:
			raise RuleError(MSG_UNAVAILABLE_CONFLICT, day=day)
	check_windows(windows)


def check_zone(name):
	"""The name is an IANA zone known to `zoneinfo`."""
	try:
		load_zone(name)
	except ValueError as exc:
		raise RuleError(MSG_ZONE, zone=name) from exc


def check_languages(values):
	"""A non-empty list of languages, each one of uk, ru, en."""
	if not values:
		raise RuleError(MSG_NO_LANGUAGE)
	for value in values:
		if value not in LANGUAGES:
			raise RuleError(MSG_LANGUAGE, language=value)


def check_default_language(default, offered):
	if default not in LANGUAGES:
		raise RuleError(MSG_LANGUAGE, language=default)
	if default not in offered:
		raise RuleError(MSG_DEFAULT_LANGUAGE)


def check_team(assignment, members, published=False):
	"""`members` are `(specialist, capacity)`. No specialist twice; a collective service needs at least two, all with
	one seat per slot (the engine intersects free time and the booking takes one seat of each)."""
	seen = set()
	for specialist, _capacity in members:
		if specialist in seen:
			raise RuleError(MSG_DUPLICATE_SPECIALIST, specialist=specialist)
		seen.add(specialist)
	if published and not members:
		raise RuleError(MSG_NO_SPECIALIST)
	if assignment == COLLECTIVE:
		if len(members) < 2:
			raise RuleError(MSG_TEAM_MIN)
		for specialist, capacity in members:
			if (capacity or 1) != 1:
				raise RuleError(MSG_TEAM_CAPACITY, specialist=specialist, seats=capacity)


def check_schedule_chosen(schedule):
	"""A specialist has exactly one schedule (plan 1.2: no date-range rows in this release)."""
	if not schedule:
		raise RuleError(MSG_NO_SCHEDULE)


def check_time_off(rows):
	"""Rows are `(from_datetime, to_datetime)`; each ends after it starts."""
	for start, end in rows:
		if end <= start:
			raise RuleError(MSG_TIME_OFF_ORDER)


def check_reminders(offsets):
	offsets = [value or 0 for value in offsets]
	if any(value <= 0 for value in offsets) or len(set(offsets)) != len(offsets):
		raise RuleError(MSG_REMINDER)


def check_email_texts(rows):
	"""Rows are `(kind, language)`: a known kind, a known language, each pair once."""
	seen = set()
	for kind, language in rows:
		if kind not in KINDS:
			raise RuleError(MSG_EMAIL_KIND, kind=kind)
		check_languages([language])
		if (kind, language) in seen:
			raise RuleError(MSG_EMAIL_DUPLICATE, kind=kind, language=language)
		seen.add((kind, language))


_ORIGIN = re.compile(r"^https?://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?$", re.IGNORECASE)


def check_origin(origin):
	"""A site address of scheme, host and optional port, without a path (it feeds `frame-ancestors`)."""
	if not _ORIGIN.match(origin or ""):
		raise RuleError(MSG_ORIGIN, origin=origin)


_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_LETTERS = "а б в г ґ д е є ж з и і ї й к л м н о п р с т у ф х ц ч ш щ ю я э ы ё".split()  # noqa: SIM905
_LATIN = "a b v h g d e ie zh z y i i i k l m n o p r s t u f kh ts ch sh shch iu ia e y e".split()  # noqa: SIM905
_CYRILLIC = {**dict(zip(_LETTERS, _LATIN, strict=True)), "ь": "", "ъ": "", "'": "", "’": ""}


def make_slug(text):
	"""Return a lower-case address part from a title; Ukrainian and Russian letters are transliterated. Empty when
	nothing usable remains."""
	text = "".join(_CYRILLIC.get(ch, ch) for ch in (text or "").lower())
	return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def check_slug(slug):
	if not slug:
		raise RuleError(MSG_SLUG_EMPTY)
	if not _SLUG.match(slug):
		raise RuleError(MSG_SLUG, slug=slug)


def check_booking_times(start, end, blocked_start=None, blocked_end=None, seat=1):
	"""A booking ends after it starts, its blocked range (with the buffers) contains it, the seat is at least 1."""
	if start and end and end <= start:
		raise RuleError(MSG_BOOKING_ORDER)
	if blocked_start and blocked_end and start and end and (blocked_start > start or blocked_end < end):
		raise RuleError(MSG_BLOCKED_RANGE)
	if seat is not None and seat < 1:
		raise RuleError(MSG_SEAT)
