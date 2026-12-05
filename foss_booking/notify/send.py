"""Queues the mails of a booking (plan 5). Needs a site: covered by `tests/integration`.

Queueing. The mails are queued through `DesignedBuilder`, a small subclass of Frappe's `QueueBuilder`
(`frappe.email.doctype.email_queue.email_queue`), and NOT through `frappe.sendmail`: `frappe.sendmail` always wraps the
message in the standard container (`get_formatted_html`: its own style sheet, a footer, a `<p>`) and derives the text
part from the HTML, which breaks a designed document with its own plain-text alternative. `DesignedBuilder` overrides
`email_html_content` and `email_text_content` and reads the private attributes `_message` and `_text_content` of the
builder, so it is coupled to Frappe internals (checked on Frappe 15.123). Before ANY Frappe upgrade the integration
scenario `zm` (and `r`) must pass; they read the stored message back and fail when the container returns or the text
part is derived again.

The calendar file (plan finding 11, settled by a real run on the dev bench): the `attachments` list of the builder
takes `fname`, `fcontent` and `content_type`. Given `content_type="text/calendar; method=REQUEST"` the part is
`Content-Type: text/calendar; method=REQUEST; charset="utf-8"` with `Content-Disposition: attachment;
filename="invite.ics"`, inside `multipart/mixed` next to the `multipart/alternative` text and HTML bodies. The row
appears in `Email Queue` with the whole message (the calendar file included) in its `message` column. A true
`multipart/alternative` `text/calendar` part is NOT possible without patching the core, so this module attaches
`invite.ics` (the METHOD is in the file AND in the part's header, which is what mail clients read). The page of M4
adds the "Add to calendar" link.

The mails are queued (`process(send_now=False)`) AFTER the booking transaction was committed: every function here is
called by the booking core once the unit of work is over, so a rolled back booking (a clash, HTTP 409) queues nothing.
Nothing in here may break a booking: `notify` catches every failure, logs it and sets `Booking.mail_failed`.

The plain token comes from the caller and lives in memory only: it is written into the mail to THAT booker and into
nothing else (the staff mails carry no link). Where no token is known (a reminder, an approval) the manage link holds
only the booking id. Mails with a live link are marked `redact_message_after_send` when this Frappe supports it, and
`notify.purge` removes the ones that stay.
"""

import hashlib
import inspect
from datetime import datetime, timezone

import frappe

from foss_booking.booking_core import logic
from foss_booking.design import tokens as design
from foss_booking.integration import effective_colour
from foss_booking.notify import content, layout
from foss_booking.rules import KINDS, LANGUAGES

UTC = timezone.utc
ICS_NAME = "invite.ics"


# --- what a mail needs from the database --------------------------------------------------------------------------


def _translated(doctype, name, field, language):
	"""A field of a service or a resource in a language (its `Booking Translation` rows), else the plain field."""
	doc = frappe.get_cached_doc(doctype, name)
	for row in doc.get("translations") or []:
		if row.language == language and row.field == field and (row.text or "").strip():
			return row.text
	return doc.get(field) or ""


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
	return settings.business_name or "", address or ""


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


def _builder_args():
	from frappe.email.doctype.email_queue.email_queue import QueueBuilder

	return inspect.signature(QueueBuilder.__init__).parameters


def _designed_builder():
	"""`QueueBuilder` that sends our message as it is. `frappe.sendmail` wraps every message in the standard
	container (its own style sheet, a footer, a `<p>`) and derives the text part from the HTML; the designed mail is a
	whole document with its own text alternative, so those two steps are skipped. Everything else is Frappe's."""
	from frappe.email.doctype.email_queue.email_queue import QueueBuilder

	class DesignedBuilder(QueueBuilder):
		def email_html_content(self):
			return self._message

		def email_text_content(self):
			return self._text_content or ""

	return DesignedBuilder


def _queue(recipient, mail, reference, reply_to, ics, live_link):
	"""Queue one designed mail (`content.Mail`) for one recipient; the Email Queue row is returned, nothing is sent."""
	extra = {}
	if live_link and "redact_message_after_send" in _builder_args():
		extra["redact_message_after_send"] = True
	attachments = (
		[{"fname": ICS_NAME, "fcontent": ics[0], "content_type": f"text/calendar; method={ics[1]}"}]
		if ics
		else None
	)
	builder = _designed_builder()(
		recipients=[recipient],
		subject=mail.subject,
		message=mail.html,
		text_content=mail.text,
		reply_to=reply_to or None,
		attachments=attachments,
		reference_doctype=reference[0],
		reference_name=reference[1],
		add_unsubscribe_link=0,
		**extra,
	)
	return builder.process(send_now=False)


def _design(settings, language):
	"""The design tokens with the owner's brand colour and logo, and the footer line of the language (the text of the
	default language when this one is empty)."""
	base = frappe.utils.get_url()
	tokens = design.apply_brand(
		design.default_tokens(),
		effective_colour(settings.brand_colour),
		settings.logo,
		settings.business_name,
		base,
	)
	texts = {code: settings.get(f"footer_text_{code}") for code in LANGUAGES}
	return tokens, content.pick_footer(texts, language, settings.default_language)


def _context(doc, settings, kind, audience, language, links, names, zones, own_prefix):
	"""The `layout.MailContext` of a mail: tokens, footer, summary of the booking and the policy of its service."""
	tokens, footer = _design(settings, language)
	event = frappe.get_cached_doc("Booking Offer", doc.offer)
	place = doc.location_snapshot or ""
	video = place if event.location_type == "Video link" else ""
	start, end = (
		logic.from_db(frappe.utils.get_datetime(doc.start_utc)),
		logic.from_db(frappe.utils.get_datetime(doc.end_utc)),
	)
	rental = event.booking_mode == "Rental"
	billed, total = 0, ""
	if rental and kind == "owner_rental_new":  # the owner sees the hours and the quote total (without VAT)
		from foss_booking.pages.logic import money_text
		from foss_booking.rental import pricing, rates

		billed = doc.rental_billable_hours or pricing.billable_hours(
			doc.duration_minutes or 1, event.rental_min_hours or 1
		)
		priced = rates.stored_price(doc, event)  # only the price of the request, never a new lookup
		total = money_text(priced.quote.net, priced.currency) if priced else ""
	summary = layout.Summary(
		service=content.clean_line(_translated("Booking Offer", doc.offer, "title", language)),
		resources=tuple(content.clean_line(name) for name in names),
		start=start,
		end=end,
		booker_zone=zones[0],
		business_zone=zones[1],
		duration_minutes=doc.duration_minutes or 0,
		place=content.clean_line(place, 1000),
		video_link=content.clean_line(video, 1000),
		number=content.display_id(doc.public_id),
		rental=rental,
		billed_hours=billed,
		total_text=total,
		decide_by=(
			logic.from_db(frappe.utils.get_datetime(doc.hold_expires_at))
			if rental and kind == "owner_rental_new" and doc.owner_pending_since and doc.hold_expires_at
			else None
		),
	)
	return layout.MailContext(
		language=language,
		business_name=content.clean_line(settings.business_name),
		contact_email=content.reply_address(event.contact_email, settings.contact_email),
		footer_text=footer,
		tokens=tokens,
		summary=summary,
		links=links,
		own_prefix=own_prefix,
		desk_link=f"{frappe.utils.get_url().rstrip('/')}/app/booking/{doc.name}"
		if kind == "owner_rental_new"
		else "",
		cancel_cutoff_hours=event.cancel_cutoff_hours,
		reschedule_cutoff_hours=event.reschedule_cutoff_hours,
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
	values = content.text_values(
		doc.booker_name,
		_translated("Booking Offer", doc.offer, "title", lang),
		content.format_local(start, zone, business_zone or "UTC", lang),
		doc.location_snapshot,
		", ".join(_translated("Booking Resource", s, "title", lang) for s, _t, _e in people),
		settings.business_name,
		links["manage_link"],
		links["confirm_link"],
	)
	rows = [(r.kind, r.language, r.subject, r.body) for r in settings.email_texts]
	own_prefix = f"{frappe.utils.get_url().rstrip('/')}/{(settings.public_route or 'book').strip('/')}/"
	names = [_translated("Booking Resource", s, "title", lang) for s, _t, _e in people]
	context = _context(
		doc, settings, kind, audience, lang, links, names, (zone, business_zone or "UTC"), own_prefix
	)
	mail = content.build_mail(rows, kind, language, values, context)
	ics = _calendar_file(doc, settings, kind, audience, people, values, mail.body, lang, links, start, end)
	reply_to = (
		content.reply_address(
			frappe.get_cached_doc("Booking Offer", doc.offer).contact_email, settings.contact_email
		)
		if audience == content.BOOKER
		else None
	)
	queued = []
	for recipient in recipients:
		row = _queue(recipient, mail, ("Booking", doc.name), reply_to, ics, live)
		if row:
			queued.append(row.name)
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
	values = content.text_values(booker_name, "", "", "", "", settings.business_name, data_link=link)
	rows = [(r.kind, r.language, r.subject, r.body) for r in settings.email_texts]
	own_prefix = f"{frappe.utils.get_url().rstrip('/')}/{route}/"
	tokens, footer = _design(settings, chain[0])
	context = layout.MailContext(
		language=chain[0],
		business_name=content.clean_line(settings.business_name),
		contact_email=content.clean_line(settings.contact_email),
		footer_text=footer,
		tokens=tokens,
		links={"data_link": link},
		own_prefix=own_prefix,
	)
	mail = content.build_mail(rows, kind, chain, values, context)
	row = _queue(
		address,
		mail,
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
	values = content.text_values(booker_name, "", "", "", "", settings.business_name, manage_link=link)
	rows = [(r.kind, r.language, r.subject, r.body) for r in settings.email_texts]
	tokens, footer = _design(settings, chain[0])
	context = layout.MailContext(
		language=chain[0],
		business_name=content.clean_line(settings.business_name),
		contact_email=content.clean_line(settings.contact_email),
		footer_text=footer,
		tokens=tokens,
		links={"manage_link": link},
		own_prefix=f"{frappe.utils.get_url().rstrip('/')}/{route}/",
	)
	mail = content.build_mail(rows, "manage_link", chain, values, context)
	row = _queue(address, mail, ("Booking", booking), settings.contact_email, None, live_link=True)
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
