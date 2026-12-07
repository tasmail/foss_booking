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


TIER_UNITS = ("day", "week", "month")  # the cards of the price tiers, left to right
# the units of the breakdown line `1 week + 2 days + 3 h`: English in words, Ukrainian and Russian short (no plural forms)
UNIT_WORDS = {
	"en": {
		"month": ("month", "months"),
		"week": ("week", "weeks"),
		"day": ("day", "days"),
		"hour": ("h", "h"),
	},
	"uk": {"month": ("міс", "міс"), "week": ("тиж", "тиж"), "day": ("дн", "дн"), "hour": ("год", "год")},
	"ru": {"month": ("мес", "мес"), "week": ("нед", "нед"), "day": ("дн", "дн"), "hour": ("ч", "ч")},
}


def tier_words(_):
	"""The names of the three tier cards in the language of the page (`_` is the request's translation function)."""
	return {"day": _("Per 1 day"), "week": _("Per 1 week"), "month": _("Per 1 month")}


def price_tiers_html(cards=()):
	"""The price tiers of a rental product (FB-5): a row of up to three cards, `cards` being `(name, price text)` in
	the order of `TIER_UNITS`, only for the tiers the Item has a price for. It stands BEFORE the picker form, never in
	it: the picker shows no amount of money outside its quote (the contract `qa_verify` checks), and the shop's own
	price block stays on the page once (its `product-price` class is not used here). Nothing without cards."""
	if not cards:
		return ""
	return (
		'<div class="fb-shell fb-tiers" data-fb-tiers>'
		+ "".join(
			f'<div class="fb-tier"><span class="fb-tier-name">{escape(name)}</span>'
			f'<strong class="fb-tier-price">{escape(price)}</strong></div>'
			for name, price in cards
		)
		+ "</div>"
	)


def breakdown_text(parts, lang):
	"""`1 week + 2 days + 3 h` from the `parts` of a `pricing.Tiered` (`(("week", 1), ("day", 2), ("hour", 3))`)."""
	words = UNIT_WORDS.get(lang) or UNIT_WORDS["en"]
	return " + ".join(f"{count} {words[unit][0 if count == 1 else 1]}" for unit, count in parts)


def shop_rate(list_rate, margin, margin_type, discount_percentage, discount_amount):
	"""The rate of a cart line from its list rate as ERPNext prices it: a margin rule raises the list rate first, then a
	percentage discount, else an amount, is taken off. Pricing rules are the shop's, so the quote of a tier total gets
	the same treatment as the hourly price."""
	price = list_rate
	if margin:
		price += price * margin / 100 if margin_type == "Percentage" else margin
	if discount_percentage:
		return price * (1 - discount_percentage / 100)
	return price - discount_amount


def price_shown(cart_settings, product_info):
	"""Whether Webshop's own template draws its price on the product page (`item_add_to_cart.html`): the shop shows prices
	and has one for the visitor."""
	return bool(cart_settings.get("show_price") and (product_info or {}).get("price"))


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
		"vat_note": _("Prices are shown without VAT."),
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


def picker_html(item_code, config, words, tiers=(), price_shown=False):
	"""The picker that replaces "Add to Cart" on the product page of a rental Item: the date and the time of the start and of
	the end (the script fills the days and the times from `rental_days`), the empty quote, the error line and the button;
	in front of its form the price tiers (`price_tiers_html(tiers)`, outside the picker root). `price_shown`: the shop shows
	its price on this page, and one muted line under it says that prices are without VAT (`words["vat_note"]`).
	`config`: `lang`, `zone` (the business zone), `max_hours` (0 = the longest rental there is). `words`: every translated
	text (`title`, `from`, `to`, `minimum`, `maximum`, `start_date`, `end_date`, `start_time`, `end_time`, `button`,
	`failed` and the `SCRIPT_WORDS`). Every value is escaped; the script gets its words as one escaped attribute."""
	script_words = json.dumps({key: words[key] for key in SCRIPT_WORDS}, ensure_ascii=False)
	limits = " ".join(words[key] for key in ("minimum", "maximum") if words.get(key))
	return (
		f"{HIDE_ADD_TO_CART}"
		f'<link rel="stylesheet" href="{STYLE}">'
		+ (
			f'<p class="fb-shell fb-vat-note" data-fb-vat-note>{escape(words["vat_note"])}</p>'
			if price_shown
			else ""
		)
		+ f"{price_tiers_html(tiers)}"
		f'<form class="fb-shell fb-rental-picker fb-rent" data-fb-rental-picker data-item-code="{escape(item_code)}" '
		f'data-lang="{escape(config["lang"])}" data-zone="{escape(config["zone"])}" '
		f'data-max-hours="{int(config["max_hours"])}" data-days-url="{DAYS_URL}" '
		f'data-fb-failed="{escape(words["failed"])}" data-fb-words="{escape(script_words)}" novalidate>'
		f'<h2 class="fb-rent-title">{escape(words["title"])}</h2>'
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
