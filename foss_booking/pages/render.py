"""The public pages (milestone M4): a Frappe page renderer (`page_renderer` hook) that answers every path under the
public route of Booking Settings, with its own Jinja templates, headers and 404. Needs a site: covered by
`tests/integration`.

Why a renderer and not `www` pages: the route is a setting (`public_route`), a `www` folder name is fixed, and a page
renderer lets this app set the response headers itself (CSP, frame rules, cache) without an `after_request` hook or
any change of the core. While `enabled` is off every path of the route is a plain 404.
"""

import functools
import hashlib
import json
import secrets
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.website.page_renderers.base_renderer import BaseRenderer
from jinja2 import Environment, FileSystemLoader
from werkzeug.wrappers import Response

from foss_booking.design import tokens as design
from foss_booking.engine.tz import UTC, load_zone
from foss_booking.integration import effective_colour
from foss_booking.notify import content, layout
from foss_booking.pages import logic, service
from foss_booking.pages.service import PublicError
from foss_booking.privacy import logic as privacy_logic

APP = Path(__file__).resolve().parent.parent
TEMPLATES = APP / "templates"
KEEP = ("theme", "month", "day", "specialist", "tz")  # the parameters a language link keeps


@functools.lru_cache(maxsize=1)
def jinja():
	env = Environment(
		loader=FileSystemLoader(str(TEMPLATES)), autoescape=True, trim_blocks=True, lstrip_blocks=True
	)
	env.globals["_"] = _
	return env


@functools.lru_cache(maxsize=8)
def asset_version(name):
	"""A short hash of an asset file, so a changed file is fetched again (the file is a static asset of the site)."""
	return hashlib.sha256((APP / "public" / name).read_bytes()).hexdigest()[:10]


def js_strings():
	"""The words the page script shows, in the language of the request: `{key: text}` (one `_()` call each)."""
	return {
		"loading": _("Loading times..."),
		"sending": _("Sending..."),
		"book": _("Book"),
		"error": _("Something went wrong. Please try again."),
		"network": _("The connection failed. Please try again."),
		"no_choice": _("Choose a time first."),
		"blocked": _("The booking form could not be loaded here. Open the page in a new window."),
		"open_page": _("Open the booking page"),
		"v_required": _("Please fill in this field."),
		"v_email": _("Enter a valid e-mail address."),
		"v_slot": _("Choose a time first."),
		"v_consent": _("Please agree to the terms to continue."),
		"v_errors": _("Please correct the marked fields."),
		"send_request": _("Send request"),
		"rental_free": _("The machine is free at this time."),
		"rental_busy": _("The machine is not free at this time. Please choose another time."),
		"rental_free_any": _("A machine is free at this time."),
		"rental_busy_any": _("No machine is free at this time. Please choose another time."),
	}


# --- the page --------------------------------------------------------------------------------------------------------


class Page:
	"""One response: a template with its context, the status, the kind of headers, and what the page script needs."""

	def __init__(self, template, status=200, kind=logic.PAGE, indexable=False, **context):
		self.template, self.status, self.kind, self.indexable, self.context = (
			template,
			status,
			kind,
			indexable,
			context,
		)


def _request():
	return frappe.local.request


def _params():
	"""The parameters of the request, query and form together (the form wins)."""
	return {**_request().args.to_dict(), **_request().form.to_dict()}


def _chrome(
	lang, kind, embed, title, description="", state=None, action="", indexable=False, path="", query=None
):
	"""The context every template shares: the design tokens, the brand, the language links, the headers inputs."""
	s = service.settings()
	base = frappe.utils.get_url()
	tokens = design.apply_brand(
		design.default_tokens(), effective_colour(s.brand_colour), s.logo, s.business_name, base
	)
	prefix = "/" + service.route()
	origins = logic.clean_origins([row.origin for row in s.embed_allowed_origins])
	query = {key: value for key, value in (query or {}).items() if key in KEEP and value}
	offered = service.offered_languages()
	languages = [
		{
			"code": code,
			"name": logic.LANGUAGE_NAMES[code],
			"current": code == lang,
			"href": f"{path}?{urlencode({**query, 'lang': code})}",
		}
		for code in offered
	]
	theme = query.get("theme") if query.get("theme") in ("light", "dark") else ""
	if embed:
		theme = theme or ""
	texts = {code: s.get(f"footer_text_{code}") for code in logic.LANGUAGE_NAMES}
	return {
		"lang": lang,
		"title": f"{title} - {s.business_name}"
		if s.business_name and title
		else (title or s.business_name or ""),
		"description": description,
		"robots": "index, follow" if indexable else "noindex, nofollow",
		"canonical": f"{base.rstrip('/')}{path}" if indexable else "",
		"alternates": [(code, f"{base.rstrip('/')}{path}?lang={code}") for code in offered]
		if kind == logic.PAGE
		else [],
		"nonce": secrets.token_urlsafe(16),
		"css_vars": design.css_variables(tokens),
		"css_url": f"/assets/foss_booking/css/booking.css?v={asset_version('css/booking.css')}",
		"js_url": f"/assets/foss_booking/js/booking.js?v={asset_version('js/booking.js')}",
		"logo": tokens.get("logo", ""),
		"business_name": s.business_name or "",
		"contact_email": content.clean_line(s.contact_email),
		"footer_text": content.pick_footer(texts, lang, s.default_language),
		"terms": logic.safe_url(s.terms_url),
		"privacy": logic.safe_url(s.privacy_url),
		"embed": embed,
		"theme": theme,
		"route": prefix,
		"home": prefix,
		"origins": origins,
		"i18n_json": json.dumps(js_strings(), ensure_ascii=False).replace("<", "\\u003c"),
		"page": {
			"languages": languages,
			"state": state,
			"action": action,
			"route": prefix,
			"lang": lang,
			"embed": embed,
			"notice": "",
			"error": "",
		},
	}


def _image_origin(url):
	if url.startswith("https://"):
		return "https://" + url[8:].split("/", 1)[0]
	return ""


def _finish(page, chrome):
	"""The response of a page: the HTML and the headers of its kind."""
	context = {**chrome, **page.context}
	context["page"] = {**chrome["page"], **page.context.get("page", {})}
	html = jinja().get_template(page.template).render(**context)
	headers = logic.response_headers(
		page.kind,
		nonce=chrome["nonce"],
		origins=chrome["origins"],
		image_origin=_image_origin(chrome["logo"]),
		indexable=page.indexable,
	)
	return html, headers


# --- routes ----------------------------------------------------------------------------------------------------------


def _service_context(event, lang, embed, params, values=None, error="", errors=None, result=None):
	"""The context of a service page; the picker is for the visitor's zone, the month and the day asked."""
	s = service.settings()
	query = {"lang": lang, "theme": logic.clean_theme(params.get("theme"))}
	specialists = service.specialists(event, lang)
	choose = event.assignment == "Customer chooses" and len(specialists) > 1
	chosen = (
		params.get("specialist") if params.get("specialist") in [x["slug"] for x in specialists] else None
	)
	if event.assignment == "Customer chooses" and not chosen and specialists:
		chosen = specialists[0]["slug"]
	if event.assignment != "Customer chooses":
		chosen = None
	zone_name = logic.visitor_zone(params.get("tz"), s.business_time_zone)
	picker = service.picker(
		event,
		chosen,
		params.get("month"),
		params.get("day"),
		zone_name,
		lang,
		query={k: v for k, v in query.items() if v},
	)
	path = f"/{service.route()}/{'embed/' if embed else ''}{event.name}"
	full = params.get("zones") == "all"
	desc_head, desc_rest = logic.split_text(
		service.translated("Booking Event Type", event.name, "description", lang)
	)
	return {
		"p": picker,
		"result": result,
		"s": {
			"title": service.translated("Booking Event Type", event.name, "title", lang),
			"description": service.translated("Booking Event Type", event.name, "description", lang),
			"duration": logic.duration_text(event.duration_minutes, lang),
			"price": logic.price_text(event.price, event.currency),
			"action": path,
			"choose_specialist": choose,
			"specialists": specialists,
			"specialist": chosen or "",
			"team": ", ".join(x["title"] for x in specialists)
			if event.assignment != "Customer chooses"
			else "",
			"zones": service.zone_choices(zone_name, service.settings().business_time_zone, full),
			"zones_all": full,
			"zones_href": "?"
			+ urlencode({**{k: v for k, v in query.items() if v}, "tz": zone_name, "zones": "all"}),
			"desc_head": desc_head,
			"desc_rest": desc_rest,
			"errors": errors or {},
			"questions": service.questions(event, lang),
			"consent": service.consent(lang),
			"form": values or {},
			"filter_state": {k: v for k, v in {"lang": lang, "theme": query["theme"]}.items() if v},
			"post_state": {
				"slug": event.name,
				"lang": lang,
				"ts": service.form_stamp(event.name),
				"month": picker["month"],
				"day": picker["day"],
				**({"specialist": chosen} if chosen else {}),
				**({"theme": query["theme"]} if query["theme"] else {}),
			},
		},
		"page": {"error": error},
	}, path


def _rental_context(event, lang, embed, params, values=None, error="", errors=None, result=None):
	"""The context of a rental page: the product, the rate, the form for the interval (checked again here when it was
	sent with `Check`), and the details form. Same shape as `_service_context`."""
	s = service.settings()
	query = {"lang": lang, "theme": logic.clean_theme(params.get("theme"))}
	specialists = service.specialists(event, lang)
	choose = event.assignment == "Customer chooses" and len(specialists) > 1
	chosen = (
		params.get("specialist") if params.get("specialist") in [x["slug"] for x in specialists] else None
	)
	if choose and not chosen:
		chosen = specialists[0]["slug"]
	path = f"/{service.route()}/{'embed/' if embed else ''}{event.name}"
	check = (
		service.rental_check(event, params, lang)
		if not result
		else {"values": {}, "error": "", "lines": [], "free": None}
	)
	desc_head, desc_rest = logic.split_text(
		service.translated("Booking Event Type", event.name, "description", lang)
	)
	return {
		"result": result,
		"s": {
			"slug": event.name,
			"title": service.translated("Booking Event Type", event.name, "title", lang),
			"description": service.translated("Booking Event Type", event.name, "description", lang),
			"from_text": service.rental_from_text(event, lang),
			"action": path,
			"zone_text": layout.zone_label(load_zone(s.business_time_zone), datetime.now(UTC)),
			"rental": {
				**check,
				"fields": check["values"],
				"times": logic.time_options(event.slot_step_minutes),
			},
			"choose_specialist": choose,
			"specialists": specialists,
			"specialist": chosen or "",
			"desc_head": desc_head,
			"desc_rest": desc_rest,
			"errors": errors or {},
			"questions": service.questions(event, lang),
			"consent": service.consent(lang),
			"form": values or {},
			"filter_state": {k: v for k, v in {"lang": lang, "theme": query["theme"]}.items() if v},
			"post_state": {
				"slug": event.name,
				"lang": lang,
				"ts": service.form_stamp(event.name),
				**({"theme": query["theme"]} if query["theme"] else {}),
			},
		},
		"page": {"error": error},
	}, path


def route_list(params, lang, embed=False):
	"""The list of services. The framed variant (`/<route>/embed`) is never indexed, and every link inside it stays
	in the frame: it points to `/<route>/embed/<slug>` (with the theme) and opens in the frame itself."""
	rows = service.services(lang)
	prefix = f"/{service.route()}" + ("/embed" if embed else "")
	theme = f"&theme={params['theme']}" if embed and params.get("theme") else ""
	for row in rows:
		row["href"] = f"{prefix}/{row['slug']}?lang={lang}{theme}"
	indexable = bool(service.settings().allow_indexing) and not embed
	chrome = _chrome(
		lang,
		logic.EMBED if embed else logic.PAGE,
		embed,
		_("Book an appointment"),
		indexable=indexable,
		path=prefix,
		query=params,
	)
	page = Page(
		"booking/list.html",
		kind=logic.EMBED if embed else logic.PAGE,
		indexable=indexable,
		services=rows,
	)
	return page, chrome


def _done_view(event, lang, kind, epoch, number, params):
	"""The result page of a redirect after the form POST: the summary without a token, from the signed address."""
	if (
		event.booking_mode == "Rental"
	):  # a rental shows its real interval (the address is signed, so this is safe)
		name = frappe.db.get_value("Booking", {"public_id": number}, "name")
		if name:
			view = service.booking_view(frappe.get_doc("Booking", name), lang)
			return {
				**view,
				"token": None,
				"hold": kind == "hold",
				"waiting": kind == "waiting",
				"confirmed": kind == "ok",
				"sent": kind == "ok",
			}
	s = service.settings()
	business = s.business_time_zone
	zone = logic.visitor_zone(params.get("tz"), business)
	start = datetime.fromtimestamp(epoch, UTC)
	return {
		"public_id": number,
		"number": content.display_id(number),
		"token": None,
		"status": "",
		"status_text": {
			"hold": _("Waiting for confirmation"),
			"waiting": _("Waiting for confirmation"),
			"ok": _("Confirmed"),
		}[kind],
		"badge": "ok" if kind == "ok" else "neutral",
		"confirmed": kind == "ok",
		"hold": kind == "hold",
		"waiting": kind == "waiting",
		"hold_minutes": s.email_confirmation_hold_minutes or 15,
		"service": service.translated("Booking Event Type", event.name, "title", lang),
		"specialist_names": [],
		"when": layout.format_when(start, zone, business or "UTC", lang),
		"when_business": "",
		"duration": logic.duration_text(event.duration_minutes, lang),
		"place": "",
		"can_calendar": False,
		"sent": kind == "ok",
	}


def route_service(slug, params, lang, embed, post):
	event = service.get_event(slug)
	values, error, errors, status, result = None, "", {}, 200, None
	path = f"/{service.route()}/{'embed/' if embed else ''}{slug}"
	if post:
		form = {**params, "slug": slug}
		try:
			view = service.book(form, embed=embed)
		except PublicError as err:
			if err.status == 404:
				raise
			status = err.status
			if err.extra.get("field"):
				errors = {err.extra["field"]: err.message}
			else:
				error = err.message
			values = {k: v for k, v in params.items() if k not in ("company_url", "start", "consent")}
			values.pop("ts", None)
		else:  # post, redirect, get: a reload shows the page again and sends nothing
			kind = "ok" if view["confirmed"] else "hold" if view["hold"] else "waiting"
			start = view["start_epoch"]
			query = {
				"lang": lang,
				"done": logic.sign_done(service.secret(), slug, kind, start, view["public_id"]),
			}
			if params.get("tz"):
				query["tz"] = params["tz"]
			if logic.clean_theme(params.get("theme")):
				query["theme"] = params["theme"]
			return Response(status=303, headers={"Location": f"{path}?{urlencode(query)}"}), None
	elif params.get("done"):
		checked = logic.check_done(service.secret(), params.get("done"), slug)
		if checked:
			result = _done_view(event, lang, *checked[:2], checked[2], params)
	rental = event.booking_mode == "Rental"
	context, path = (_rental_context if rental else _service_context)(
		event,
		lang,
		embed,
		{**params, "month": params.get("month"), "day": params.get("day")},
		values,
		error,
		errors,
		result,
	)
	kind = logic.EMBED if embed else logic.PAGE
	title = context["s"]["title"]
	index = bool(service.settings().allow_indexing) and not embed and not post and not result
	chrome = _chrome(
		lang,
		kind,
		embed,
		title,
		description=content.clean_line(context["s"]["description"], 300),
		indexable=index,
		path=path,
		query={**params, "lang": lang},
	)
	page = Page(
		"booking/rental.html" if rental else "booking/service.html",
		status=status,
		kind=logic.TOKEN if result and not embed else kind,
		indexable=index,
		**context,
	)
	return page, chrome


def _token_chrome(lang, embed, title, state=None, action="", path=""):
	return _chrome(lang, logic.TOKEN, embed, title, state=state, action=action, path=path)


def _booking_state(view, lang):
	return {"id": view["public_id"], "t": view["token"], "lang": lang}


def route_confirm(params, lang, post):
	path = f"/{service.route()}/confirm"
	result = None
	if post:
		try:
			view = service.confirm(params.get("id"), params.get("t"), lang)
			view["token"] = None if not view["confirmed"] else params.get("t")
			result = view
		except PublicError as err:
			if err.status == 429:
				raise
			if err.code == "slot_taken":
				return _error_page(
					lang,
					err.status,
					err.message,
					back=f"/{service.route()}/{err.extra['slug']}?lang={lang}",
					label=_("Choose another time"),
				)
			raise
	chrome = _token_chrome(lang, False, _("Confirm your booking"), state=None, action=path, path=path)
	page = Page(
		"booking/token.html",
		kind=logic.TOKEN,
		mode="confirm",
		result=result,
		lang=lang,
		values={"id": ""},
	)
	return page, chrome


def _manage_page(lang, view, notice="", error="", action="", status=200, picker=None):
	path = f"/{service.route()}/manage"
	state = _booking_state(view, lang) if view else None
	chrome = _token_chrome(lang, False, _("Your booking"), state=state, action=path, path=path)
	page = Page(
		"booking/token.html",
		status=status,
		kind=logic.TOKEN,
		mode="manage",
		view=view,
		lang=lang,
		action=action,
		values={"id": ""},
		p=picker,
		page={"notice": notice, "error": error},
	)
	return page, chrome


def _reschedule_picker(view, params, lang):
	"""The picker of the manage page. Its month and day controls are POST buttons that carry the booking number and the
	token in the form (never in an address), so they work without a script; a month button (`goto`) or a day button
	(`pick`) says what to show."""
	event = frappe.get_cached_doc("Booking Event Type", view["slug"])
	specialist = view["specialist"] if event.assignment == "Customer chooses" else None
	goto = params.get("goto")
	month = goto or params.get("month")
	day = None if goto else (params.get("pick") or params.get("day"))
	picker = service.picker(
		event, specialist, month, day, view["zone"], lang, query={"lang": lang}, form="fb-move"
	)
	picker["post"] = {"id": view["public_id"], "t": view["token"], "lang": lang, "do": "reschedule"}
	picker["post_action"] = f"/{service.route()}/manage"
	return picker


def route_manage(params, lang, post):
	if not post:
		return _manage_page(lang, None)
	action = params.get("do") or ""
	public_id, token = params.get("id"), params.get("t")
	if action == "ics":
		doc = service.lookup(public_id, token)
		name, text = service.ics_file(doc, lang, token)
		return Response(
			text, mimetype="text/calendar", headers={"Content-Disposition": f'attachment; filename="{name}"'}
		), None
	if action in ("export", "erase"):
		kind = privacy_logic.EXPORT if action == "export" else privacy_logic.ERASE
		answer = service.data_request(kind, public_id, token, lang)["message"]
		doc = service.lookup(public_id, token)
		return _manage_page(lang, service.booking_view(doc, lang, token), notice=answer)
	if action == "cancel_confirm":
		try:
			view = service.cancel(public_id, token, lang)
		except PublicError as err:
			if err.code == "invalid_link" or err.status == 429:
				raise
			doc = service.lookup(public_id, token)
			return _manage_page(
				lang, service.booking_view(doc, lang, token), error=err.message, status=err.status
			)
		view["token"] = token
		return _manage_page(lang, view)
	if action == "reschedule_confirm":
		try:
			view = service.reschedule(public_id, token, params.get("start"), lang)
		except PublicError as err:
			if err.code == "invalid_link" or err.status == 429:
				raise
			doc = service.lookup(public_id, token)
			view = service.booking_view(doc, lang, token)
			picker = _reschedule_picker(view, params, lang)
			return _manage_page(
				lang, view, error=err.message, action="reschedule", status=err.status, picker=picker
			)
		return _manage_page(
			lang, view, notice=_("Your booking is moved. We sent the new details to your e-mail.")
		)
	doc = service.lookup(public_id, token)
	view = service.booking_view(doc, lang, token)
	if action == "reschedule" and view["can_move"]:
		return _manage_page(lang, view, action="reschedule", picker=_reschedule_picker(view, params, lang))
	if action == "cancel" and view["can_cancel"]:
		return _manage_page(lang, view, action="cancel")
	return _manage_page(lang, view)


def route_link(params, lang, post):
	path = f"/{service.route()}/new-link"
	answer, error, status = "", "", 200
	if post:
		try:
			answer = service.request_new_link(params.get("id"), params.get("email"), lang)["message"]
		except PublicError as err:
			if err.status == 429:
				raise
			error, status = err.message, err.status
	chrome = _token_chrome(lang, False, _("Get a new link"), path=path, action=path)
	page = Page(
		"booking/token.html",
		status=status,
		kind=logic.TOKEN,
		mode="link",
		answer=answer,
		lang=lang,
		values={"id": (params.get("id") or "")[:40], "email": (params.get("email") or "")[:140]},
		page={"error": error},
	)
	return page, chrome


def route_bookings(nonce, params, lang, post):
	"""The page of the "your bookings" mail. A GET shows a button and nothing else; the POST uses the one-time address
	up, renews the links of the open bookings and shows each of them once, with buttons that need no script."""
	path = f"/{service.route()}/my-bookings/{nonce}"
	views = service.my_bookings(nonce, lang) if post else None
	chrome = _token_chrome(lang, False, _("Your bookings"), path=path, action=path)
	page = Page(
		"booking/token.html", kind=logic.TOKEN, mode="bookings", lang=lang, views=views, action_url=path
	)
	return page, chrome


def route_data(step, nonce, params, lang, post):
	path = f"/{service.route()}/my-data/{step}/{nonce}"
	download = step == "download"
	if post:
		result = service.data_link(step, nonce, lang)
		if download:
			body = service.dump_json(result)
			return Response(
				body,
				mimetype="application/json",
				headers={"Content-Disposition": 'attachment; filename="my-data.json"'},
			), None
		return _data_page(lang, path, step, answer=result["message"])
	return _data_page(lang, path, step)


def _data_page(lang, path, step, answer=""):
	download = step == "download"
	chrome = _token_chrome(lang, False, _("My data"), path=path, action=path)
	heading = _("Download my data") if download else _("Delete my data")
	page = Page(
		"booking/token.html",
		kind=logic.TOKEN,
		mode="data",
		lang=lang,
		heading=heading,
		answer=answer,
		intro=_(
			"Press the button to download a copy of the data we keep about your bookings. The link works only once."
		)
		if download
		else _(
			"Press the button to delete the data we keep about your bookings. Your future bookings will be cancelled. This cannot be undone."
		),
		button=_("Download") if download else _("Delete my data"),
		danger=not download,
		action_url=path,
	)
	return page, chrome


def _error_page(lang, status, message, code="", back="", label=""):
	chrome = _chrome(lang, logic.TOKEN, False, _("Something went wrong"), path="/" + service.route())
	page = Page(
		"booking/error.html",
		status=status,
		kind=logic.TOKEN,
		heading=_("Something went wrong") if status >= 500 else _("This page is not available"),
		message=message,
		back=back
		or (
			f"/{service.route()}/new-link?lang={lang}"
			if code == "invalid_link"
			else f"/{service.route()}?lang={lang}"
		),
		back_label=label
		or (_("Ask for a new link") if code == "invalid_link" else _("Back to the booking page")),
	)
	return page, chrome


def embed_script():
	body = (APP / "public" / "js" / "embed.js").read_bytes()
	response = Response(body, mimetype="text/javascript")
	for key, value in logic.response_headers(logic.SCRIPT).items():
		response.headers[key] = value
	frappe.local.cookie_manager.cookies.clear()  # a response that may be cached sets no cookie
	return response


# --- the renderer ----------------------------------------------------------------------------------------------------


def dispatch(path):
	"""`(Page or Response, chrome)` of a path below the public route, or raises `PublicError`."""
	method = _request().method
	rest = path[len(service.route()) :].strip("/")
	found = logic.match_route(rest)
	if not found:
		raise PublicError(404, _("This page does not exist."), "not_found")
	name, arg = found
	if name == "script":
		return embed_script(), None
	post = method == "POST"
	params = _params()
	embed = name in ("embed", "embed_list")
	params["theme"] = logic.clean_theme(params.get("theme"))
	lang = service.request_language(params.get("lang"), use_cookie=not embed)
	if name in ("list", "embed_list"):
		return route_list(params, lang, embed)
	if name in ("service", "embed"):
		return route_service(arg, params, lang, embed, post)
	if name == "confirm":
		return route_confirm(params, lang, post)
	if name == "manage":
		return route_manage(params, lang, post)
	if name == "link":
		return route_link(params, lang, post)
	if name == "bookings":
		return route_bookings(arg, params, lang, post)
	return route_data(name.split("_")[1], arg, params, lang, post)


class BookingPageRenderer(BaseRenderer):
	"""Answers the public route of Booking Settings. Off => no path is rendered here (plain 404)."""

	def can_render(self):
		if frappe.flags.get("fb_skip_renderer"):  # the question "does the site itself have this page?"
			return False
		s = service.settings()
		route = service.route()
		return bool(s.enabled) and (self.path == route or self.path.startswith(route + "/"))

	def render(self):
		try:
			return self._respond(*dispatch(self.path))
		except PublicError as err:
			failure = (err.status, err.message, err.code)
		except Exception:  # noqa: BLE001 - a stack trace is never shown; the Error Log has it
			frappe.db.rollback()
			frappe.log_error(title="Booking: public page failed")
			frappe.db.commit()
			failure = (500, _("The booking system could not answer. Please try again in a moment."), "")
		return self._respond(*_error_page(service.request_language(_params().get("lang")), *failure))

	def _respond(self, result, chrome):
		if isinstance(result, Response):
			return self._seal(result)
		html, headers = _finish(result, chrome)
		response = self.build_response(html, result.status, headers)
		frappe.local.cookie_manager.cookies.clear()  # the pages need no cookie: not even the guest session
		explicit = _params().get("lang")
		if explicit in logic.LANGUAGE_NAMES and not chrome["embed"] and result.kind != logic.TOKEN:
			response.set_cookie(
				logic.COOKIE,
				chrome["lang"],
				max_age=365 * 24 * 3600,
				httponly=True,
				samesite="Lax",
				secure=_request().is_secure,
			)
		return response

	@staticmethod
	def _seal(response):
		for key, value in logic.response_headers(logic.DATA).items():
			response.headers.setdefault(key, value)
		response.headers["X-Robots-Tag"] = "noindex, nofollow"
		frappe.local.cookie_manager.cookies.clear()
		return response
