"""The pure part of the public pages (milestone M4): language negotiation, time zone checks, the signed form
timestamp, response headers, the month grid and the grouping of slots by the visitor's local day, the credentials of a
link and the answers of a form. Standard library and the engine only, no Frappe: unit-tested without a site.
"""

import hashlib
import hmac
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import quote, urlparse

from foss_booking.engine.tz import UTC, first_instant, load_zone
from foss_booking.notify.wording import STRINGS, zone_label
from foss_booking.rules import LANGUAGES, RESERVED_SLUGS, port_ok

MIN_FILL_SECONDS = 3  # a form posted sooner than this was not filled by a person
MAX_FORM_AGE_SECONDS = 4 * 3600  # an older form is asked to be reloaded
MAX_CREDENTIAL = 64
_CREDENTIAL = re.compile(r"[A-Za-z0-9_-]+")
_ZONE_NAME = re.compile(r"[A-Za-z0-9_+/-]{1,64}")
_LANG_TAG = re.compile(r"[A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*")
_ORIGIN = re.compile(r"https?://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?", re.IGNORECASE)
_MONTH = re.compile(r"([0-9]{4})-([0-9]{2})")

SHORT_WEEKDAYS = {
	"uk": ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"),
	"ru": ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"),
	"en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}
MONTH_NAMES = {  # the nominative case, for the heading of the calendar
	"uk": (
		"Січень",
		"Лютий",
		"Березень",
		"Квітень",
		"Травень",
		"Червень",
		"Липень",
		"Серпень",
		"Вересень",
		"Жовтень",
		"Листопад",
		"Грудень",
	),
	"ru": (
		"Январь",
		"Февраль",
		"Март",
		"Апрель",
		"Май",
		"Июнь",
		"Июль",
		"Август",
		"Сентябрь",
		"Октябрь",
		"Ноябрь",
		"Декабрь",
	),
	"en": (
		"January",
		"February",
		"March",
		"April",
		"May",
		"June",
		"July",
		"August",
		"September",
		"October",
		"November",
		"December",
	),
}
LANGUAGE_NAMES = {"uk": "Українська", "ru": "Русский", "en": "English"}  # each in its own language


# --- language ----------------------------------------------------------------------------------------------------


def parse_accept_language(header):
	"""The primary language subtags of an `Accept-Language` header, best first (`q`, then the order given); anything
	that is not a language tag is skipped."""
	found = []
	for index, part in enumerate(str(header or "")[:500].split(",")):
		tag, _, rest = part.strip().partition(";")
		tag = tag.strip()
		if not _LANG_TAG.fullmatch(tag):
			continue
		weight = 1.0
		rest = rest.strip()
		if rest.startswith("q="):
			try:
				weight = float(rest[2:])
			except ValueError:
				continue
		if weight > 0:
			found.append((-weight, index, tag.split("-")[0].lower()))
	return [tag for _w, _i, tag in sorted(found)]


def negotiate_language(query, site, accept, offered, default):
	"""`?lang=` (or `?_lang=`), then the language the site keeps for the visitor (its language cookie or the user's
	language), then the browser's languages, each only when it is offered; else the default of the settings (when it
	is offered), else the first offered language, else English."""
	offered = [code for code in (offered or ()) if code in LANGUAGES] or list(LANGUAGES)
	for value in (query, site, *parse_accept_language(accept)):
		if value in offered:
			return value
	return default if default in offered else offered[0]


def split_text(text, limit=280):
	"""`(head, rest)` of a long text cut at a word end: the head is shown, the rest sits behind a "more" toggle."""
	text = str(text or "").strip()
	if len(text) <= limit:
		return text, ""
	cut = text.rfind(" ", 0, limit)
	cut = cut if cut > limit // 2 else limit
	return text[:cut].rstrip(), text[cut:].strip()


# --- time zone ---------------------------------------------------------------------------------------------------


ALIASES = {  # names that browsers still send, and their current IANA names
	"Europe/Kiev": "Europe/Kyiv",
	"Asia/Calcutta": "Asia/Kolkata",
	"Asia/Saigon": "Asia/Ho_Chi_Minh",
	"Asia/Katmandu": "Asia/Kathmandu",
	"Asia/Rangoon": "Asia/Yangon",
	"Atlantic/Faeroe": "Atlantic/Faroe",
	"America/Godthab": "America/Nuuk",
}


REGIONS = frozenset(
	{
		"Africa",
		"America",
		"Antarctica",
		"Arctic",
		"Asia",
		"Atlantic",
		"Australia",
		"Europe",
		"Indian",
		"Pacific",
	}
)
LEGACY = frozenset(  # old Australian names that stay valid in `zoneinfo` but are not offered
	f"Australia/{name}"
	for name in (
		"ACT",
		"Canberra",
		"LHI",
		"NSW",
		"North",
		"Queensland",
		"South",
		"Tasmania",
		"Victoria",
		"West",
		"Yancowinna",
	)
)


def valid_zone(name):
	"""The IANA name the visitor's browser sent when `zoneinfo` knows it (a renamed zone under its current name), else
	None (the business zone is used)."""
	if not isinstance(name, str) or not _ZONE_NAME.fullmatch(name) or ".." in name:
		return None
	try:
		return load_zone(ALIASES.get(name, name)).key
	except ValueError:
		return None


def visitor_zone(name, business):
	return valid_zone(name) or business


def same_clock(first, second, start, days=400):
	"""Whether two zones show the same clock for a year from `start` (aware): `Europe/Kiev` and `Europe/Kyiv`, or two
	zones that differ in name only. Sampled every 30 days, so a month with a clock change is covered."""
	one, two = load_zone(first), load_zone(second)
	return all(
		(point := start + timedelta(days=step)).astimezone(one).utcoffset()
		== point.astimezone(two).utcoffset()
		for step in range(0, days, 30)
	)


COMMON_ZONES = (
	"Europe/Kyiv",
	"Europe/London",
	"Europe/Berlin",
	"Europe/Warsaw",
	"Europe/Paris",
	"Europe/Madrid",
	"Europe/Rome",
	"Europe/Istanbul",
	"Europe/Chisinau",
	"Asia/Tbilisi",
	"Asia/Dubai",
	"Asia/Kolkata",
	"Asia/Shanghai",
	"Asia/Tokyo",
	"Australia/Sydney",
	"Pacific/Auckland",
	"America/New_York",
	"America/Chicago",
	"America/Denver",
	"America/Los_Angeles",
	"America/Toronto",
	"America/Sao_Paulo",
)


def zone_options(names, instant, current):
	"""`[(name, label)]` for the zone select: the region zones plus UTC, sorted by label, with the current one
	included even when it is an unusual name."""
	chosen = {
		name for name in names if name.split("/")[0] in REGIONS and name not in ALIASES and name not in LEGACY
	}
	chosen |= {"UTC", current}
	rows = [(name, zone_label(load_zone(name), instant)) for name in chosen if valid_zone(name)]
	return sorted(rows, key=lambda row: (row[1].lower(), row[0]))


# --- the signed form timestamp -------------------------------------------------------------------------------------


def _mac(secret, issued, scope):
	return hmac.new(str(secret).encode(), f"fb-form:{scope}:{issued}".encode(), hashlib.sha256).hexdigest()[
		:32
	]


def sign_stamp(secret, issued, scope):
	"""`<epoch seconds>.<hmac>` of the moment the form was shown, bound to `scope` (the service)."""
	issued = int(issued)
	return f"{issued}.{_mac(secret, issued, scope)}"


def check_stamp(secret, stamp, scope, now, minimum=MIN_FILL_SECONDS, maximum=MAX_FORM_AGE_SECONDS):
	"""None when the stamp is genuine and its age is in range; else `missing`, `forged`, `early` or `expired`."""
	if not isinstance(stamp, str) or not stamp:
		return "missing"
	issued, _, mac = stamp.partition(".")
	if (
		not issued.isdigit()
		or len(issued) > 12
		or not hmac.compare_digest(mac.encode(), _mac(secret, int(issued), scope).encode())
	):
		return "forged"
	age = int(now) - int(issued)
	if age < minimum:
		return "early"
	return "expired" if age > maximum else None


def sign_done(secret, slug, kind, epoch, number=""):
	"""`<kind>.<epoch>.<number>.<hmac>` of a finished booking for the address a redirect points at: no token and no
	personal data. `kind` is `hold` (check your e-mail), `waiting` (the owner decides) or `ok`; `epoch` is the start of
	the booking; `number` is its public id (it opens nothing without the token)."""
	epoch, number = int(epoch), re.sub(r"[^a-z0-9]", "", str(number))[:20]
	return f"{kind}.{epoch}.{number}.{_mac(secret, epoch, f'done:{slug}:{kind}:{number}')}"


def check_done(secret, value, slug):
	"""`(kind, epoch, number)` of a genuine `done` value for this service, else None."""
	parts = str(value or "").split(".")
	if (
		len(parts) != 4
		or parts[0] not in ("hold", "waiting", "ok")
		or not parts[1].isdigit()
		or len(parts[1]) > 12
		or not re.fullmatch(r"[a-z0-9]{0,20}", parts[2])
	):
		return None
	expected = _mac(secret, int(parts[1]), f"done:{slug}:{parts[0]}:{parts[2]}")
	if not hmac.compare_digest(parts[3].encode(), expected.encode()):
		return None
	return parts[0], int(parts[1]), parts[2]


# --- links and credentials -----------------------------------------------------------------------------------------


def clean_credentials(public_id, token):
	"""`(public_id, token)` when both look like what the app issues, else None. Nothing else reaches a lookup."""
	for value in (public_id, token):
		if not isinstance(value, str) or not value or len(value) > MAX_CREDENTIAL:
			return None
		if not _CREDENTIAL.fullmatch(value):
			return None
	return public_id, token


def safe_url(url):
	"""An http(s) web address without white space or control characters, else an empty string."""
	url = str(url or "").strip()
	if not url or len(url) > 2000 or re.search(r"[\s\x00-\x1f\x7f<>\"']", url):
		return ""
	parts = urlparse(url)
	return url if parts.scheme in ("http", "https") and parts.netloc else ""


_PUBLIC_FILE = re.compile(r"/files/[^\x00-\x1f\x7f<>\"'\\?#]{1,250}")


def public_image(url):
	"""The address of a PUBLIC file of the site (`/files/...`) made safe for an `src` attribute, else an empty string.
	A private file (`/private/files/...`), an outside address, a script address and a path with `..` (also encoded) are
	refused: a guest could not open a private file anyway, and a page must not point a visitor to another site."""
	url = str(url or "").strip()
	if not _PUBLIC_FILE.fullmatch(url) or ".." in url or "%2e" in url.lower() or "//" in url:
		return ""
	return quote(url, safe="/%-_.~")


def picture(own, fallback):
	"""The picture of a service or a resource: its own, else the one `fallback()` gives (the linked Item's, read only
	when the own one is missing), else none. A value that is not a public file counts as empty, so a bad own picture
	falls back to the Item's."""
	return public_image(own) or public_image(fallback())


# --- response headers ----------------------------------------------------------------------------------------------

PAGE, TOKEN, EMBED, SCRIPT, DATA = "page", "token", "embed", "script", "data"


def clean_origins(origins):
	"""The origins that may frame the embed: only plain `scheme://host[:port]`, never a wildcard."""
	found = []
	for origin in dict.fromkeys(origins or ()):
		origin = (origin or "").rstrip("/")
		if _ORIGIN.fullmatch(origin) and port_ok(origin):
			found.append(origin)
	return found


def csp(origins=()):
	"""The Content-Security-Policy of the embed (the one standalone page): no inline script or style, everything from
	this site only, and the ancestors that may frame it: this site and the configured origins (never `*`)."""
	ancestors = ["'self'", *clean_origins(origins)]
	return "; ".join(
		[
			"default-src 'none'",
			"script-src 'self'",
			"style-src 'self'",
			"img-src 'self' data:",
			"connect-src 'self'",
			"form-action 'self'",
			"base-uri 'none'",
			f"frame-ancestors {' '.join(ancestors)}",
		]
	)


def response_headers(kind, origins=(), indexable=False):
	"""The headers of a response of the public pages, by kind: `page` (list and service pages), `token` (confirm,
	manage, new link, data rights, every error page: never stored, never indexed), `embed` (the frame variant: no
	`X-Frame-Options`, because it cannot name several origins), `script` (the embed loader) and `data` (JSON answers).
	A full page sits on the site shell (the site's header, footer, theme and scripts), so it sends no Content-Security-
	Policy of its own; only the embed keeps one, for its `frame-ancestors`. The `Referrer-Policy` header can be
	replaced by a proxy, so the token pages also carry the meta tag (`render.py`)."""
	headers = {
		"X-Content-Type-Options": "nosniff",
		"Referrer-Policy": "no-referrer",
		"Cache-Control": "no-store" if kind in (TOKEN, DATA) else "private, no-cache",
	}
	if kind == SCRIPT:
		headers["Cache-Control"] = "public, max-age=300"
		return headers
	if kind == DATA:
		return headers
	if kind == EMBED:
		headers["Content-Security-Policy"] = csp(origins)
	else:
		headers["X-Frame-Options"] = "SAMEORIGIN"
	if not (kind == PAGE and indexable):
		headers["X-Robots-Tag"] = "noindex, nofollow"
	headers["Vary"] = "Accept-Language, Cookie"
	return headers


# --- routes --------------------------------------------------------------------------------------------------------

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_NONCE = re.compile(r"[A-Za-z0-9_-]{16,128}")
FIXED = {"confirm": "confirm", "manage": "manage", "new-link": "link", "embed.js": "script"}


def match_route(rest):
	"""`(name, argument)` of a path below the public route (no slashes at the ends), or None: `list`, `service`
	(slug), `embed` (slug), `embed_list` (the framed list of services), `confirm`, `manage`, `link`, `bookings` and `data_download` / `data_erase` (nonce) and `script`."""
	parts = rest.split("/") if rest else []
	if any(not part for part in parts):
		return None
	if not parts:
		return "list", None
	if parts == ["embed"]:
		return "embed_list", None
	if len(parts) == 1:
		if parts[0] in FIXED:
			return FIXED[parts[0]], None
		return ("service", parts[0]) if _SLUG.fullmatch(parts[0]) and parts[0] not in RESERVED_SLUGS else None
	if len(parts) == 2 and parts[0] == "embed" and _SLUG.fullmatch(parts[1]):
		return "embed", parts[1]
	if len(parts) == 2 and parts[0] == "my-bookings":
		return ("bookings", parts[1]) if _NONCE.fullmatch(parts[1]) else None
	if len(parts) == 3 and parts[0] == "my-data" and parts[1] in ("download", "erase"):
		return (f"data_{parts[1]}", parts[2]) if _NONCE.fullmatch(parts[2]) else None
	return None


# --- the calendar --------------------------------------------------------------------------------------------------


def parse_month(value):
	"""`(year, month)` of `YYYY-MM`, else None."""
	found = _MONTH.fullmatch(value) if isinstance(value, str) else None
	if not found:
		return None
	year, month = int(found.group(1)), int(found.group(2))
	return (year, month) if 1970 <= year <= 2200 and 1 <= month <= 12 else None


def parse_day(value):
	try:
		return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
	except ValueError:
		return None


def shift_month(year, month, delta):
	index = year * 12 + month - 1 + delta
	return index // 12, index % 12 + 1


def month_key(year, month):
	return f"{year:04d}-{month:02d}"


def month_range_utc(zone_name, year, month):
	"""`(first instant, first instant of the next month)` of a local calendar month, as aware UTC datetimes: the range
	of slots that belong to the month in the visitor's zone, also in a month with a clock change."""
	zone = load_zone(zone_name)
	nxt = shift_month(year, month, 1)
	return (
		first_instant(zone, datetime(year, month, 1)),
		first_instant(zone, datetime(nxt[0], nxt[1], 1)),
	)


def month_grid(year, month, free, today):
	"""The weeks (Monday first) of a month as lists of seven cells `{"date", "day", "in_month", "free", "past",
	"enabled"}`; `free` is `{iso date: number of slots}` and a day is enabled when it has slots."""
	first = date(year, month, 1)
	following = shift_month(year, month, 1)
	last = date(following[0], following[1], 1) - timedelta(days=1)
	day = first - timedelta(days=first.weekday())
	end = last + timedelta(days=6 - last.weekday())
	cells = []
	while day <= end:
		count = free.get(day.isoformat(), 0) if day.month == month else 0
		cells.append(
			{
				"date": day.isoformat(),
				"day": day.day,
				"in_month": day.month == month,
				"free": count,
				"past": day < today,
				"enabled": count > 0,
			}
		)
		day += timedelta(days=1)
	return [cells[i : i + 7] for i in range(0, len(cells), 7)]


def group_by_day(slots, zone_name):
	"""`{iso local date: [slot]}` of the slots (dicts with `start_utc`, an ISO instant ending in `Z`), each with its
	local time `time` (`HH:MM`) and `date`. The two passes through a repeated hour of a clock change show the same
	time twice, so the later one carries its offset as well (`label`)."""
	zone = load_zone(zone_name)
	days = {}
	for slot in slots:
		instant = datetime.strptime(slot["start_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
		local = instant.astimezone(zone)
		item = {**slot, "date": local.date().isoformat(), "time": local.strftime("%H:%M")}
		item["label"] = item["time"]
		days.setdefault(item["date"], []).append(item)
	for items in days.values():
		seen = {}
		for item in items:
			seen.setdefault(item["time"], []).append(item)
		for same in seen.values():
			if len(same) > 1:
				for item in same:
					instant = datetime.strptime(item["start_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
					item["label"] = f"{item['time']} ({zone_label(zone, instant).split(', ')[-1]})"
	return days


# --- a rental: the interval of the form -----------------------------------------------------------------------------

RENTAL_FIELDS = ("start_date", "start_time", "end_date", "end_time")
_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


def parse_rental_times(params):
	"""`(start, end)` as naive wall-clock datetimes (the business zone) from the four fields of the form, or `None`
	for a missing or malformed part: the caller says "choose the start and the end". Nothing is guessed."""
	found = []
	for prefix in ("start", "end"):
		day, clock = params.get(f"{prefix}_date"), params.get(f"{prefix}_time")
		if not (
			isinstance(day, str) and isinstance(clock, str) and len(day) == 10 and _TIME.fullmatch(clock)
		):
			return None
		try:
			moment = date.fromisoformat(day)
		except ValueError:
			return None
		if not 2000 <= moment.year <= 2100:
			return None
		found.append(datetime.combine(moment, datetime.strptime(clock, "%H:%M").time()))
	return found[0], found[1]


def time_options(step_minutes):
	"""The times of a day on the step grid (`HH:MM`), for the time selects: a start or an end can only be on the grid."""
	step = max(5, int(step_minutes or 60))
	return [f"{minute // 60:02d}:{minute % 60:02d}" for minute in range(0, 1440, step)]


def rental_values(params):
	"""The four fields of the form as they are to be shown again (nothing else is kept)."""
	return {name: params.get(name) if isinstance(params.get(name), str) else "" for name in RENTAL_FIELDS}


def duration_text(minutes, language):
	"""`30 min`, `1 h`, `1 h 30 min` in the language."""
	text = STRINGS.get(language) or STRINGS["en"]
	days, minutes = divmod(int(minutes or 0), 1440)
	hours, rest = divmod(minutes, 60)
	parts = (
		([text["days"].format(n=days)] if days else [])
		+ ([text["hours"].format(n=hours)] if hours else [])
		+ ([text["minutes"].format(n=rest)] if rest or not (hours or days) else [])
	)
	return " ".join(parts)


def money_text(amount, currency):
	"""`182 000 UAH`, `12.50 EUR`: a total with the thousands apart (a non-breaking space) and two decimals only when it
	has cents, rounded half up from its decimal text (never through a float); empty when there is nothing to pay or the
	value is not a finite number. For the rental quote; the plain `price_text` of Release 1 is left as it was."""
	try:
		value = Decimal(str(amount))
	except (InvalidOperation, ValueError, TypeError):
		return ""
	if not value.is_finite():
		return ""
	try:
		value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
	except InvalidOperation:  # too many digits to be money
		return ""
	if value <= 0:
		return ""
	digits = ",.0f" if value == value.to_integral_value() else ",.2f"
	number = format(value, digits).replace(",", "\u00a0")
	return f"{number} {currency or ''}".strip()


def price_text(price, currency):
	"""The price as text: `500 UAH`, `12.50 EUR`; empty when the service is free."""
	if not price or float(price) <= 0:
		return ""
	number = f"{float(price):.2f}".rstrip("0").rstrip(".")
	return f"{number} {currency or ''}".strip()


# --- the form ------------------------------------------------------------------------------------------------------


def answers_from_form(form, questions):
	"""`[{"question", "value"}]` from the fields `q_<name>` of a form; `questions` are `(name, field_type, options)`.
	A check box is `1` or `0`; a select must name one of its options (anything else is dropped)."""
	given = []
	for name, field_type, options in questions:
		raw = form.get(f"q_{name}")
		value = "" if raw is None else str(raw).strip()
		if field_type == "Check":
			value = "1" if value in ("1", "on", "true") else "0"
		elif field_type == "Select":
			allowed = [line.strip() for line in str(options or "").splitlines() if line.strip()]
			value = value if value in allowed else ""
		given.append({"question": name, "value": value})
	return given


# the name of the query and form value before PR1; old links and forms keep working
OLD_RESOURCE_PARAM = "specialist"


def resource_param(values):
	"""The resource a link or a form names: `resource`, else the old `specialist`, else None."""
	return values.get("resource") or values.get(OLD_RESOURCE_PARAM) or None
