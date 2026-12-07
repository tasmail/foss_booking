"""Queues the mails of a booking (plan 5 and plan f). Needs a site: covered by `tests/integration`.

Texts. Every mail is an Email Template record "Booking: <kind> (<language>)" (`notify/templates.py`), read with
`frappe.get_cached_doc`: a mail that a guest's request triggers runs as Guest, and `get_email_template` would check
the read permission of the template. When the record is missing, the shipped template of the kind is used. The context
holds only the values of `rules.PLACEHOLDERS` (each one clean line, escaped by `templates.render`) and the old
placeholder names of `rules.PLACEHOLDER_ALIASES` for texts written before the rename.

Queueing. `frappe.sendmail` with a header (the subject and a colour): Frappe's standard container, the logo of the
Email Account (`brand_logo`), its footer and the System Settings footer, and the text part derived from the HTML. The
calendar file goes in `attachments` as `invite.ics` with `content_type="text/calendar; method=REQUEST"` (or CANCEL):
Frappe puts it in `multipart/mixed` next to the text and HTML bodies, with the METHOD in the part's header as well as
in the file, which is what mail clients read.

The mails are queued (`now=False`) AFTER the booking transaction was committed: every function here is called by the
booking core once the unit of work is over, so a rolled back booking (a clash, HTTP 409) queues nothing. Nothing in
here may break a booking: `notify` catches every failure, logs it and sets `Booking.mail_failed`.

The plain token comes from the caller and lives in memory only: it is written into the mail to THAT booker and into
nothing else (the staff mails carry no link). A confirmation sent where no token is known (the owner's approval, a Sales
Order submit, a payment) gets a new one (`_booker_token`), so its manage link opens the booking; a reminder has none and its
manage link holds only the booking id (the page offers a new link), because a new token would break the links of the
confirmation and of its calendar file. Mails with a live link are marked `redact_message_after_send` when this Frappe supports it, and
`notify.purge` removes the ones that stay. Reply-To: the Offer's contact address, else the one of Booking Settings,
else none (the sender is the default outgoing Email Account).
"""

import hashlib
import inspect
import logging
from datetime import datetime, timezone
from html import escape

import frappe

from foss_booking import payment
from foss_booking.booking_core import logic
from foss_booking.engine.tokens import issue_token
from foss_booking.notify import content, templates, wording
from foss_booking.rules import KINDS

UTC = timezone.utc


class _WrapStyleKnown(logging.Filter):
	"""Frappe inlines the mail style sheet with premailer, whose CSS parser (cssutils) does not know the two wrap
	properties of the address line under the main button and warns on every mail: drop only that warning."""

	def filter(self, record):
		text = record.getMessage()
		return not ("Unknown Property name" in text and ("word-break" in text or "overflow-wrap" in text))


logging.getLogger("CSSUTILS").addFilter(_WrapStyleKnown())
ICS_NAME = "invite.ics"


# --- what a mail needs from the database --------------------------------------------------------------------------


def _translated(doctype, name, field, language):
	"""A field of a service or a resource in a language (its `Booking Translation` rows), else the plain field."""
	doc = frappe.get_cached_doc(doctype, name)
	for row in doc.get("translations") or []:
		if row.language == language and row.field == field and (row.text or "").strip():
			return row.text
	return doc.get(field) or ""


def _place(doc, event, language):
	"""The place of a booking in a language: the owner's place text of the service in its translation, as long as the
	booking still holds that text (a place the owner changed later keeps its snapshot; a video link is no text)."""
	place = doc.location_snapshot or ""
	if event.location_type != "Video link" and place == (event.location_text or ""):
		return _translated("Booking Offer", doc.offer, "location_text", language)
	return place


def _participants(name, only=None):
	"""`[(resource, title, e-mail of its user or None)]` of the booking, each resource once; `only` names the
	resources to describe instead (those that left after a reschedule)."""
	from foss_booking.booking_core.service import participants

	found, seen = [], set()
	for resource, _seat in [(n, 1) for n in only] if only is not None else participants(name):
		if resource in seen:
			continue
		seen.add(resource)
		title, user = frappe.db.get_value("Booking Resource", resource, ["title", "user"])
		email = frappe.db.get_value("User", user, "email") if user else None
		found.append((resource, title or resource, email))
	return found


def _organizer(settings):
	"""`(name, address)` of the business: the contact address of the settings, else the default outgoing account."""
	address = settings.contact_email
	if not address:
		from frappe.email.doctype.email_account.email_account import EmailAccount

		account = EmailAccount.find_default_outgoing()
		address = account.email_id if account else None
	return business_name(settings), address or ""


def business_name(settings):
	"""The business name of the mails: the one of Booking Settings while it exists, else the default Company."""
	return settings.get("business_name") or frappe.defaults.get_global_default("company") or ""


def _staff_recipients(settings, people, owner=True):
	"""The owner (contact address) and, when the setting is on, every participant that has a user address."""
	addresses = [settings.contact_email] if owner and settings.contact_email else []
	if settings.notify_resource:
		addresses += [email for _name, _title, email in people if email]
	unique, seen = [], set()
	for address in addresses:
		if address.lower() not in seen:
			seen.add(address.lower())
			unique.append(address)
	return unique


def _within_rate_limit(doc, settings):
	"""One more mail to this address today: false when it is over `max_mails_per_recipient_per_day` (Redis counter, an
	atomic INCR; the window starts at the first mail)."""
	limit = settings.max_mails_per_recipient_per_day
	if not limit:
		return True
	digest = doc.booker_email_hash or hashlib.sha256((doc.booker_email or "").lower().encode()).hexdigest()
	cache = frappe.cache()
	key = cache.make_key(f"foss_booking:mails:{digest}")
	count = cache.incr(key)
	if count == 1 or cache.ttl(key) < 0:
		cache.expire(key, content.RATE_WINDOW_SECONDS)
	return not content.limit_exceeded(count, limit)


def _sendmail_args():
	return inspect.signature(frappe.sendmail).parameters


def _template(kind, language):
	"""`(subject, html)` of the Email Template of a kind in a language, or the shipped one when there is no record."""
	name = templates.template_name(kind, language)
	if not frappe.db.exists("Email Template", name):
		return templates.default_template(kind, language)
	doc = frappe.get_cached_doc("Email Template", name)
	body = doc.response_html if doc.use_html or not doc.response else doc.response
	if not (body or "").strip() or not (doc.subject or "").strip():  # an emptied record: the shipped text
		return templates.default_template(kind, language)
	return doc.subject, body


def render(kind, language, context, reference=""):
	"""`(subject, html)` of a kind rendered with `context` (`templates.context`); `reference` names the document of the
	mail in the Error Log row of a template that failed to render."""

	def log(error):
		frappe.clear_last_message()  # render_template put the template and a traceback into the response messages
		frappe.log_error(
			title="Booking: e-mail template failed, the shipped text was sent",
			message=f"{templates.template_name(kind, language)} {reference}\n{error!r}",
		)

	return templates.render_mail(
		kind, language, _template(kind, language), context, frappe.render_template, on_error=log
	)


def _queue(recipient, kind, subject, html, reference, reply_to, ics, live_link):
	"""Queue one mail for one recipient through `frappe.sendmail`; the Email Queue row is returned, nothing is sent."""
	extra = {}
	if live_link and "redact_message_after_send" in _sendmail_args():
		extra["redact_message_after_send"] = True
	attachments = (
		[{"fname": ICS_NAME, "fcontent": ics[0], "content_type": f"text/calendar; method={ics[1]}"}]
		if ics
		else None
	)
	return frappe.sendmail(
		recipients=[recipient],
		subject=subject,
		message=html,
		reply_to=reply_to or None,
		attachments=attachments,
		reference_doctype=reference[0],
		reference_name=reference[1],
		header=[escape(subject), templates.indicator(kind)],  # Frappe puts the title into the HTML as it is
		add_unsubscribe_link=0,
		now=False,
		**extra,
	)


def _order_line(doc):
	"""`(amount, currency)` of the order line the Booking sits on, without VAT: that of the Sales Order once there is a
	submitted one (a draft one may still be edited, a cancelled one is no order), else the Quotation's (the line of the
	cart, the request and the order, so the amount of the mail is theirs); None without one. `net_amount` is the line
	without the VAT that a tax row included in the rate holds, and with the share of a discount on the net total."""
	for parent, item, link in (
		("Sales Order", "Sales Order Item", "sales_order"),
		("Quotation", "Quotation Item", "quotation"),
	):
		order, row = doc.get(link), doc.get(link + "_item")
		head = frappe.db.get_value(parent, order, ["currency", "docstatus"]) if order and row else None
		if not head or (parent == "Sales Order" and head[1] != 1):
			continue
		amount = frappe.db.get_value(item, row, "net_amount")
		if amount is not None:
			return amount, head[0]
	return None


def _amount_text(doc, event):
	"""The total of a rental, without VAT, in the money format of the shop: the amount of its order line (it holds the
	tier price and the pricing rules, which the Booking's own snapshot does not), else the price the Booking stored at
	the request. Empty when there is nothing to pay or no price."""
	found = _order_line(doc)
	if not found:
		from foss_booking.rental import rates

		priced = rates.stored_price(doc, event)  # only the price of the request, never a new lookup
		found = (priced.quote.net, priced.currency) if priced else None
	if not found or frappe.utils.flt(found[0]) <= 0:
		return ""
	return frappe.utils.fmt_money(found[0], currency=found[1] or None)


def _summary(doc, kind, language, names, zones):
	"""The rows of the booking summary of a mail (`wording.summary_rows`)."""
	event = frappe.get_cached_doc("Booking Offer", doc.offer)
	place = _place(doc, event, language)
	rental = event.booking_mode == "Rental"
	billed = 0
	if rental and kind == "owner_rental_new":  # the owner sees the hours too
		from foss_booking.rental import pricing

		billed = doc.rental_billable_hours or pricing.billable_hours(
			doc.duration_minutes or 1, event.rental_min_hours or 1
		)
	total = _amount_text(doc, event) if rental and kind in content.AMOUNT_KINDS else ""
	return wording.summary_rows(
		language,
		service=content.clean_line(_translated("Booking Offer", doc.offer, "title", language)),
		resources=tuple(content.clean_line(name) for name in names),
		start=logic.from_db(frappe.utils.get_datetime(doc.start_utc)),
		end=logic.from_db(frappe.utils.get_datetime(doc.end_utc)),
		booker_zone=zones[0],
		business_zone=zones[1],
		duration_minutes=doc.duration_minutes or 0,
		place=content.clean_line(place, 1000),
		video_link=content.clean_line(place if event.location_type == "Video link" else "", 1000),
		number=content.display_id(doc.public_id),
		rental=rental,
		billed_hours=billed,
		total_text=total,
		decide_by=(
			logic.from_db(frappe.utils.get_datetime(doc.hold_expires_at))
			if rental and kind == "owner_rental_new" and doc.owner_pending_since and doc.hold_expires_at
			else None
		),
		# the approved order of a shop rental: its page, only when the site takes online payment
		pay_link=payment.order_link(doc.get("sales_order")) if kind == "confirmation" else "",
	)


# --- one text kind -----------------------------------------------------------------------------------------------


def send_for(name, kind, token=None, left=None):
	"""Queue the mails of one text kind of a booking (`rules.KINDS`); returns the names of the Email Queue rows.
	Raises when the queue refuses a mail; the booking core calls `notify`, which never raises. `left` (resource
	names that no longer take part, after a reschedule) limits the mail to those resources, who are named in it."""
	if kind not in KINDS:
		raise ValueError(f"unknown kind: {kind!r}")
	doc = frappe.get_doc("Booking", name)
	settings = frappe.get_cached_doc("Booking Settings")
	queued = []
	for audience in content.AUDIENCES[kind]:
		if left is None or audience == content.STAFF:
			queued += _send_audience(doc, settings, kind, audience, token, left)
	return queued


def _booker_token(doc, kind, audience, token):
	"""`(token, hash)` of the links of a mail: the one the caller holds (no hash), or for a confirmation without one a
	new token and its hash. The caller stores the hash once the mail is queued (`_send_audience`): the mail that carried
	the old token is superseded then, and a send that queues nothing leaves the old link alive."""
	if not content.needs_new_token(kind, audience, token):
		return token, None
	issued = issue_token()
	return issued.token, issued.token_hash


def _send_audience(doc, settings, kind, audience, token, left=None):
	people = _participants(doc.name, left)
	offered = [row.language for row in settings.languages_offered]
	if audience == content.BOOKER:
		# an erasure in progress still sends the cancellation of a future booking (privacy.erasure), nothing else
		if doc.erasure_status == "Erased" or (doc.erasure_status == "Erasing" and kind != "cancelled"):
			return []
		if not doc.booker_email:
			return []
		if not content.booker_may_receive(
			kind, doc.status, doc.hold_expires_at, bool(doc.owner_pending_since)
		):
			return []
		recipients = [doc.booker_email]
		language = content.language_chain(doc.booker_language, offered, settings.default_language)
	else:
		recipients = _staff_recipients(settings, people, owner=left is None)
		language = content.language_chain(None, offered, settings.default_language)
	if not recipients:
		return []
	if audience == content.BOOKER and not _within_rate_limit(doc, settings):
		return []
	token, new_hash = _booker_token(doc, kind, audience, token)
	lang = language[0]
	business_zone = settings.business_time_zone or doc.schedule_zone
	zone = (
		(doc.booker_time_zone or doc.schedule_zone or business_zone)
		if audience == content.BOOKER
		else business_zone
	)
	start, end = (
		logic.from_db(frappe.utils.get_datetime(doc.start_utc)),
		logic.from_db(frappe.utils.get_datetime(doc.end_utc)),
	)
	live = audience == content.BOOKER and bool(token)
	links = content.build_links(
		frappe.utils.get_url(),
		settings.public_route or "book",
		doc.public_id,
		token if audience == content.BOOKER else None,
	)
	event = frappe.get_cached_doc("Booking Offer", doc.offer)
	rental = event.booking_mode == "Rental"
	names = [_translated("Booking Resource", s, "title", lang) for s, _t, _e in people]
	values = content.text_values(
		doc.booker_name,
		_translated("Booking Offer", doc.offer, "title", lang),
		content.format_local(start, zone, business_zone or "UTC", lang),
		doc.location_snapshot,
		", ".join(names),
		business_name(settings),
		links["manage_link"],
		links["confirm_link"],
	)
	summary = _summary(doc, kind, lang, names, (zone, business_zone or "UTC"))
	context = templates.context(
		kind,
		values,
		links,
		summary,
		rental=rental,
		policy=wording.policy_line(lang, event.cancel_cutoff_hours, event.reschedule_cutoff_hours),
		desk_link=frappe.utils.get_url().rstrip("/")
		+ (f"/app/quotation/{doc.quotation}" if doc.get("quotation") else f"/app/booking/{doc.name}"),
	)
	subject, html = render(kind, lang, context, doc.name)
	plain = templates.plain_summary(subject, summary)
	ics = _calendar_file(doc, settings, kind, audience, people, values, plain, lang, links, start, end)
	reply_to = content.mail_reply_to(audience, event.contact_email, settings.contact_email)
	queued = []
	for recipient in recipients:
		row = _queue(recipient, kind, subject, html, ("Booking", doc.name), reply_to, ics, live)
		if row:
			queued.append(row.name)
	if new_hash and queued:  # the new link is in a queued mail: only now the old one dies
		frappe.db.set_value("Booking", doc.name, "token_hash", new_hash, update_modified=False)
	return queued


def _calendar_file(doc, settings, kind, audience, people, values, plain, lang, links, start, end):
	"""`(text, method)` of the invitation of a kind, or None when the kind has none or the business has no address."""
	if kind not in content.ICS_METHODS:
		return None
	organizer = _organizer(settings)
	if not organizer[1]:
		return None
	rental = frappe.get_cached_doc("Booking Offer", doc.offer).booking_mode == "Rental"
	title = values["event_title"]
	attendees = content.attendee_list(doc.booker_name, doc.booker_email, [(t, e) for _s, t, e in people])
	event = content.build_event(
		kind,
		uid=doc.ics_uid or f"{doc.public_id}@{frappe.local.site}",
		sequence=doc.ics_sequence or 0,
		start=start,
		end=end,
		stamp=datetime.now(UTC),
		summary=title if audience == content.BOOKER else f"{title}: {values['booker_name']}",
		organizer=organizer,
		location=values["location"],
		description=content.ics_description(plain, lang, links, can_move=not rental),
		attendees=attendees,
		tentative=content.invite_is_tentative(doc.status, kind),
	)
	from foss_booking.engine.ics import write_ics

	return write_ics(event), event.method


def send_data_link(request, address, kind, booker_name, nonce, language):
	"""Queue the mail with the one-time link of a data request (`kind` is `export_link` or `erase_link`) to `address`.
	The row refers to the `Booking Data Request` (`privacy.erasure` and `privacy.jobs` remove it with the request), is
	redacted after sending when this Frappe supports it, and holds the link only. Returns the Email Queue name."""
	settings = frappe.get_cached_doc("Booking Settings")
	offered = [row.language for row in settings.languages_offered]
	chain = content.language_chain(language, offered, settings.default_language)
	route = (settings.public_route or "book").strip("/")
	link = content.build_data_link(frappe.utils.get_url(), route, kind, nonce)
	values = content.text_values(booker_name, "", "", "", "", business_name(settings), data_link=link)
	subject, html = render(kind, chain[0], templates.context(kind, values), request)
	row = _queue(
		address,
		kind,
		subject,
		html,
		("Booking Data Request", request),
		settings.contact_email,
		None,
		live_link=True,
	)
	return row.name if row else None


def send_bookings_link(booking, address, booker_name, nonce, language):
	"""Queue the ONE mail of a lost-link request: a single one-time address (`/<route>/my-bookings/<nonce>`) that lists
	the open bookings of `address` and renews their links when its button is pressed. No token is renewed here. The
	mail refers to the first booking, so the erasure of that booker removes it with the rest. Returns the Email Queue
	name."""
	settings = frappe.get_cached_doc("Booking Settings")
	offered = [row.language for row in settings.languages_offered]
	chain = content.language_chain(language, offered, settings.default_language)
	route = (settings.public_route or "book").strip("/")
	link = content.build_bookings_link(frappe.utils.get_url(), route, nonce)
	values = content.text_values(booker_name, "", "", "", "", business_name(settings), manage_link=link)
	subject, html = render("manage_link", chain[0], templates.context("manage_link", values), booking)
	row = _queue(
		address,
		"manage_link",
		subject,
		html,
		("Booking", booking),
		settings.contact_email,
		None,
		live_link=True,
	)
	return row.name if row else None


# --- after an event of a booking: never raises ---------------------------------------------------------------------


def notify(name, stage, token=None, rental=None):
	"""Queue the mails of a stage (`content.STAGES`) of a booking, each one in its own commit. A failure is logged, sets
	`Booking.mail_failed` and never reaches the caller: the booking is already committed. Returns how many mails
	were queued (a mail dropped by the rate limit is not counted)."""
	queued = 0
	if frappe.flags.get("foss_booking_no_mail"):  # the demo data makes bookings and tells nobody
		return 0
	if rental is None:
		rental = (
			frappe.db.get_value(
				"Booking Offer", frappe.db.get_value("Booking", name, "offer"), "booking_mode"
			)
			== "Rental"
		)
	for kind in content.stage_kinds(stage, rental):
		try:
			queued += len(send_for(name, kind, token))
			frappe.db.commit()
		except Exception:  # noqa: BLE001 - a mail must never break a booking
			_failed(name, kind)
	return queued


def notify_left(name, left):
	"""After a reschedule that changed the resource: the resources that left get the cancellation (CANCEL file)."""
	try:
		send_for(name, "owner_cancelled", left=left)
		frappe.db.commit()
	except Exception:  # noqa: BLE001 - a mail must never break a booking
		_failed(name, "owner_cancelled")


def _failed(name, kind):
	try:
		frappe.db.rollback()
		frappe.log_error(
			title="Booking: e-mail not queued",
			message=f"{name} {kind}\n{frappe.get_traceback()}",
			reference_doctype="Booking",
			reference_name=name,
		)
		frappe.db.set_value("Booking", name, "mail_failed", 1, update_modified=False)
		frappe.db.commit()
	except Exception:  # noqa: BLE001, S110 - the last resort: even the log may be unavailable
		pass


def after_book(result):
	"""After `book`: the confirm link of an unconfirmed address, the notices of a booking that waits for the owner, or
	the confirmation of a booking that is Confirmed at once (a staff booking, or no e-mail step)."""
	since = frappe.db.get_value("Booking", result["name"], "owner_pending_since")
	stage = content.book_stage(result["status"], result.get("hold_expires_at"), since)
	notify(result["name"], stage, result.get("token"))


def after_status(name, status, token=None):
	"""After `activate_booking`: Confirmed, or waiting for the owner's approval."""
	stage = {logic.CONFIRMED: "confirmed", logic.PENDING_CONFIRMATION: "waiting"}.get(status)
	if stage:
		notify(name, stage, token)


def after_cancel(name, declined=False):
	"""After a cancel; `declined` is a staff cancel of a request that was not confirmed (a rental the owner turns down)."""
	notify(name, "declined" if declined else "cancelled")


def after_expired(name):
	"""A rental request the owner did not decide in time was released: the booker is told (no promise, a new request is
	welcome). Unlike the other stages it RAISES when queueing fails: the caller (`jobs._announce`) retries."""
	if frappe.flags.get("foss_booking_no_mail"):
		return 0
	queued = len(send_for(name, "rental_expired"))
	frappe.db.commit()
	return queued


def after_approve(name):
	"""After `approve_booking`: the booker gets the confirmation; the staff were told when the booking was made."""
	notify(name, "approved")


def after_reschedule(result):
	"""After `reschedule_booking`: the new time (Confirmed), or the new token (the old link died with the move); the
	resources that left the booking get the cancellation. A move to the same time (`changed` false) sends nothing."""
	if not result.get("changed", True):
		return
	if result.get("left"):
		notify_left(result["name"], result["left"])
	if result["status"] == logic.CONFIRMED:
		stage = "rescheduled"
	elif result["status"] == logic.PENDING_CONFIRMATION:
		hold, since = frappe.db.get_value(
			"Booking", result["name"], ["hold_expires_at", "owner_pending_since"]
		)
		stage = "hold" if hold and not since else "manage"
	else:
		return
	notify(result["name"], stage, result.get("token"))
