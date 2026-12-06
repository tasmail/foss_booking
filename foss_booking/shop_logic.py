"""The pure part of the rental through the Webshop cart (plan D1 - D5): the period picker of a product page, the period
text of a cart line, which lines of a cart are rental lines, the validity of a request. No Frappe import; `shop.py`
applies it.

The picker contract (checked by `qa_verify` `booking_shell.product` of `tasmail/erpnext-infra`): the root element carries
`data-fb-rental-picker`, the computed quote is written only into its `data-fb-quote` element, which is empty in the page
as served, and the picker shows no amount of money of its own: the price on the page is the one of the shop."""

import math
from html import escape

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
# Webshop's own "Add to Cart" button of this product page: the picker takes its place (no script needed for that)
STYLE = "/assets/foss_booking/css/booking.css"
HIDE_ADD_TO_CART = "<style>.item-cart .btn-add-to-cart{display:none !important}</style>"


def _options(times):
	return '<option value="">--:--</option>' + "".join(
		f'<option value="{escape(t)}">{escape(t)}</option>' for t in times
	)


def _when(prefix, legend, words, times):
	return (
		f'<fieldset class="col-sm-6 fb-when"><legend class="h6">{escape(legend)}</legend>'
		f'<div class="form-group"><label for="fb-{prefix}-date">{escape(words["date"])}</label>'
		f'<input id="fb-{prefix}-date" name="{prefix}_date" type="date" class="form-control" required></div>'
		f'<div class="form-group"><label for="fb-{prefix}-time">{escape(words["time"])}</label>'
		f'<select id="fb-{prefix}-time" name="{prefix}_time" class="form-control" required>'
		f"{_options(times)}</select></div></fieldset>"
	)


def picker_html(item_code, times, words):
	"""The picker that replaces "Add to Cart" on the product page of a rental Item: start and end (date and time on the
	step grid of the Offer, any number of days), the empty quote, the error line and the button. `words` holds the
	translated `help`, `start`, `end`, `date`, `time`, `button` and `failed` (shown when an answer has no message of
	its own). Every value is escaped."""
	return (
		f"{HIDE_ADD_TO_CART}"
		f'<link rel="stylesheet" href="{STYLE}">'
		f'<form class="fb-rental-picker mt-4 mb-4" data-fb-rental-picker data-item-code="{escape(item_code)}" '
		f'data-fb-failed="{escape(words["failed"])}" novalidate>'
		f'<p class="text-muted">{escape(words["help"])}</p>'
		f'<div class="row">{_when("start", words["start"], words, times)}'
		f"{_when('end', words['end'], words, times)}</div>"
		'<div class="fb-quote mb-3" data-fb-quote role="status" aria-live="polite"></div>'
		'<p class="text-danger" data-fb-error role="alert" hidden></p>'
		f'<button type="submit" class="btn btn-primary" data-fb-add>{escape(words["button"])}</button>'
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
