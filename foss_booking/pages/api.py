"""The JSON endpoints of the public pages (milestone M4): whitelisted, open to guests, counted by `service.hit`.
`slots` is GET only, every action is POST only. An answer is `{"ok": true, ...}` or `{"ok": false, "error", "code"}`
with the HTTP status of the refusal (400, 403, 404, 409, 429, 503); a stack trace is never part of it.

The pages use `slots` and `book` (the picker and the form); `confirm`, `get_booking`, `cancel`, `reschedule` and
`send_manage_link` are the same actions as the forms of the manage pages, for another client of the same site.
"""

import functools
from datetime import datetime

import frappe
from frappe import _

from foss_booking.booking_core.errors import BookingError
from foss_booking.engine import rental
from foss_booking.engine.tz import UTC, load_zone
from foss_booking.pages import logic, render, service
from foss_booking.pages.service import PublicError
from foss_booking.rental import days as rental_days_logic

JSON_PREFIX = "/api/method/foss_booking.pages.api."


def _fail(status, message, code="error", extra=None):
	frappe.local.response["http_status_code"] = status
	return {"ok": False, "error": message, "code": code, **(extra or {})}


def _guarded(function):
	"""Off => 404 for everything; a refusal is a clean JSON answer; an unexpected error is logged and neutral."""

	@functools.wraps(function)
	def wrapper(*args, **kwargs):
		if not service.is_enabled():
			return _fail(404, "Not found", "not_found")
		try:
			return function(*args, **kwargs)
		except PublicError as error:
			return _fail(error.status, error.message, error.code, error.extra)
		except BookingError as error:
			return _fail(error.http_status, service.message_of(error), "refused")
		except Exception:  # noqa: BLE001 - no stack trace to the client; the Error Log has it
			frappe.db.rollback()
			frappe.log_error(title="Booking: public endpoint failed")
			frappe.db.commit()
			return _fail(500, frappe._("The booking system could not answer. Please try again in a moment."))

	return wrapper


def _page_context(lang, embed=False):
	return {"route": "/" + service.route(), "embed": embed, "lang": lang}


@frappe.whitelist(allow_guest=True, methods=["GET"])
@_guarded
def slots(slug=None, month=None, day=None, resource=None, tz=None, lang=None, form="fb-book"):
	"""The picker for a service: the month grid of the visitor's zone and the slots of one day, as data and as the
	HTML of the picker. The answer is cached for a few seconds and starts again after any change of a booking."""
	lang = service.request_language(lang, use_site=False)
	service.limited("slots")
	event = service.get_event(slug)
	choices = [row["slug"] for row in service.resources(event, lang)]
	chosen = resource if resource in choices and event.assignment == "Customer chooses" else None
	if event.assignment == "Customer chooses" and not chosen and choices:
		chosen = choices[0]
	query = {"lang": lang}
	picker = service.picker(
		event,
		chosen,
		month,
		day,
		tz,
		lang,
		query=query,
		form=form if form in ("fb-book", "fb-move") else "fb-book",
	)
	html = render.jinja().get_template("booking/_picker.html").render(p=picker)
	return {
		"ok": True,
		"month": picker["month"],
		"day": picker["day"],
		"zone": picker["zone"],
		"slots": [slot["start_utc"] for slot in picker["slots"]],
		"html": html,
	}


@frappe.whitelist(allow_guest=True, methods=["GET"])
@_guarded
def rental_days(item_code=None, month=None, start=None):
	"""The days of the rental calendar of a product: `starts`, the instants (UTC, `2026-12-07T06:00:00Z`) a rental can
	start at, by the local date of the business zone, for the month `YYYY-MM` (default: this month); with `start` (an
	instant of the starts) `ends` instead, the instants such a rental can end at in the month. The business zone is
	named in `zone`. Built on the engine that checks the period (`rental.free_units`), so a day that is offered is one
	that `shop.quote` accepts; the final word stays with `shop.add_to_cart`. No personal data; counted per client
	address and cached like `slots`."""
	from foss_booking import shop

	service.limited("days")
	offer = shop.rental_offer(item_code) if isinstance(item_code, str) else None
	zone = service.settings().business_time_zone
	if not offer or not zone:
		raise PublicError(404, _("This page does not exist."), "not_found")
	now = datetime.now(UTC)
	chosen = logic.parse_month(month) if month else None
	if month and not chosen:
		raise PublicError(400, _("Choose a valid month."), "bad_month")
	if not chosen:
		today = now.astimezone(load_zone(zone)).date()
		chosen = (today.year, today.month)
	moment = rental_days_logic.parse_stamp(start) if start else None
	if start and not moment:
		raise PublicError(400, _(rental.MSG_BAD_START), "bad_start")
	return {"ok": True, **service.rental_days(offer, chosen[0], chosen[1], moment)}


def _form():
	return frappe.local.form_dict


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def book():
	"""Send the booking form. A taken time is a 409 with the fresh picker for the same month."""
	form = {key: value for key, value in _form().items() if isinstance(value, str)}
	embed = form.get("embed") == "1"
	try:
		view = service.book(form, embed=embed)
	except PublicError as error:
		if error.code != "slot_taken":
			raise
		event = service.get_event(form.get("slug"))
		lang = frappe.local.lang
		picker = service.picker(
			event,
			logic.resource_param(form),
			form.get("month"),
			None,
			form.get("tz"),
			lang,
			query={"lang": lang},
		)
		html = render.jinja().get_template("booking/_picker.html").render(p=picker)
		raise PublicError(409, error.message, "slot_taken", {**error.extra, "html": html}) from None
	html = (
		render.jinja()
		.get_template("booking/_result.html")
		.render(result=view, page=_page_context(frappe.local.lang, embed))
	)
	return {"ok": True, "status": view["status"], "public_id": view["public_id"], "html": html}


def _credentials():
	form = _form()
	return form.get("id"), form.get("t")


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def get_booking(id=None, t=None):
	lang = service.request_language(_form().get("lang"), use_site=False)
	doc = service.lookup(id, t)
	view = service.booking_view(doc, lang)
	return {"ok": True, **{k: v for k, v in view.items() if k != "token"}}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def confirm(id=None, t=None):
	lang = service.request_language(_form().get("lang"), use_site=False)
	view = service.confirm(id, t, lang)
	return {"ok": True, **{k: v for k, v in view.items() if k != "token"}}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def cancel(id=None, t=None):
	lang = service.request_language(_form().get("lang"), use_site=False)
	view = service.cancel(id, t, lang)
	return {"ok": True, **{k: v for k, v in view.items() if k != "token"}}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def reschedule(id=None, t=None, start=None):
	"""Move a booking. The new token is returned once (the old link dies with the move) and also mailed."""
	lang = service.request_language(_form().get("lang"), use_site=False)
	view = service.reschedule(id, t, start, lang)
	return {"ok": True, **view}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def send_manage_link(id=None, email=None):
	"""`Send me a new link`: the same answer for every id and address."""
	lang = service.request_language(_form().get("lang"), use_site=False)
	return {"ok": True, **service.request_new_link(id, email, lang)}


def add_headers(response, request):
	"""`after_request` hook: the answers of these endpoints are never stored, sniffed or indexed."""
	if request.path.startswith(JSON_PREFIX):
		for key, value in logic.response_headers(logic.DATA).items():
			response.headers[key] = value
		response.headers["X-Robots-Tag"] = "noindex, nofollow"
		frappe.local.cookie_manager.cookies.clear()  # no cookie on a JSON answer, a shared cache must never see one
