"""The pure rules of a rental or booking line on a Quotation or Sales Order (plan D7): which period applies to a line,
the header period of an order made from line periods, whether a line's Booking still fits it, the end of a
Quotation's hold. No Frappe import; `orders.py` applies them."""

from datetime import datetime, time, timedelta

from foss_booking.notify.wording import format_when

MSG_PERIOD_REQUIRED = "Row {row}: enter the rental period, on the document or on the line."
MSG_CART_PERIOD = "Row {row}: {item} is rented for a period: choose the period on the product page."
MSG_RESOURCE_BUSY = "Row {row}: {resource} is not available from {start} to {end}."
MSG_NO_FREE_UNIT = "Row {row}: no unit of {item} is available from {start} to {end}."
MSG_CANCEL_AND_AMEND = (
	"Row {row}: a rental or booking line cannot be changed on a submitted document. Cancel and amend it."
)


def shown(instant, zone_name, language):
	"""An aware instant as the mails and pages show it (`Monday, 2 August 2027, 09:00 (Kyiv, UTC+3)`): in the zone
	of the business, no seconds, in the language of the reader (English for a language the app has no words for)."""
	return format_when(instant, zone_name, "UTC", (language or "en").split("-")[0])


def line_period(header_start, header_end, line_start, line_end):
	"""`(start, end)` of a line: its own start and end where set, else those of the document."""
	return line_start or header_start, line_end or header_end


def header_from_lines(periods):
	"""`(earliest start, latest end)` of the line periods that are complete, or `(None, None)`."""
	whole = [(start, end) for start, end in periods if start and end]
	if not whole:
		return None, None
	return min(start for start, _ in whole), max(end for _, end in whole)


def booking_fits(booking, offer, start, end, resource):
	"""Whether the line's Booking (`offer`, `resource`, naive UTC `start_utc`/`end_utc`) still is what the line asks
	for: the same Offer and period, and the unit asked for (no unit asked: any)."""
	return (
		booking["offer"] == offer
		and booking["start_utc"] == start
		and booking["end_utc"] == end
		and (not resource or booking["resource"] == resource)
	)


def quotation_hold_end(valid_till, to_utc):
	"""The naive UTC end of the hold of a Quotation line: the end of its `valid_till` day (`to_utc` turns a naive
	local datetime into naive UTC), or None when it has no validity date (held until released)."""
	if not valid_till:
		return None
	day = valid_till if not isinstance(valid_till, datetime) else valid_till.date()
	return to_utc(datetime.combine(day + timedelta(days=1), time()))


def has_rules(pricing_rules):
	"""Whether the `pricing_rules` of a line (ERPNext keeps a JSON list or comma separated names) names a rule."""
	return bool((pricing_rules or "").strip().strip("[]").strip())


def list_priced(rate, price_list_rate, from_quotation, ruled_rate=None, places=2):
	"""Whether the price list may price a rental line by the tiers: it was not taken over from a quotation line (that
	price was quoted and stays), and its rate is empty, the list rate itself, or what the pricing rules the line carries
	made of the list rate (`ruled_rate`, only for a line a rule was applied to; ERPNext rounds the rate to `places`
	decimals). A rate typed by hand is the seller's price and is never changed."""
	if from_quotation:
		return False
	if not rate:
		return True
	if abs(float(rate) - float(price_list_rate or 0)) < 1e-9:
		return True
	return ruled_rate is not None and abs(float(rate) - float(ruled_rate)) <= 0.5 * 10**-places + 1e-9
