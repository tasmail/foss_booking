"""Validation rules of the data model (plan 1.2, M2). Pure Python: standard library and the engine only, no Frappe.

Every check raises `RuleError` with an English message TEMPLATE (a `MSG_*` constant) and its parameters. The
controllers translate the template with `_()` and format it, so each message is a translatable source string with an
entry in `translations/uk.csv` and `translations/ru.csv`.

E-mail texts are data typed by the owner and are NEVER rendered with Jinja (`frappe.render_template`): `check_template`
refuses everything but the documented `{{ name }}` placeholders when a text is saved, and M3 must render a text only with
`render_text`, which substitutes plain values (HTML-escaped for an HTML body).
"""

import itertools
import re
from datetime import date, datetime, time, timedelta
from html import escape

from foss_booking.design.tokens import has_image_type, is_safe_address, valid_brand_colour
from foss_booking.engine.tz import load_zone

CELL = 5  # minutes; the unit of the cell table (plan 2.3)
MAX_NUMBER = 1_000_000  # the ceiling of any count in the settings; smaller ones below
MAX_HORIZON_DAYS = 3650
MAX_REMINDER_MINUTES = 525_600  # a year
MAX_CAPACITY = 1000
MAX_CUTOFF_HOURS = 8760
LIMITS = {  # rule fields of services and settings -> the largest value
	"min_notice_minutes": 525_600,
	"horizon_days": 3650,
	"daily_limit": 1000,
	"cancel_cutoff_hours": 8760,
	"reschedule_cutoff_hours": 8760,
	"owner_decision_hours": 8760,
}
FIRST_YEAR, LAST_YEAR = 2000, 2100
TIMED_STATUSES = ("Confirmed", "Completed", "No-show")
PLACEHOLDERS = (
	"booker_name",
	"event_title",
	"start_local",
	"location",
	"resource",
	"business_name",
	"manage_link",
	"confirm_link",
	"data_link",
)
# Old names of placeholders that texts edited by an owner may still hold; they are filled like the new name.
PLACEHOLDER_ALIASES = {"specialist": "resource"}
OLD_RESERVED_ROUTES = frozenset(
	"""admin api app assets cart checkout desk error files login logout me method orders private products
	public search signup socket.io update-password website""".split()  # noqa: SIM905
)
ADDED_ROUTES = frozenset(  # reserved since M4: an install that already uses one is warned, not stopped
	"""contact about message list printview 404 unsubscribe rss robots sitemap complete-signup qrcode billing apps
	book-appointment all-products shop-by-category support lms home index blog help privacy-policy terms
	personal-data-download-request personal-data-deletion-request update-profile sitemap.xml robots.txt""".split()  # noqa: SIM905
)
RESERVED_ROUTES = OLD_RESERVED_ROUTES | ADDED_ROUTES
RESERVED_SLUGS = frozenset(
	{"confirm", "manage", "embed", "my-data", "my-bookings", "new-link"}
)  # paths of the public pages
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
	"owner_update",
	"confirm_link",
	"manage_link",
	"export_link",
	"erase_link",
	"owner_attention",
	"rental_received",
	"rental_declined",
	"owner_rental_new",
	"rental_expired",
)
DATA_LINK_KINDS = ("export_link", "erase_link")  # their texts must hold the one-time link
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
MSG_TEAM_MIN = "A collective service needs at least two resources."
MSG_TEAM_CAPACITY = (
	"In a collective service every resource must have one seat per slot; {resource} has {seats}."
)
MSG_DUPLICATE_RESOURCE = "{resource} is listed more than once."
MSG_NO_RESOURCE = "Add at least one resource before the service is published."
MSG_NO_SCHEDULE = "Choose a schedule for the resource."
MSG_TIME_OFF_ORDER = "A time off must end after it starts."
MSG_SLUG = "The address part {slug} may use only lower-case letters, digits and single hyphens."
MSG_SLUG_EMPTY = "Enter the address part (slug); it cannot be made from this title."
MSG_SLUG_RESERVED = "{slug} is used by the booking pages; choose another address part."
MSG_NEEDS_ZONE = "Choose the business time zone before the public pages are opened."
MSG_REMINDER = "A reminder must be a positive number of minutes before the start, and each one only once."
MSG_DATA_LINK_REQUIRED = "The text of {kind} must contain the placeholder {placeholder}."
MSG_EMAIL_KIND = "{kind} is not a kind of e-mail text."
MSG_EMAIL_DUPLICATE = "There is more than one {kind} text for the language {language}."
MSG_ORIGIN = "{origin} is not a site address like https://example.com."
MSG_BOOKING_ORDER = "A booking must end after it starts."
MSG_BLOCKED_RANGE = "The blocked time must contain the booking."
MSG_SEAT = "The seat number must be at least 1."
MSG_DATE = "{date} is not a date."
MSG_DATE_RANGE = "The date must be between the years {first} and {last}."
MSG_TOO_BIG = "{field} must not be more than {maximum}."
MSG_TIME_MINUTES = "A time must be a whole minute, without seconds."
MSG_TEMPLATE = (
	"A text may contain only these placeholders in double braces, written like {{{{ name }}}}: {names}."
)
MSG_SLUG_CHANGED = "The address part cannot be changed after the first save."
MSG_ROUTE_EMPTY = "Enter the public address."
MSG_ROUTE_RESERVED = "{route} is reserved by the site; choose another public address."
MSG_ROUTE_SHADOWS = (
	"The site already has a page at /{route}. While Online Booking is on, the booking pages win and that page cannot "
	"be reached. Choose another public address, or remove that page."
)
MSG_URL = "{url} is not a web address starting with http:// or https://."
MSG_COLOUR = "{colour} is not a colour like #b3261e."
MSG_LOGO = "The logo must be a public image: an address starting with https:// or a file of this site."
MSG_LOGO_TYPE = "The logo must be a PNG, JPG, GIF or WEBP image; mail programs do not show SVG."
MSG_LOGO_SIZE = "The logo file is too large; use an image of at most 1 MB."
MAX_LOGO_BYTES = 1024 * 1024
MSG_DEPOSIT = "The deposit must not be more than the price."
MSG_RESOURCE_COLLECTIVE = (
	"{resource} is in the collective service {service}, so it must have one seat per slot."
)
MSG_BOOKING_TIMES = "A booking with this status needs a start and an end."
MSG_REMINDER_LABEL = "Minutes before the start"
MSG_PRICE_LABEL = "Price"
MSG_DEPOSIT_LABEL = "Deposit"
MSG_DURATION_LABEL = "Duration (minutes)"


class RuleError(ValueError):
	"""A broken rule. `template` is a `MSG_*` constant, `params` fill its `{}` placeholders."""

	def __init__(self, template, **params):
		super().__init__(template.format(**params))
		self.template = template
		self.params = params


def parse_time(value):
	"""Return a `datetime.time` from a Frappe Time value (`time`, `timedelta` or `HH:MM[:SS]` text) that is a whole
	minute; None for empty; seconds are an error, never dropped."""
	if value in (None, ""):
		return None
	if isinstance(value, timedelta):
		seconds = int(value.total_seconds()) % (DAY * 60)
		value = time(seconds // 3600, seconds // 60 % 60, seconds % 60)
	elif not isinstance(value, time):
		value = time.fromisoformat(str(value))
	if value.second or value.microsecond:
		raise RuleError(MSG_TIME_MINUTES)
	return value


def parse_date(value):
	if isinstance(value, datetime):
		return value.date()
	return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def parse_datetime(value):
	return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def check_minutes(field, value, positive=False, cell=False, maximum=MAX_NUMBER):
	"""Check a number of minutes (or hours, days): not negative, not above `maximum`, optionally positive and a
	multiple of `CELL`."""
	value = value or 0
	if value > maximum:
		raise RuleError(MSG_TOO_BIG, field=field, maximum=maximum)
	if positive and value <= 0:
		raise RuleError(MSG_POSITIVE, field=field)
	if value < 0:
		raise RuleError(MSG_NEGATIVE, field=field)
	if cell and value % CELL:
		raise RuleError(MSG_CELL, field=field, cell=CELL)


def check_limits(values, label):
	"""`values` maps field names to numbers: none is negative or above its ceiling in `LIMITS`; `label` gives the
	translated label of a field for the message."""
	for name, maximum in LIMITS.items():
		if values.get(name):
			check_minutes(label(name), values[name], maximum=maximum)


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
		if start is None or end is None:
			raise RuleError(MSG_WINDOW_TIMES, day=day_label(day))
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
	"""`members` are `(resource, capacity)`. No resource twice; a collective service needs at least two, all with
	one seat per slot (the engine intersects free time and the booking takes one seat of each)."""
	seen = set()
	for resource, _capacity in members:
		if resource in seen:
			raise RuleError(MSG_DUPLICATE_RESOURCE, resource=resource)
		seen.add(resource)
	if published and not members:
		raise RuleError(MSG_NO_RESOURCE)
	if assignment == COLLECTIVE:
		if len(members) < 2:
			raise RuleError(MSG_TEAM_MIN)
		for resource, capacity in members:
			if (capacity or 1) != 1:
				raise RuleError(MSG_TEAM_CAPACITY, resource=resource, seats=capacity)


def check_schedule_chosen(schedule, kind="Person"):
	"""A person has exactly one schedule (plan 1.2: no date-range rows in this release); a Resource (a machine) may have
	none and is then available round the clock."""
	if not schedule and kind != "Resource":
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
	for value in offsets:
		check_minutes(MSG_REMINDER_LABEL, value, maximum=MAX_REMINDER_MINUTES)


_PLACEHOLDER = re.compile(r"\{\{[ \t]*(" + "|".join((*PLACEHOLDERS, *PLACEHOLDER_ALIASES)) + r")[ \t]*\}\}")


def check_template(text):
	"""A text may hold only the documented placeholders `{{ name }}` and plain text. Everything else that Jinja
	would act on (`{%`, `{#`, an attribute, a call, a filter, an unknown name, an unclosed tag) is refused, so a
	stored text can never run code."""
	rest = _PLACEHOLDER.sub("", text or "")
	if any(mark in rest for mark in ("{{", "}}", "{%", "%}", "{#", "#}")):
		raise RuleError(MSG_TEMPLATE, names=", ".join(PLACEHOLDERS))


def render_text(text, values, html=False):
	"""Fill the placeholders of a text that passed `check_template`; the ONLY way the app renders an e-mail text
	(M3 must use it, never `frappe.render_template`). Values are inserted as plain text in one pass, so a value is
	never read as a placeholder; with `html=True` they are HTML-escaped. A known placeholder without a value is empty."""

	def fill(match):
		name = match.group(1)
		value = str(values.get(PLACEHOLDER_ALIASES.get(name, name)) or "")
		return escape(value) if html else value

	return _PLACEHOLDER.sub(fill, text or "")


def check_email_texts(rows):
	"""Rows are `(kind, language, subject, body)`: a known kind, a known language, each pair once, and a subject
	and a body that obey `check_template`."""
	seen = set()
	for kind, language, subject, body in rows:
		if kind not in KINDS:
			raise RuleError(MSG_EMAIL_KIND, kind=kind)
		check_languages([language])
		if (kind, language) in seen:
			raise RuleError(MSG_EMAIL_DUPLICATE, kind=kind, language=language)
		seen.add((kind, language))
		check_template(subject)
		check_template(body)
		if kind in DATA_LINK_KINDS and not any(
			m.group(1) == "data_link" for m in _PLACEHOLDER.finditer(body or "")
		):
			raise RuleError(MSG_DATA_LINK_REQUIRED, kind=kind, placeholder="{{ data_link }}")


_ORIGIN = re.compile(r"https?://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?", re.IGNORECASE)


def port_ok(origin):
	"""A port in an origin is 1 to 65535 (the pattern alone allows five digits)."""
	port = origin.rsplit(":", 1)[1] if re.search(r":[0-9]+$", origin) else None
	return port is None or 1 <= int(port) <= 65535


def check_origin(origin):
	"""A site address of scheme, host and optional port, without a path (it feeds `frame-ancestors`)."""
	if not _ORIGIN.fullmatch(origin or "") or not port_ok(origin):
		raise RuleError(MSG_ORIGIN, origin=origin)


_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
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
	if not _SLUG.fullmatch(slug):
		raise RuleError(MSG_SLUG, slug=slug)
	if slug in RESERVED_SLUGS:
		raise RuleError(MSG_SLUG_RESERVED, slug=slug)


def check_booking_times(start, end, blocked_start=None, blocked_end=None, seat=1, status=None, duration=0):
	"""A booking ends after it starts, its blocked range (with the buffers) contains it, the seat is at least 1, the
	duration is not negative, and a confirmed, completed or no-show booking has its times."""
	if status in TIMED_STATUSES and not (start and end):
		raise RuleError(MSG_BOOKING_TIMES)
	check_minutes(MSG_DURATION_LABEL, duration)
	if start and end and end <= start:
		raise RuleError(MSG_BOOKING_ORDER)
	if blocked_start and blocked_end and start and end and (blocked_start > start or blocked_end < end):
		raise RuleError(MSG_BLOCKED_RANGE)
	if seat is not None and seat < 1:
		raise RuleError(MSG_SEAT)


def check_slug_unchanged(slug, name):
	"""The address part names the record, so it never changes after the first save."""
	if name and slug != name:
		raise RuleError(MSG_SLUG_CHANGED)


def check_route(route):
	"""The public address is one slug that the site does not use itself."""
	if not route:
		raise RuleError(MSG_ROUTE_EMPTY)
	check_slug(route)
	if route in RESERVED_ROUTES:
		raise RuleError(MSG_ROUTE_RESERVED, route=route)


_URL = re.compile(r"https?://[^\s/$.?#][^\s]*", re.IGNORECASE)


def check_url(url):
	"""Empty, or a web address with the scheme http or https (never `javascript:` and the like)."""
	if url and not _URL.fullmatch(url):
		raise RuleError(MSG_URL, url=url)


def check_brand_colour(colour):
	"""Empty, or a hex colour (`#rgb` or `#rrggbb`); the design makes it readable, it is never refused for contrast."""
	if colour and valid_brand_colour(colour) is None:
		raise RuleError(MSG_COLOUR, colour=colour)


def check_logo(url, size=None):
	"""Empty, or an address a mail can show: https, or a public file of this site (never a private file, `http:`,
	`data:` or `javascript:`), of a type mail programs render (not SVG) and, when `size` (bytes) is known, at most 1 MB."""
	if not url:
		return
	if not is_safe_address(url):
		raise RuleError(MSG_LOGO)
	if not has_image_type(url):
		raise RuleError(MSG_LOGO_TYPE)
	if size and size > MAX_LOGO_BYTES:
		raise RuleError(MSG_LOGO_SIZE)


def check_money(price, deposit):
	"""A price and a deposit are not negative and the deposit is not more than the price."""
	check_minutes(MSG_PRICE_LABEL, price)
	check_minutes(MSG_DEPOSIT_LABEL, deposit)
	if (deposit or 0) > (price or 0):
		raise RuleError(MSG_DEPOSIT)


def check_resource_seats(resource, capacity, collective_services):
	"""A resource that is part of a collective service keeps one seat per slot."""
	if collective_services and (capacity or 1) != 1:
		raise RuleError(MSG_RESOURCE_COLLECTIVE, resource=resource, service=collective_services[0])


def check_preview_date(day):
	"""A date the engine can handle (its arithmetic overflows at the ends of the calendar)."""
	if not FIRST_YEAR <= day.year <= LAST_YEAR:
		raise RuleError(MSG_DATE_RANGE, first=FIRST_YEAR, last=LAST_YEAR)
