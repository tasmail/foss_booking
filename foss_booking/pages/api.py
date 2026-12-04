"""The JSON endpoints of the public pages (milestone M4): whitelisted, open to guests, counted by `service.hit`.
`slots` is GET only, every action is POST only. An answer is `{"ok": true, ...}` or `{"ok": false, "error", "code"}`
with the HTTP status of the refusal (400, 403, 404, 409, 429, 503); a stack trace is never part of it.

The pages use `slots` and `book` (the picker and the form); `confirm`, `get_booking`, `cancel`, `reschedule` and
`send_manage_link` are the same actions as the forms of the manage pages, for another client of the same site.
"""

import functools

import frappe

from foss_booking.booking_core.errors import BookingError
from foss_booking.pages import logic, render, service
from foss_booking.pages.service import PublicError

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
def slots(slug=None, month=None, day=None, specialist=None, tz=None, lang=None, form="fb-book"):
	"""The picker for a service: the month grid of the visitor's zone and the slots of one day, as data and as the
	HTML of the picker. The answer is cached for a few seconds and starts again after any change of a booking."""
	lang = service.request_language(lang, use_cookie=False)
	service.limited("slots")
	event = service.get_event(slug)
	choices = [row["slug"] for row in service.specialists(event, lang)]
	chosen = specialist if specialist in choices and event.assignment == "Customer chooses" else None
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
def rental_quote(slug=None, lang=None, start_date=None, start_time=None, end_date=None, end_time=None):
	"""The quote of a rental interval for the form: the time, what is billed, whether the machine is free. Reads only;
	the same rules as the booking; a per-address limit."""
	params = {
		"slug": slug,
		"lang": lang,
		"start_date": start_date,
		"start_time": start_time,
		"end_date": end_date,
		"end_time": end_time,
	}
	return service.quote(params)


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
			form.get("specialist") or None,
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
	lang = service.request_language(_form().get("lang"), use_cookie=False)
	doc = service.lookup(id, t)
	view = service.booking_view(doc, lang)
	return {"ok": True, **{k: v for k, v in view.items() if k != "token"}}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def confirm(id=None, t=None):
	lang = service.request_language(_form().get("lang"), use_cookie=False)
	view = service.confirm(id, t, lang)
	return {"ok": True, **{k: v for k, v in view.items() if k != "token"}}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def cancel(id=None, t=None):
	lang = service.request_language(_form().get("lang"), use_cookie=False)
	view = service.cancel(id, t, lang)
	return {"ok": True, **{k: v for k, v in view.items() if k != "token"}}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def reschedule(id=None, t=None, start=None):
	"""Move a booking. The new token is returned once (the old link dies with the move) and also mailed."""
	lang = service.request_language(_form().get("lang"), use_cookie=False)
	view = service.reschedule(id, t, start, lang)
	return {"ok": True, **view}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@_guarded
def send_manage_link(id=None, email=None):
	"""`Send me a new link`: the same answer for every id and address."""
	lang = service.request_language(_form().get("lang"), use_cookie=False)
	return {"ok": True, **service.request_new_link(id, email, lang)}


def add_headers(response, request):
	"""`after_request` hook: the answers of these endpoints are never stored, sniffed or indexed."""
	if request.path.startswith(JSON_PREFIX):
		for key, value in logic.response_headers(logic.DATA).items():
			response.headers[key] = value
		response.headers["X-Robots-Tag"] = "noindex, nofollow"
		frappe.local.cookie_manager.cookies.clear()  # no cookie on a JSON answer, a shared cache must never see one
