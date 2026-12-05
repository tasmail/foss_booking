"""The pure part of the mails (plan 5): which mails follow an event, the language, the texts, the links, the ICS, the
reminder window, the rate limit and the purge cutoff. Standard library and the engine only, no Frappe.

Texts are rendered ONLY with `rules.render_text` (a single pass of plain substitution; never Jinja). Every value that
comes from a booker or the owner is reduced to one clean line first (`clean_line`), so no value can break a header or
an ICS line; the bidirectional control characters are dropped too, so a typed right-to-left mark cannot reorder
the text around it. The mail is made from the finished plain text by `layout` (ONE responsive layout: header,
headline, the text, booking summary, buttons, policy line, footer, and the plain-text alternative): the whole text is
HTML-escaped, then only the addresses of this app's own public pages become links or buttons and line ends become
`<br>`; nothing a booker typed reaches the HTML as markup, and a typed web address stays plain text. `build_mail` is
the one entry point; the text kinds and `render_text` are unchanged.
"""

import re
from collections import namedtuple
from datetime import timedelta
from html import unescape
from urllib.parse import quote, urlencode

from foss_booking.default_texts import TEXTS
from foss_booking.engine.ics import Attendee, IcsEvent
from foss_booking.notify import layout
from foss_booking.rules import KINDS, LANGUAGES, render_text

BOOKER, STAFF = "booker", "staff"
# Who receives each text kind. A reschedule also tells the staff (their calendars move with the new ICS).
AUDIENCES = {
	"confirmation": (BOOKER,),
	"reminder": (BOOKER,),
	"cancelled": (BOOKER,),
	"rescheduled": (BOOKER, STAFF),
	"owner_new": (STAFF,),
	"owner_cancelled": (STAFF,),
	"owner_update": (STAFF,),
	"confirm_link": (BOOKER,),
	"manage_link": (BOOKER,),
	"export_link": (BOOKER,),  # sent by `privacy`, to the address of the request, not through `send_for`
	"erase_link": (BOOKER,),
	"owner_attention": (STAFF,),
	"rental_received": (BOOKER,),
	"rental_declined": (BOOKER,),
	"rental_expired": (BOOKER,),
	"owner_rental_new": (STAFF,),
}
# The ICS method of a kind; a kind that is not listed carries no calendar file.
ICS_METHODS = {
	"confirmation": "REQUEST",
	"rescheduled": "REQUEST",
	"owner_new": "REQUEST",
	"owner_update": "REQUEST",
	"owner_rental_new": "REQUEST",
	"cancelled": "CANCEL",
	"owner_cancelled": "CANCEL",
}
# The mails that follow an event of a booking, in the order they are queued.
STAGES = {
	"hold": (
		"confirm_link",
	),  # the booker must confirm the address first: the ONLY mail an unverified address gets
	"expired_request": ("rental_expired",),  # a rental request the owner did not decide in time
	"waiting": ("owner_new",),  # the address is confirmed, the owner decides
	"confirmed": ("confirmation", "owner_new"),
	"approved": ("confirmation", "owner_update"),  # the owner approved: the staff files change to CONFIRMED
	"cancelled": ("cancelled", "owner_cancelled"),
	"rescheduled": ("rescheduled",),
	"manage": ("manage_link",),  # a new token after a move of a booking that is not confirmed yet
	"reminder": ("reminder",),
	"attention": (
		"owner_attention",
	),  # the time zone rules moved a future booking (`recheck_future_bookings`)
}
RENTAL_STAGES = {  # what changes for a rental (an interval, always decided by the owner)
	"waiting": ("rental_received", "owner_rental_new"),
	"confirmed": ("confirmation", "owner_new"),  # confirmed at once: nothing to decide, the plain notice
	"declined": (
		"rental_declined",
		"owner_cancelled",
	),  # the owner turned a request down (cancel of a pending one)
}


def book_stage(status, hold_expires_at, owner_pending_since):
	"""The stage after `book`: Confirmed at once; a booking that waits for the owner (no hold, or a deadline with the
	e-mail marker) is `waiting`; a hold without the marker waits for the booker's e-mail (`hold`)."""
	if status == "Confirmed":
		return "confirmed"
	return "hold" if hold_expires_at and not owner_pending_since else "waiting"


def stage_kinds(stage, rental=False):
	"""The kinds queued after a stage; a rental has its own wording for the request, its decision and the notice to the
	owner (`RENTAL_STAGES`), every other stage is the same."""
	if rental and stage in RENTAL_STAGES:
		return RENTAL_STAGES[stage]
	return STAGES["cancelled" if stage == "declined" else stage]


LINK_LABELS = {  # the cancel and reschedule lines of the ICS description, in the booker's language
	"uk": ("Скасувати", "Перенести"),
	"ru": ("Отменить", "Перенести"),
	"en": ("Cancel", "Reschedule"),
}
MAX_LINE = 200
REMINDER_GRACE_MINUTES = (
	120  # a reminder is still sent this long after its moment (a missed run); never after the start
)
RATE_WINDOW_SECONDS = 24 * 3600
PURGE_KEEP_STATUSES = ("Sending",)  # an Email Queue row that is being sent is never purged
_BIDI = re.compile(
	"[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]"
)  # invisible, but they reorder the text around
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u00a0\u2028\u2029]+")


# --- language and text -------------------------------------------------------------------------------------------


def language_chain(booker_language, offered, default):
	"""The languages tried in order: the booker's (when it is offered), the default of the settings, English."""
	chain = []
	if booker_language in LANGUAGES and (not offered or booker_language in offered):
		chain.append(booker_language)
	for language in (default, "en"):
		if language in LANGUAGES and language not in chain:
			chain.append(language)
	return chain


def pick_text(rows, kind, chain):
	"""`(subject, body)` of a kind: for each language of the chain the owner's row (both parts filled), else the
	shipped default of that language. `rows` are `(kind, language, subject, body)`."""
	if kind not in KINDS:
		raise ValueError(f"unknown kind: {kind!r}")
	edited = {
		(k, lang): (subject, body)
		for k, lang, subject, body in rows
		if (subject or "").strip() and (body or "").strip()
	}
	for language in chain:
		if (kind, language) in edited:
			return edited[(kind, language)]
		if kind in TEXTS.get(language, {}):
			return TEXTS[language][kind]
	return TEXTS["en"][kind]


def clean_line(value, limit=MAX_LINE):
	"""One plain line: control characters (line ends included) become spaces, runs of white space collapse, the
	ends are trimmed, the length is capped. Anything can be typed by a booker; a header or an ICS line never breaks.
	Frappe stores a tag-like text in a Data field with its entities (`&lt;b&gt;`): they are turned back to the text the
	booker typed first (so a numeric entity cannot make a line end after the check), and the HTML layout escapes it
	again, once."""
	text = " ".join(
		_CONTROL.sub(" ", _BIDI.sub("", unescape(str(value if value is not None else "")))).split()
	)
	return text[:limit].rstrip()


def reply_address(offer_address, settings_address):
	"""The reply address of a booking's mails: the Offer's own, else the one of Booking Settings, else "" (then Frappe
	sends from the default outgoing Email Account and sets no Reply-To)."""
	return clean_line(offer_address) or clean_line(settings_address)


def mail_reply_to(audience, offer_address, settings_address):
	"""The Reply-To of a mail: the booker's mails use the reply address chain, the staff mails have none."""
	return reply_address(offer_address, settings_address) if audience == BOOKER else None


def text_values(
	booker_name,
	event_title,
	start_local,
	location,
	resource,
	business_name,
	manage_link="",
	confirm_link="",
	data_link="",
):
	"""The values of the placeholders of `rules.PLACEHOLDERS`, each one clean line."""
	return {
		"booker_name": clean_line(booker_name),
		"event_title": clean_line(event_title),
		"start_local": clean_line(start_local),
		"location": clean_line(location),
		"resource": clean_line(resource),
		"business_name": clean_line(business_name),
		"manage_link": clean_line(manage_link, 1000),
		"confirm_link": clean_line(confirm_link, 1000),
		"data_link": clean_line(data_link, 1000),
	}


def to_html(plain, own_prefix=None):
	"""The text block of a mail: `plain` escaped, the addresses that start with `own_prefix` (the public pages of
	this app) linked, any other address plain text, line ends as `<br>`. The whole mail is `build_mail`."""
	return layout.html_text(plain, own_prefix)


Mail = namedtuple(
	"Mail", "subject body text html"
)  # `body` is the rendered text, `text` the plain alternative


def build_mail(rows, kind, chain, values, context=None):
	"""The designed mail: `Mail(subject, body, text, html)`. Only `render_text` fills the placeholders; the subject
	is one clean line; `layout` wraps the rendered `body` (header, headline, summary, buttons, policy, footer) into
	the HTML and the plain-text alternative `text`. `context` is a `layout.MailContext` (default: the text only)."""
	subject, body = pick_text(rows, kind, chain)
	plain = render_text(body, values)
	if context is None:
		context = layout.MailContext(language=chain[0], business_name=values.get("business_name", ""))
	html, text = layout.render(kind, plain, context)
	return Mail(clean_line(render_text(subject, values)), plain, text, html)


def render_mail(rows, kind, chain, values, own_prefix=None):
	"""`(subject, plain body, html body)` of the layout without a booking summary or buttons."""
	context = layout.MailContext(
		language=chain[0], business_name=values.get("business_name", ""), own_prefix=own_prefix or ""
	)
	mail = build_mail(rows, kind, chain, values, context)
	return mail.subject, mail.body, mail.html


# --- links -------------------------------------------------------------------------------------------------------


def display_id(public_id):
	"""The booking number in a readable, copy-friendly form: `abcd-efgh-ijkl` (the stored id has no hyphens)."""
	text = str(public_id or "")
	return "-".join(text[i : i + 4] for i in range(0, len(text), 4))


def normalise_id(text):
	"""The stored form of a booking number typed or pasted by a person: lower case, letters and digits only."""
	return re.sub(r"[^a-z0-9]", "", str(text or "").lower())[:40]


def fragment(public_id, token=None, action=""):
	"""The fragment of a link to a public page: `#id=..&t=..[&do=..]`. A fragment never reaches a server log or a
	`Referer` header, so the token stays out of every log; the page script moves it into a form (a POST)."""
	pairs = [("id", public_id)] + ([("t", token)] if token else []) + ([("do", action)] if action else [])
	return "#" + urlencode(pairs, quote_via=quote)


def build_links(base, route, public_id, token=None):
	"""The addresses of the public pages: `/<route>/manage#id=..&t=..` and its `do=cancel` and `do=reschedule`
	forms, and `/<route>/confirm#id=..&t=..`. Without a token (a reminder, a notice to the staff) the manage address
	carries only the id and `confirm_link` is empty: the page offers a new link."""
	root = f"{base.rstrip('/')}/{route.strip('/')}"
	manage = f"{root}/manage{fragment(public_id, token)}"
	if not token:
		return {"manage_link": manage, "confirm_link": "", "cancel_link": "", "reschedule_link": ""}
	return {
		"manage_link": manage,
		"confirm_link": f"{root}/confirm{fragment(public_id, token)}",
		"cancel_link": f"{root}/manage{fragment(public_id, token, 'cancel')}",
		"reschedule_link": f"{root}/manage{fragment(public_id, token, 'reschedule')}",
	}


def build_data_link(base, route, kind, nonce):
	"""The page address of a data request mail: `/<route>/my-data/download/<nonce>` (`export_link`) or
	`/<route>/my-data/erase/<nonce>` (`erase_link`). Opening it changes nothing; the page sends the POST."""
	step = "download" if kind == "export_link" else "erase"
	return f"{base.rstrip('/')}/{route.strip('/')}/my-data/{step}/{quote(nonce, safe='')}"


def build_bookings_link(base, route, nonce):
	"""The page address of the "your bookings" mail: `/<route>/my-bookings/<nonce>`. Opening it changes nothing; the
	page sends the POST that renews the links of the bookings and shows them once."""
	return f"{base.rstrip('/')}/{route.strip('/')}/my-bookings/{quote(nonce, safe='')}"


def ics_description(plain, language, links, can_move=True):
	"""The DESCRIPTION of the invitation: the rendered mail text, and the cancel and reschedule addresses (labelled
	in the booker's language) when the mail carries a live link; no reschedule address when the booking cannot be
	moved by the customer (a rental)."""
	if not links.get("cancel_link"):
		return plain
	cancel, move = LINK_LABELS.get(language, LINK_LABELS["en"])
	text = f"{plain}\n\n{cancel}: {links['cancel_link']}"
	return f"{text}\n{move}: {links['reschedule_link']}" if can_move else text


def invite_is_tentative(status, kind):
	"""The owner's invitation of a request that still waits for a decision is TENTATIVE."""
	return status == "Pending confirmation" and kind in ("owner_new", "owner_rental_new")


# --- the invitation ----------------------------------------------------------------------------------------------


def attendee_list(booker_name, booker_email, resources):
	"""One ATTENDEE per participant: the booker (needs action, answers requested) and each resource that has an
	address (accepted, no answer). `resources` are `(name, email)`. An address is listed once."""
	people = [Attendee(email=booker_email, name=clean_line(booker_name), partstat="NEEDS-ACTION", rsvp=True)]
	seen = {booker_email.lower()}
	for name, email in resources:
		if email and email.lower() not in seen:
			seen.add(email.lower())
			people.append(Attendee(email=email, name=clean_line(name), partstat="ACCEPTED", rsvp=False))
	return tuple(people)


def build_event(
	kind,
	*,
	uid,
	sequence,
	start,
	end,
	stamp,
	summary,
	organizer,
	location,
	description,
	attendees,
	tentative=False,
):
	"""The `IcsEvent` of a kind (`ICS_METHODS`): REQUEST (same UID, the booking's sequence) or CANCEL (same UID, the
	sequence after the cancellation). `start`, `end`, `stamp` are aware; `organizer` is `(name, email)`.
	`tentative` marks a booking that waits for the owner (STATUS:TENTATIVE)."""
	return IcsEvent(
		uid=uid,
		sequence=sequence,
		method=ICS_METHODS[kind],
		start=start,
		end=end,
		stamp=stamp,
		summary=clean_line(summary),
		organizer_email=organizer[1],
		organizer_name=clean_line(organizer[0]),
		location=clean_line(location, 1000),
		description=description,
		attendees=attendees,
		tentative=tentative,
	)


def format_local(start, zone_name, fallback_zone, language="en"):
	"""`Monday, 1 March 2027, 14:00 (Kyiv, UTC+2)`: the start (aware) in the booker's zone (the fallback zone when it
	is unknown), in the language: the same format as the summary block of the layout."""
	return layout.format_when(start, zone_name, fallback_zone, language)


def pick_footer(texts, language, default):
	"""The footer line of the owner for a language: its own text, else the one of the default language, else none.
	`texts` is `{language: text}`."""
	for code in (language, default):
		text = " ".join(str(texts.get(code) or "").split())
		if text:
			return text
	return ""


# --- rules around the mails --------------------------------------------------------------------------------------


def booker_may_receive(kind, status, hold_expires_at, owner_pending=False):
	"""An address that has not confirmed (a hold with an expiry, or an Expired booking) gets only the confirm link; a
	rental request that expired while it waited for the owner (`owner_pending`) is told so; a request that waits for the
	owner under a deadline (`owner_pending`) is confirmed. A reminder goes only to a Confirmed booking."""
	if status == "Expired":
		return kind in (
			"confirm_link",
			"rental_expired",
		)  # the latter only when the job asks: a request that waited
	if status == "Pending confirmation" and hold_expires_at is not None and not owner_pending:
		return kind == "confirm_link"
	return kind != "reminder" or status == "Confirmed"


def limit_exceeded(count, maximum):
	"""Whether the `count`-th mail of a day to one address is over `maximum` (0 or less = no limit)."""
	return bool(maximum) and maximum > 0 and count > maximum


def reminder_range(now, offset_minutes, grace_minutes=REMINDER_GRACE_MINUTES):
	"""`(low, high)`: a booking is due for the reminder `offset_minutes` before its start when `low < start <= high`.
	Its moment `start - offset` has come (`start <= now + offset`), is not older than the grace (a missed run is
	caught up) and the start is still ahead. Instants, so a day with a clock change is exact."""
	high = now + timedelta(minutes=offset_minutes)
	return max(now, high - timedelta(minutes=grace_minutes)), high


def reminder_key(booking, offset_minutes, start):
	"""The key of a reminder: one per booking, offset and START (a moved booking is reminded for its new time)."""
	return (booking, int(offset_minutes), start.replace(second=0, microsecond=0))


def purge_cutoff(now, days):
	"""The `modified` time before which a stored mail of ours is purged, or None when `days` is 0 or less (keep)."""
	return now - timedelta(days=days) if days and days > 0 else None
