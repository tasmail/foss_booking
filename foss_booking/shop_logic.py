"""The pure part of the rental through the Webshop cart (plan D1 - D5): the period picker of a product page, the period
text of a cart line, which lines of a cart are rental lines, the validity of a request. No Frappe import; `shop.py`
applies it.

The picker contract (checked by `qa_verify` `booking_shell.product` of `tasmail/erpnext-infra`): the root element carries
`data-fb-rental-picker`, the computed quote is written only into its `data-fb-quote` element, which is empty in the page
as served, and the picker shows no amount of money of its own: the price on the page is the one of the shop."""

import json
import math
from html import escape

from foss_booking.pages.logic import duration_text

MSG_DIRECT_ORDER = "A rental cannot be ordered directly: send the rental request."
MSG_NOT_RENTABLE = "This product cannot be rented online."
MSG_PERIOD_GONE = (
	"Row {row}: the period of {item} is no longer available. Choose another period on the product page."
)
MSG_PERIOD_NOT_AVAILABLE = "This period is not available. Please choose another period."
MSG_REQUEST_EXPIRED = (
	"Row {row}: the rental request has expired and the customer was told; it cannot be approved any more. "
	"Make a new quotation."
)

ASSET = "/assets/foss_booking/js/rental_picker.js"
DAYS_URL = "/api/method/foss_booking.pages.api.rental_days"
# Webshop's own "Add to Cart" button of this product page: the picker takes its place (no script needed for that)
STYLE = "/assets/foss_booking/css/booking.css"
HIDE_ADD_TO_CART = "<style>.item-cart .btn-add-to-cart{display:none !important}</style>"
# the words the script needs, from `picker_html(words)`; the others are written into the page by the server
SCRIPT_WORDS = (
	"date",
	"prev",
	"next",
	"free",
	"busy",
	"close",
	"choose",
	"gone",
	"zone_note",
	"zone_business",
	"zone_mine",
	"zone_show",
)
CALENDAR_ICON = (
	'<svg class="fb-icon" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" '
	'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">'
	'<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/></svg>'
)


def price_tiers_html():
	"""The place of the price tiers (the price per day, week and month; a later change of the plan, FB-5): the block goes
	between the title and the limits of the rental. Nothing is rendered until then: the price on the page is the shop's
	own, shown once, and the picker shows no amount of money outside its quote."""
	return ""


def picker_words(_, lang, minimum, maximum, place):
	"""Every text of the picker in the language of the page: `_` is the translation function of the request (the
	translation test scans these calls), `minimum` and `maximum` the rental hours of the product (`maximum` 0 = none),
	`place` the business zone as a place, the form after "за" and "по" (`Києвом`)."""
	return {
		"title": _("Rent now"),
		"from": _("Rent from"),
		"to": _("Rent to"),
		"minimum": _("Minimum rental: {0}.").format(duration_text(minimum * 60, lang)),
		"maximum": _("Maximum rental: {0}.").format(duration_text(maximum * 60, lang)) if maximum else "",
		"start_date": _("Start date"),
		"end_date": _("End date"),
		"start_time": _("Start time"),
		"end_time": _("End time"),
		"date": _("Choose a date"),
		"prev": _("Previous month"),
		"next": _("Next month"),
		"free": _("{0}, available"),
		"busy": _("{0}, not available"),
		"close": _("Close"),
		"choose": _("Choose the start and the end: a date and a time for each."),
		"gone": _(MSG_PERIOD_NOT_AVAILABLE),
		"zone_note": _("Time in {0}").format(place),
		"zone_business": _("Business time"),
		"zone_mine": _("My time"),
		"zone_show": _("Show times in"),
		"button": _("Add the period to the cart"),
		"failed": _("Something went wrong. Please try again."),
	}


def _when(side, legend, words):
	"""One end of the period: a date button that opens the calendar, the time list, and the calendar's own place."""
	return (
		f'<fieldset class="fb-when" data-fb-when="{side}"><legend>{escape(legend)}</legend>'
		'<div class="fb-when-row">'
		f'<button type="button" class="fb-datebtn" id="fb-{side}-date" data-fb-date aria-haspopup="dialog" '
		f'aria-expanded="false" aria-controls="fb-{side}-pop"{" disabled" if side == "end" else ""}>'
		f'{CALENDAR_ICON}<span class="fb-datetext is-empty" data-fb-date-text>{escape(words["date"])}</span></button>'
		f'<label class="fb-sr" for="fb-{side}-time">{escape(words[f"{side}_time"])}</label>'
		f'<select id="fb-{side}-time" class="fb-timesel" data-fb-time disabled><option value="">--:--</option></select>'
		"</div>"
		f'<div class="fb-pop" id="fb-{side}-pop" role="dialog" aria-label="{escape(words[f"{side}_date"])}" '
		"data-fb-pop hidden></div></fieldset>"
	)


def picker_html(item_code, config, words):
	"""The picker that replaces "Add to Cart" on the product page of a rental Item: the date and the time of the start and of
	the end (the script fills the days and the times from `rental_days`), the empty quote, the error line and the button.
	`config`: `lang`, `zone` (the business zone), `max_hours` (0 = the longest rental there is). `words`: every translated
	text (`title`, `from`, `to`, `minimum`, `maximum`, `start_date`, `end_date`, `start_time`, `end_time`, `button`,
	`failed` and the `SCRIPT_WORDS`). Every value is escaped; the script gets its words as one escaped attribute."""
	script_words = json.dumps({key: words[key] for key in SCRIPT_WORDS}, ensure_ascii=False)
	limits = " ".join(words[key] for key in ("minimum", "maximum") if words.get(key))
	return (
		f"{HIDE_ADD_TO_CART}"
		f'<link rel="stylesheet" href="{STYLE}">'
		f'<form class="fb-shell fb-rental-picker fb-rent" data-fb-rental-picker data-item-code="{escape(item_code)}" '
		f'data-lang="{escape(config["lang"])}" data-zone="{escape(config["zone"])}" '
		f'data-max-hours="{int(config["max_hours"])}" data-days-url="{DAYS_URL}" '
		f'data-fb-failed="{escape(words["failed"])}" data-fb-words="{escape(script_words)}" novalidate>'
		f'<h2 class="fb-rent-title">{escape(words["title"])}</h2>'
		f"{price_tiers_html()}"
		+ (f'<p class="fb-rent-limits">{escape(limits)}</p>' if limits else "")
		+ '<div class="fb-zone-line" data-fb-zone hidden></div>'
		f"{_when('start', words['from'], words)}{_when('end', words['to'], words)}"
		+ "".join(
			f'<input type="hidden" name="{name}">'
			for name in ("start_date", "start_time", "end_date", "end_time")
		)
		+ '<p class="fb-sr" role="status" aria-live="polite" data-fb-live></p>'
		'<div class="fb-quote" data-fb-quote role="status" aria-live="polite"></div>'
		'<p class="fb-err" data-fb-error role="alert" hidden></p>'
		f'<button type="submit" class="fb-btn fb-primary" data-fb-add>{escape(words["button"])}</button>'
		f'</form><script src="{ASSET}" defer></script>'
	)


def period_text(start, end):
	"""`05-12-2026 09:00 – 06-12-2026 18:00`: the period of a line from its two shown datetimes (already formatted)."""
	return f"{start} – {end}" if start and end else ""


def with_period(description, label, period):
	"""The description of a new cart line: the period first, then the Item's description (the portal pages of
	quotations and orders show only the first 140 characters of a line's description, so the period must lead)."""
	return f"<p>{escape(label)}: {escape(period)}</p>{description or ''}"


def rental_rows(rows, items):
	"""The rows of a document whose Item is rented for a period (`items`: the Item codes that have a Booking Offer)."""
	return [row for row in rows if row.get("item_code") in items]


def validity_days(hours):
	"""The days a submitted request stays valid: the owner's decision time rounded up to whole days, or None when there
	is no deadline (`owner_decision_hours` 0, owner decision K16: the request waits for the owner)."""
	if not hours or hours <= 0:
		return None
	return math.ceil(hours / 24)


def hold_lapsed(status, hold_expires_at, now, active):
	"""Whether a cart line's Booking no longer holds its period: not active any more, or its hold time is over (the
	expiry job has not run yet). `now` and `hold_expires_at` are naive UTC."""
	return status not in active or bool(hold_expires_at and hold_expires_at <= now)
