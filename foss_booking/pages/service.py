"""The Frappe side of the public pages (milestone M4): what the pages read and what their forms do. The HTML routes
(`render`) and the JSON endpoints (`api`) both call these functions, so there is ONE implementation of each action.
Needs a site: covered by `tests/integration`.

A refused action is a `PublicError` (an HTTP status and an already translated, neutral message); nothing here
returns a stack trace, and a wrong token, an unknown booking and an ended link all give the same answer.
"""

import hashlib
import json
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import get_datetime

from foss_booking.booking_core import logic as booking_logic
from foss_booking.booking_core import service as core
from foss_booking.booking_core.errors import (
	MSG_EMAIL,
	MSG_NAME,
	MSG_NO_RESOURCE,
	MSG_PHONE,
	MSG_QUESTION_REQUIRED,
	MSG_RENTAL_BUSY,
	MSG_TIME,
	BookingError,
	SlotTaken,
)
from foss_booking.booking_core.loader import active_rows
from foss_booking.engine import rental
from foss_booking.engine.tokens import issue_token
from foss_booking.engine.tz import UTC, load_zone
from foss_booking.notify import content, send, wording
from foss_booking.pages import logic
from foss_booking.privacy import logic as privacy_logic
from foss_booking.privacy import service as privacy
from foss_booking.rental import rates
from foss_booking.rules import RuleError

MSG_PICK = "Choose the start and the end: a date and a time for each."
HONEYPOT = "company_url"
SLOT_TTL = (
	20  # seconds a slot answer is kept; any change of a Booking also starts a new version (`bump_slots`)
)
SLOT_DAYS = 400
LIMITS = {  # kind: (requests, seconds) per client address
	"book": (20, 3600),
	"quote": (120, 600),
	"slots": (300, 600),
	"token": (60, 600),
	"link": (5, 3600),
	"data": (10, 3600),
}
REQUESTABLE = (booking_logic.PENDING_CONFIRMATION, booking_logic.CONFIRMED)
LISTED_BOOKINGS = 10  # open bookings of an address shown and renewed at once
LINKS_TTL = 24 * 3600  # the one-time address of the "your bookings" mail works for one day
FIELDS = {  # the message of a refused booking -> the form field it is about
	MSG_NAME: "name",
	MSG_EMAIL: "email",
	MSG_PHONE: "phone",
	MSG_TIME: "start",
	MSG_NO_RESOURCE: "resource",
	rental.MSG_NO_START: "start_date",
	rental.MSG_START_STEP: "start_date",
	rental.MSG_BAD_START: "start_date",
	rental.MSG_NO_END: "end_date",
	rental.MSG_END_STEP: "end_date",
	rental.MSG_BAD_END: "end_date",
	rental.MSG_END_REQUIRED: "end_date",
	rental.MSG_ENDS_BEFORE: "end_date",
	rental.MSG_TOO_SHORT: "end_date",
	rental.MSG_TOO_LONG: "end_date",
	MSG_RENTAL_BUSY: "start_date",
	MSG_PICK: "start_date",
}


STATUS_TEXT = {  # literal `_()` calls so that the translation test sees them; evaluated when the page is built
	"Pending confirmation": lambda: _("Waiting for confirmation"),
	"Pending payment": lambda: _("Waiting for payment"),
	"Confirmed": lambda: _("Confirmed"),
	"Cancelled": lambda: _("Cancelled"),
	"Expired": lambda: _("Expired"),
	"Completed": lambda: _("Completed"),
	"No-show": lambda: _("Did not come"),
	"Needs attention": lambda: _("Being checked by the business"),
}
BADGES = {"Confirmed": "ok", "Cancelled": "bad", "Expired": "bad", "Needs attention": "warn"}


class PublicError(Exception):
	"""A refused public action: `status` is the HTTP answer, `message` is translated and safe to show."""

	def __init__(self, status, message, code="error", extra=None):
		super().__init__(message)
		self.status, self.message, self.code, self.extra = status, message, code, extra or {}


def invalid_link():
	"""The ONE answer for a wrong token, an unknown booking and a link that is over."""
	return PublicError(404, _("This link is not valid or is no longer valid."), "invalid_link")


def message_of(error):
	"""The translated text of a refused booking operation (its `MSG_*` template is a translatable source string)."""
	params = {key: _(value) if key == "field" else value for key, value in error.params.items()}
	return _(error.template).format(**params)


# --- settings, language, limits -----------------------------------------------------------------------------------


def settings():
	return frappe.get_cached_doc("Booking Settings")


def is_enabled():
	return bool(settings().enabled)


def route():
	return (settings().public_route or "book").strip("/")


def offered_languages():
	rows = [row.language for row in settings().languages_offered]
	return [code for code in rows if code in logic.LANGUAGE_NAMES] or list(logic.LANGUAGE_NAMES)


def request_language(explicit=None, use_site=True):
	"""`?lang=` / `?_lang=`, then the language the site keeps for the visitor (the `preferred_language` cookie that the
	language switch of the site sets, or a signed-in user's own language; not for the embed, which is part of another
	site), then the browser, then the default of the settings. Sets `frappe.local.lang`, so the header and footer of
	the site are in the same language, and returns the code."""
	request = getattr(frappe.local, "request", None)
	site = None
	if use_site and request is not None:
		if frappe.session.user != "Guest":
			site = frappe.db.get_value("User", frappe.session.user, "language")
		site = site or request.cookies.get("preferred_language")
	accept = request.headers.get("Accept-Language") if request is not None else None
	lang = logic.negotiate_language(
		explicit if isinstance(explicit, str) else None,
		site,
		accept,
		offered_languages(),
		settings().default_language,
	)
	frappe.local.lang = lang
	return lang


def client_address():
	return str(getattr(frappe.local, "request_ip", None) or "none")


def hit(kind, subject=None, limit=None, seconds=None):
	"""Count one request of `kind` for the client address (or `subject`); returns whether it is within the limit.
	The counter lives in the cache with an expiry, and keeps no raw address."""
	count, window = LIMITS.get(kind, (60, 600))
	limit, seconds = limit or count, seconds or window
	who = hashlib.sha256(f"{kind}:{subject or client_address()}".encode()).hexdigest()[:24]
	cache = frappe.cache()
	key = cache.make_key(f"foss_booking:public:{kind}:{who}")
	number = cache.incr(key)
	if number == 1 or cache.ttl(key) < 0:
		cache.expire(key, seconds)
	return number <= limit


def limited(kind, **kwargs):
	if not hit(kind, **kwargs):
		raise PublicError(429, _("Too many attempts. Please try again later."), "rate_limited")


def secret():
	from frappe.utils.password import get_encryption_key

	return get_encryption_key()


def form_stamp(scope):
	return logic.sign_stamp(secret(), time.time(), scope)


# --- reading services -----------------------------------------------------------------------------------------------


def translated(doctype, name, field, lang):
	return send._translated(doctype, name, field, lang)


def rental_from_text(event, lang):
	"""`from 3 h, 450 UAH per hour` for a rental service (the hourly rate, without VAT: the Item Price of its Item, else
	the price field; the rate of the quote and of the product page)."""
	hours = event.rental_min_hours or 1
	found = rates.rate_of(event)
	rate = logic.money_text(found[0], found[1]) if found else ""
	if rate:
		return _("from {0} h, {1} per hour").format(hours, rate)
	return _("from {0} h").format(hours)


def _service_row(event, lang):
	if event.booking_mode == "Rental":
		return {
			"slug": event.name,
			"title": translated("Booking Offer", event.name, "title", lang),
			"description": translated("Booking Offer", event.name, "description", lang),
			"duration": rental_from_text(event, lang),
			"price": "",
			"rental": True,
		}
	return {
		"slug": event.name,
		"title": translated("Booking Offer", event.name, "title", lang),
		"description": translated("Booking Offer", event.name, "description", lang),
		"duration": logic.duration_text(event.duration_minutes, lang),
		"price": logic.price_text(event.price, event.currency),
	}


def rental_interval(event, params):
	"""`(values, error, instants)` of the four fields of a rental form: the values to show again, a translated error
	(empty when fine or when nothing was asked yet), and the aware UTC `(start, end)` or None. A time that does not
	exist (the clocks change) is refused; the first pass of a repeated hour is taken."""
	values = logic.rental_values(params)
	if not any(values.values()):
		return values, "", None
	times = logic.parse_rental_times(params)
	if not times:
		return values, _(MSG_PICK), None
	zone = load_zone(settings().business_time_zone)
	try:
		start = rental.resolve_wall(zone, times[0], False, "start")[0]
		end = rental.resolve_wall(zone, times[1], False, "end")[0]
		# the cheap limits first: a span of a century, the past or the far future never reach the database
		horizon = rental.loosest_horizon(
			event.horizon_days, [row.get("horizon_days") for row in event.resources]
		)  # the loosest of the product and its machines' overrides: a valid interval is never refused early
		rental.check_span(start, end, datetime.now(UTC), zone, event.rental_max_hours, horizon)
	except RuleError as error:
		return values, message_of(error), None
	return values, "", (start, end)


def rental_quote_text(event, minutes, lang):
	"""The words of the quote: the time, what is billed (whole hours, the minimum) and the total without VAT. The
	hourly rate is the price field of the service; without one only the time is shown."""
	min_hours = event.rental_min_hours or 1
	lines = [_("Rental time: {0}").format(logic.duration_text(minutes, lang))]
	priced = rates.price(event, minutes)
	if priced:
		quoted = priced.quote
		rate = logic.money_text(quoted.rate, priced.currency)
		total = logic.money_text(quoted.net, priced.currency)
		if rate and total:  # a rate too odd to show gives only the time, never a half sentence
			lines.append(_("Billed: {0} h at {1} per hour = {2}").format(quoted.billable_hours, rate, total))
	lines.append(_("A started hour is billed as a whole hour. The minimum is {0} h.").format(min_hours))
	return lines


def rental_check(event, params, lang):
	"""What the rental form shows for the interval asked: `{values, error, lines, free}`. Reads only; the same rules as
	the booking decide, so what the visitor sees is what the booking will do."""
	values, error, instants = rental_interval(event, params)
	out = {"values": values, "error": error, "lines": [], "free": None}
	if not instants:
		return out
	limited("quote")  # every computed quote counts: the Check without a script and a failed form too
	try:
		found = core.rental_quote(event.name, *instants)
	except RuleError as err:
		out["error"] = message_of(err)
		return out
	out["lines"] = rental_quote_text(event, found["minutes"], lang)
	out["free"] = found["free"]
	return out


def quote(params):
	"""The JSON of the quote endpoint: `{ok, error, lines, free}` for the interval in `params` (a rental `slug`)."""
	lang = request_language(params.get("lang"), use_site=False)
	event = get_event(params.get("slug"))
	if event.booking_mode != "Rental":
		raise PublicError(404, _("This page does not exist."), "not_found")
	out = rental_check(event, params, lang)
	return {"ok": bool(out["lines"]), "error": out["error"], "lines": out["lines"], "free": out["free"]}


def services(lang):
	"""The published services that have at least one active resource, by title."""
	rows = []
	for name in frappe.get_all("Booking Offer", filters={"is_published": 1}, pluck="name"):
		event = frappe.get_cached_doc("Booking Offer", name)
		if active_rows(event):
			rows.append(_service_row(event, lang))
	return sorted(rows, key=lambda row: row["title"].lower())


def get_event(slug):
	"""The published service of a slug with its active resources, else `PublicError` 404 (the same for all)."""
	if not isinstance(slug, str) or not slug or not frappe.db.exists("Booking Offer", slug):
		raise PublicError(404, _("This page does not exist."), "not_found")
	event = frappe.get_cached_doc("Booking Offer", slug)
	if not event.is_published or not active_rows(event):
		raise PublicError(404, _("This page does not exist."), "not_found")
	return event


def resources(event, lang):
	return [
		{
			"slug": row.resource,
			"title": translated("Booking Resource", row.resource, "title", lang),
		}
		for row in active_rows(event)
	]


def questions(event, lang):
	rows = []
	for row in event.questions:
		question = frappe.get_cached_doc("Booking Question", row.question)
		rows.append(
			{
				"name": question.name,
				"label": translated("Booking Question", question.name, "label", lang),
				"help": translated("Booking Question", question.name, "help_text", lang),
				"type": question.field_type or "Data",
				"options": [line.strip() for line in (question.options or "").splitlines() if line.strip()],
				"required": bool(row.required or question.required),
				"raw_options": question.options or "",
			}
		)
	return rows


def consent(lang):
	s = settings()
	text = translated("Booking Settings", "Booking Settings", "consent_text", lang)
	terms, privacy_url = logic.safe_url(s.terms_url), logic.safe_url(s.privacy_url)
	return {
		"text": text,
		"terms": terms,
		"privacy": privacy_url,
		"required": bool(text or terms or privacy_url),
	}


def zone_choices(zone, business, full=False, instant=None):
	"""The zones of the select: the common ones, the visitor's and the business zone; every zone with `full`."""
	import zoneinfo

	known = zoneinfo.available_timezones()
	names = known if full else (set(logic.COMMON_ZONES) | {zone, business}) & known
	return logic.zone_options(names, instant or datetime.now(UTC), zone)


# --- slots ----------------------------------------------------------------------------------------------------------


def _slot_version(event):
	cache = frappe.cache()
	value = cache.get(cache.make_key(f"foss_booking:slotsv:{event}"))
	return int(value) if value else 0


def bump_slots(offer):
	cache = frappe.cache()
	cache.incr(cache.make_key(f"foss_booking:slotsv:{offer}"))


def booking_changed(doc, method=None):
	"""`doc_events` of a Booking: after the commit, the cached slot answers of its service are dropped."""
	offer = doc.get("offer")
	if offer:
		frappe.db.after_commit.add(lambda: bump_slots(offer))


def free_slots(event, resource, low, high, now=None):
	"""The free slots of the service between two aware instants, from the short cache when it is still current."""
	cache = frappe.cache()
	key = f"{event}:{resource or ''}:{_slot_version(event)}:{low:%Y%m%d%H%M}:{high:%Y%m%d%H%M}"
	if now is None:
		cached = cache.get_value(f"foss_booking:slots:{key}")
		if cached is not None:
			return cached
	slots = core.get_free_slots(event, low, high, None, resource, now=now)
	slots = [
		{"start_utc": s["start_utc"], "resources": s["resources"], "seats_left": s["seats_left"]}
		for s in slots
	]
	if now is None:
		cache.set_value(f"foss_booking:slots:{key}", slots, expires_in_sec=SLOT_TTL)
	return slots


def picker(event, resource, month, day, zone_name, lang, query=None, form="fb-book", now=None):
	"""What the picker shows: a month grid of the visitor's zone with the days that have free slots, and the slots of
	one day. `query` is what every link of the picker keeps (the language), `form` the id of the form the radio buttons
	belong to. Returns a dict for the template and for the JSON endpoint. `month` is `YYYY-MM` (default: the month of
	the first free slot, looked up a few months ahead), `day` `YYYY-MM-DD` (default: the first free day)."""
	s = settings()
	business = s.business_time_zone
	zone_name = logic.visitor_zone(zone_name, business)
	zone = load_zone(zone_name)
	now = now or datetime.now(UTC)
	today = now.astimezone(zone).date()
	horizon = timedelta(days=(event.horizon_days or s.horizon_days or 60) + 1)
	last = (now + horizon).astimezone(zone).date()
	first_month = (today.year, today.month)
	last_month = (last.year, last.month)
	chosen = logic.parse_month(month)
	if chosen and not first_month <= chosen <= last_month:
		chosen = None

	def load(year, mon):
		low, high = logic.month_range_utc(zone_name, year, mon)
		slots = free_slots(event.name, resource, max(low, now), high)
		return logic.group_by_day(slots, zone_name)

	year, mon = chosen or first_month
	days = load(year, mon)
	if not chosen and not days:
		for step in range(1, 7):
			ahead = logic.shift_month(first_month[0], first_month[1], step)
			if ahead > last_month:
				break
			found = load(*ahead)
			if found:
				(year, mon), days = ahead, found
				break
	next_free = None
	if not days:  # nothing this month: point at the next month that has a free time
		for step in range(1, 13):
			ahead = logic.shift_month(year, mon, step)
			if ahead > last_month:
				break
			found = load(*ahead)
			if found:
				first_day = min(found)
				next_free = (ahead, first_day)
				break
	free = {key: len(items) for key, items in days.items()}
	selected = day if isinstance(day, str) and day in days else (min(days) if days else None)
	names = logic.MONTH_NAMES[lang]
	previous, following = logic.shift_month(year, mon, -1), logic.shift_month(year, mon, 1)
	keep = {**(query or {}), **({"resource": resource} if resource else {}), "tz": zone_name}

	def href(month_value, day_value=""):
		return "?" + urlencode({**keep, "month": month_value, **({"day": day_value} if day_value else {})})

	weeks = logic.month_grid(year, mon, free, today)
	for week in weeks:
		for cell in week:
			if cell["enabled"]:
				cell["href"] = href(logic.month_key(year, mon), cell["date"])
				cell["label"] = wording.format_day(date.fromisoformat(cell["date"]), lang)
	same_zone = zone_name == business or logic.same_clock(zone_name, business, now)
	return {
		"slug": event.name,
		"resource": resource or "",
		"lang": lang,
		"form": form,
		"month": logic.month_key(year, mon),
		"month_label": f"{names[mon - 1]} {year}",
		"previous": logic.month_key(*previous) if previous >= first_month else "",
		"previous_href": href(logic.month_key(*previous)),
		"next": logic.month_key(*following) if following <= last_month else "",
		"next_href": href(logic.month_key(*following)),
		"weekdays": logic.SHORT_WEEKDAYS[lang],
		"weeks": weeks,
		"day": selected or "",
		"day_label": wording.format_day(date.fromisoformat(selected), lang) if selected else "",
		"slots": days.get(selected, []) if selected else [],
		"has_slots": bool(days),
		"next_free": (
			{
				"label": wording.format_day(date.fromisoformat(next_free[1]), lang),
				"href": href(logic.month_key(*next_free[0]), next_free[1]),
				"month": logic.month_key(*next_free[0]),
				"day": next_free[1],
			}
			if next_free
			else None
		),
		"zone": zone_name,
		"zone_label": wording.zone_label(zone, now),
		"zone_after": "" if same_zone else wording.zone_place(zone, now, lang, after=True),
		"business_zone_name": "" if same_zone else wording.zone_place(load_zone(business), now, lang),
	}


# --- book -----------------------------------------------------------------------------------------------------------


def _form_checks(form):
	"""The extension point for a CAPTCHA (plan 6, `frappe_guard`): every function named in the hook
	`foss_booking_form_checks` gets `(form, client address)` and returns False to refuse the form."""
	for path in frappe.get_hooks("foss_booking_form_checks") or []:
		if not frappe.get_attr(path)(form, client_address()):
			raise PublicError(
				403, _("The form could not be sent. Please reload the page and try again."), "refused"
			)


def book(form, embed=False):
	"""The booking form: honeypot, signed timestamp, limits, consent, then `booking_core.book`. Returns the booking
	view of the result page (with the token, shown once). A refusal carries a fresh form stamp in `extra["ts"]`, so a
	page that was open for hours can send the form again without a reload."""
	try:
		return _book(form, embed)
	except PublicError as error:
		slug = form.get("slug")
		if isinstance(slug, str) and slug and frappe.db.exists("Booking Offer", slug):
			error.extra.setdefault("ts", form_stamp(slug))
		raise


def _field_of(error, given_questions):
	"""The form field a refused booking operation is about, for the message next to it."""
	if error.template == MSG_QUESTION_REQUIRED:
		label = error.params.get("question")
		return next((f"q_{q['name']}" for q in given_questions if q["label"] == label), None)
	return FIELDS.get(error.template)


def _book(form, embed):
	lang = request_language(form.get("lang"), use_site=not embed)
	event = get_event(form.get("slug"))
	refused = PublicError(
		400, _("The form could not be sent. Please reload the page and try again."), "refused"
	)
	if str(form.get(HONEYPOT) or "").strip():
		raise refused
	reason = logic.check_stamp(secret(), form.get("ts"), event.name, time.time())
	if reason == "expired":
		raise PublicError(
			400, _("The form was open for too long. Please check your details and send it again."), "expired"
		)
	if reason:
		raise refused
	limited("book")
	_form_checks(form)
	info = consent(lang)
	agreed = str(form.get("consent") or "") in ("1", "on", "true")
	if info["required"] and not agreed:
		raise PublicError(400, _("Please agree to the terms to continue."), "consent", {"field": "consent"})
	booker = {
		"name": form.get("name"),
		"email": form.get("email"),
		"phone": form.get("phone"),
		"notes": form.get("notes"),
		"time_zone": logic.valid_zone(form.get("tz")) or "",
		"language": lang,
		"consent": agreed,
	}
	asked = questions(event, lang)
	given = logic.answers_from_form(form, [(q["name"], q["type"], q["raw_options"]) for q in asked])
	start, end = form.get("start"), None
	if event.booking_mode == "Rental":
		_values, error, instants = rental_interval(event, form)
		if not instants:
			raise PublicError(400, error or _(MSG_PICK), "refused", {"field": "start_date"})
		start, end = instants
	elif form.get("end") or any(form.get(name) for name in logic.RENTAL_FIELDS):
		raise PublicError(400, _(rental.MSG_END_FOR_APPOINTMENT), "refused")  # only a rental has an end
	try:
		result = core.book(
			event.name,
			start,
			booker,
			resource=logic.resource_param(form),
			answers=given,
			source="Embed" if embed else "Page",
			end=end,
		)
	except SlotTaken as error:
		bump_slots(event.name)
		raise PublicError(409, message_of(error), "slot_taken", {"field": "start"}) from None
	except RuleError as error:
		status = getattr(error, "http_status", 400)
		field = _field_of(error, asked)
		raise PublicError(status, message_of(error), "refused", {"field": field} if field else {}) from None
	return booking_view(frappe.get_doc("Booking", result["name"]), lang, token=result["token"])


# --- the booking of a link -----------------------------------------------------------------------------------------


def lookup(public_id, token):
	"""The Booking of a link, or `invalid_link`: the same answer and the same work for a wrong token, an unknown id,
	a malformed value, an erased booking and a booking that is over."""
	limited("token")
	pair = logic.clean_credentials(public_id, token)
	name = core.find_by_token(*pair) if pair else core.find_by_token(None, None)
	if not name:
		raise invalid_link()
	doc = frappe.get_doc("Booking", name)
	if doc.erasure_status in ("Erased", "Erasing") or get_datetime(doc.end_utc) <= _now_db():
		raise invalid_link()
	return doc


def _now_db():
	return booking_logic.to_db(datetime.now(UTC))


def booking_view(doc, lang, token=None):
	"""What a page shows of a booking: the summary rows, the state and the actions this booking allows now."""
	s = settings()
	business = s.business_time_zone or doc.schedule_zone
	zone = logic.valid_zone(doc.booker_time_zone) or business
	start = booking_logic.from_db(get_datetime(doc.start_utc))
	event = frappe.get_cached_doc("Booking Offer", doc.offer)
	people = [
		translated("Booking Resource", name, "title", lang) for name, _seat in core.participants(doc.name)
	]
	now = _now_db()
	status = doc.status
	pending = status == booking_logic.PENDING_CONFIRMATION
	waiting = booking_logic.awaits_owner(status, doc.hold_expires_at, doc.owner_pending_since)
	hold = pending and not waiting
	closed_for_changes = booking_logic.too_late_to_change
	can_cancel = status in (*REQUESTABLE, booking_logic.NEEDS_ATTENTION) and not (
		status == booking_logic.CONFIRMED
		and closed_for_changes(get_datetime(doc.start_utc), now, event.cancel_cutoff_hours)
	)
	can_move = (
		event.booking_mode != "Rental"
		and status in (*REQUESTABLE, booking_logic.NEEDS_ATTENTION)
		and not (
			status == booking_logic.CONFIRMED
			and closed_for_changes(get_datetime(doc.start_utc), now, event.reschedule_cutoff_hours)
		)
	)
	return {
		"public_id": doc.public_id,
		"number": content.display_id(doc.public_id),
		"start_epoch": int(start.timestamp()),
		"token": token,
		"status": status,
		"status_text": STATUS_TEXT[status](),
		"badge": BADGES.get(status, "neutral"),
		"confirmed": status == booking_logic.CONFIRMED,
		"hold": hold,
		"waiting": waiting,
		"hold_minutes": s.email_confirmation_hold_minutes or 15,
		"service": translated("Booking Offer", doc.offer, "title", lang),
		"slug": doc.offer,
		"resource_names": people,
		"resource": doc.resource,
		"collective": len(people) > 1,
		"when": wording.format_when(start, zone, business or "UTC", lang),
		"when_business": (
			wording.format_when(start, business, business, lang)
			if business and not logic.same_clock(zone, business, start)
			else ""
		),
		"zone": zone,
		"duration": logic.duration_text(doc.duration_minutes, lang),
		"until": (
			wording.format_when(
				booking_logic.from_db(get_datetime(doc.end_utc)), zone, business or "UTC", lang
			)
			if event.booking_mode == "Rental"
			else ""
		),
		"rental": event.booking_mode == "Rental",
		"place": content.clean_line(doc.location_snapshot, 1000),
		"can_cancel": can_cancel,
		"can_move": can_move,
		"can_calendar": bool(doc.status == booking_logic.CONFIRMED and send._organizer(s)[1]),
		"cancel_hours": event.cancel_cutoff_hours,
		"move_hours": event.reschedule_cutoff_hours,
		"policy": wording.policy_line(lang, event.cancel_cutoff_hours, event.reschedule_cutoff_hours) or "",
	}


def ics_file(doc, lang, token):
	"""`(file name, text)` of the invitation of a Confirmed booking, built like the one of the confirmation mail."""
	s = settings()
	people = send._participants(doc.name)
	title = translated("Booking Offer", doc.offer, "title", lang)
	start, end = (
		booking_logic.from_db(get_datetime(doc.start_utc)),
		booking_logic.from_db(get_datetime(doc.end_utc)),
	)
	links = content.build_links(frappe.utils.get_url(), route(), doc.public_id, token)
	values = {
		"event_title": content.clean_line(title),
		"booker_name": content.clean_line(doc.booker_name),
		"location": content.clean_line(doc.location_snapshot, 1000),
	}
	built = send._calendar_file(
		doc,
		s,
		"confirmation",
		content.BOOKER,
		people,
		values,
		content.clean_line(title),
		lang,
		links,
		start,
		end,
	)
	if not built:
		raise invalid_link()
	return f"booking-{doc.public_id}.ics", built[0]


def confirm(public_id, token, lang):
	doc = lookup(public_id, token)
	try:
		core.activate_booking(doc.name, token=token)
	except SlotTaken as error:
		raise PublicError(409, message_of(error), "slot_taken", {"slug": doc.offer}) from None
	except frappe.DoesNotExistError:
		raise invalid_link() from None
	return booking_view(frappe.get_doc("Booking", doc.name), lang, token=token)


def cancel(public_id, token, lang):
	doc = lookup(public_id, token)
	try:
		core.cancel_booking(doc.name, by="Booker")
	except RuleError as error:
		raise PublicError(getattr(error, "http_status", 400), message_of(error), "refused") from None
	return booking_view(frappe.get_doc("Booking", doc.name), lang)


def reschedule(public_id, token, start, lang):
	doc = lookup(public_id, token)
	try:
		result = core.reschedule_booking(doc.name, start, by="Booker")
	except SlotTaken as error:
		bump_slots(doc.offer)
		raise PublicError(409, message_of(error), "slot_taken", {"slug": doc.offer}) from None
	except RuleError as error:
		raise PublicError(getattr(error, "http_status", 400), message_of(error), "refused") from None
	return booking_view(frappe.get_doc("Booking", doc.name), lang, token=result.get("token") or token)


# --- a new link ------------------------------------------------------------------------------------------------------


def request_new_link(public_id, email, lang):
	"""`send me a new link`: the SAME answer and the same work whatever the address and the number are. The request only
	checks the format, counts and queues a job. Nothing is renewed here or in the job."""
	limited("link")
	try:
		digest = booking_logic.email_hash(email, secret_salt())
	except BookingError:
		raise PublicError(400, _("Enter a valid e-mail address."), "email", {"field": "email"}) from None
	frappe.enqueue(
		"foss_booking.pages.service.process_link_request",
		queue="short",
		public_id=content.normalise_id(public_id),
		email_hash=digest,
		language=lang,
		enqueue_after_commit=False,
	)
	return {
		"message": _(
			"If this address has bookings that are still open, we have sent a message with a link to them."
		)
	}


def secret_salt():
	from frappe.utils.password import get_encryption_key

	return get_encryption_key()


def open_bookings(email_hash, public_id=""):
	"""The open future bookings of an address (or the one numbered), soonest first; nothing is changed."""
	filters = {"booker_email_hash": email_hash, "status": ["in", REQUESTABLE]}
	if public_id:
		filters["public_id"] = public_id
	rows = frappe.get_all(
		"Booking",
		filters=filters,
		fields=[
			"name",
			"status",
			"hold_expires_at",
			"end_utc",
			"erasure_status",
			"booker_email",
			"booker_email_hash",
			"booker_name",
		],
		order_by="start_utc",
	)
	now = _now_db()
	return [
		row
		for row in rows
		if get_datetime(row.end_utc) > now and row.erasure_status not in ("Erased", "Erasing")
	][:LISTED_BOOKINGS]


def _links_key(nonce_hash):
	return f"foss_booking:links:{nonce_hash}"


def process_link_request(public_id, email_hash, language=None):
	"""The job of `request_new_link`: when the address has open bookings and its daily mail cap allows, ONE mail with
	ONE one-time address (only its hash is kept, in the cache, for a day). No token is renewed and no booking is
	changed, so a stranger who types somebody's address can cause at most one mail and loses nothing for the owner.
	Nothing is counted when nothing matches. Returns the number of mails queued."""
	rows = open_bookings(email_hash, public_id)
	if not rows:
		return 0
	cap = settings().max_mails_per_recipient_per_day or 6
	if not hit("link", subject=f"mail:{email_hash}", limit=cap, seconds=24 * 3600):
		return 0
	if not send._within_rate_limit(
		rows[0], settings()
	):  # the link mail counts in the same daily cap as every mail
		return 0
	nonce, nonce_hash = privacy_logic.new_link_token()
	frappe.cache().set_value(
		_links_key(nonce_hash), {"email_hash": email_hash, "public_id": public_id}, expires_in_sec=LINKS_TTL
	)
	queued = send.send_bookings_link(rows[0].name, rows[0].booker_email, rows[0].booker_name, nonce, language)
	frappe.db.commit()
	return 1 if queued else 0


def my_bookings(nonce, lang):
	"""The POST of the "your bookings" page: use the one-time address up (one atomic delete decides who wins), then
	renew the token of each open booking of the address and return their views, each with its token (shown once)."""
	limited("token")
	pair = logic.clean_credentials("x", nonce)
	if not pair:
		raise invalid_link()
	cache = frappe.cache()
	key = _links_key(privacy_logic.presented_hash(nonce))
	data = cache.get_value(key)
	if not data or cache.delete(cache.make_key(key)) != 1:
		raise invalid_link()
	views = []
	for row in open_bookings(data["email_hash"], data.get("public_id") or ""):
		issued = issue_token()
		frappe.db.set_value("Booking", row.name, "token_hash", issued.token_hash, update_modified=False)
		views.append(booking_view(frappe.get_doc("Booking", row.name), lang, token=issued.token))
	frappe.db.commit()
	return views


# --- data rights -----------------------------------------------------------------------------------------------------


def data_request(kind, public_id, token, lang):
	"""The export or erasure link requested from the manage page: the privacy service of M3c."""
	limited("data")
	if not logic.clean_credentials(public_id, token):
		raise invalid_link()
	return privacy.record_request(kind, None, public_id, token, lang)


def data_link(kind, nonce, lang):
	"""Use the one-time link of a data request: the export document, or the message of the accepted erasure."""
	limited("data")
	pair = logic.clean_credentials("x", nonce)
	if not pair:
		raise invalid_link()
	try:
		result = privacy.download(nonce, lang) if kind == "download" else privacy.confirm_erasure(nonce, lang)
	except frappe.ValidationError:
		raise invalid_link() from None
	frappe.db.commit()
	return result


def dump_json(value):
	return json.dumps(value, ensure_ascii=False, indent=2, default=str)
