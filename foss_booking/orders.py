"""Rental and booking lines on a Quotation and a Sales Order made in the Desk (plan D7, `doc_events` in `hooks.py`).

A line whose Item has a Booking Offer takes the period of the document (`rental_start`, `rental_end`) or its own. Before
the controller validates, the line gets its quantity (billable hours of a rental, 1 for an appointment) and, on a
Sales Order, its delivery date. Before save and before submit every such line holds its period as a Booking
("Pending confirmation") in the same transaction (`booking_core/hold.py`): a free unit is chosen when the line names
none, a moved line gets a new hold, a removed line's Booking is cancelled, an overlap refuses the save (HTTP 409). A
Quotation's hold ends with its `valid_till`, a draft Sales Order holds until it is deleted; the Sales Order submit
confirms (no owner approval). Cancel, delete and "Set as Lost" release; a submitted line cannot be changed ("Update
Items"): cancel and amend. Quotations of the Webshop cart (`order_type` "Shopping Cart") are left to the shop flow.

A document without such a line costs no query: the Item to Offer map comes from the cache. Needs a site: covered by
`tests/integration` (scenarios `oa` - `oe`); the rules are in `orders_logic.py`.
"""

from datetime import timedelta
from types import SimpleNamespace

import frappe
from frappe import _
from frappe.utils import flt, get_datetime, get_system_timezone, getdate

from foss_booking import orders_logic as rules
from foss_booking import shop_logic
from foss_booking.booking_core import hold, logic
from foss_booking.booking_core import service as core
from foss_booking.booking_core.errors import BookingError, SlotTaken
from foss_booking.engine.tz import first_instant, load_zone
from foss_booking.rental import pricing, rates
from foss_booking.rental.pricing import billable_hours
from foss_booking.utils import rule_errors

CACHE_KEY = "foss_booking:item_offers"
LOST_REASONS = ("Declined", "Cancelled by customer")


class PeriodTaken(frappe.ValidationError):
	"""The period of a line is not free: HTTP 409 for an API caller, a message in the Desk."""

	http_status_code = 409


# --- the Item -> Offer map ---------------------------------------------------------------------------------------


def _load_item_offers():
	units = {}
	for row in frappe.get_all(
		"Booking Offer Resource", filters={"parenttype": "Booking Offer"}, fields=["parent", "resource"]
	):
		units.setdefault(row.parent, []).append(row.resource)
	return {
		row.item: {"offer": row.name, "resources": units.get(row.name, [])}
		for row in frappe.get_all("Booking Offer", filters={"item": ["is", "set"]}, fields=["name", "item"])
	}


def item_offers():
	"""`{item_code: {"offer", "resources"}}` of every Offer that has an Item, from the cache."""
	return frappe.cache().get_value(CACHE_KEY, _load_item_offers)


def clear_item_offers(doc=None, method=None):
	"""`doc_events` of a Booking Offer: the map is made again (now, and after the commit for a racing reader)."""
	frappe.cache().delete_value(CACHE_KEY)
	frappe.db.after_commit.add(lambda: frappe.cache().delete_value(CACHE_KEY))


@frappe.whitelist()
def rental_items():
	"""The map for the Quotation and Sales Order forms (shows the period fields, limits the unit choice)."""
	if not (frappe.has_permission("Quotation", "read") or frappe.has_permission("Sales Order", "read")):
		raise frappe.PermissionError
	return {item: entry["resources"] for item, entry in item_offers().items()}


@frappe.whitelist()
def offer_units(doctype, txt, searchfield, start, page_len, filters):
	"""The unit search of a line (`booking_resource`): the units of the line Item's Offer, for a user who may write the
	order, also without a read right on Booking Resource (a seller). `filters`: `item_code` and the order `doctype`."""
	filters = frappe.parse_json(filters) or {}
	order = filters.get("doctype")
	if order not in ("Quotation", "Sales Order") or not frappe.has_permission(order, "write"):
		raise frappe.PermissionError
	units = (item_offers().get(filters.get("item_code")) or {}).get("resources") or []
	if not units:
		return []
	return frappe.get_all(
		"Booking Resource",
		filters={"name": ["in", units]},
		or_filters={"name": ["like", f"%{txt}%"], "title": ["like", f"%{txt}%"]} if txt else None,
		fields=["name", "title"],
		order_by="title",
		limit_start=int(start or 0),
		limit_page_length=int(page_len or 20),
		as_list=True,
	)


# --- helpers -----------------------------------------------------------------------------------------------------


def _ours(doc):
	return doc.doctype == "Sales Order" or doc.get("order_type") != "Shopping Cart"


def _rental_rows(doc, offers):
	return [row for row in doc.get("items") if row.item_code in offers]


def _touches_bookings(doc, offers):
	"""Whether the document has (or had, before this save) a rental line; from memory and the cache only."""
	before = doc.get_doc_before_save()
	return bool(_rental_rows(doc, offers)) or bool(
		before and any(row.get("booking") for row in before.get("items"))
	)


def _system_zone():
	return load_zone(get_system_timezone())


def _aware(value):
	"""A Datetime field value (naive, in the system time zone) as an aware instant."""
	return first_instant(_system_zone(), get_datetime(value))


def _shown(instant):
	"""An aware instant as the texts of the app show it: the business zone, no seconds, in the user's language."""
	zone = frappe.get_cached_doc("Booking Settings").business_time_zone or get_system_timezone()
	return rules.shown(instant, zone, frappe.local.lang)


def _period(doc, row, offer):
	"""`(start, end)` aware instants of a line, checked by the rules of the Offer, and the minutes it lasts."""
	start, end = rules.line_period(
		doc.get("rental_start"), doc.get("rental_end"), row.rental_start, row.rental_end
	)
	rental = offer.booking_mode == "Rental"
	if not start or (rental and not end):
		if doc.get("order_type") == "Shopping Cart":  # a Webshop order: the shop customer reads this
			text = _(rules.MSG_CART_PERIOD).format(row=row.idx, item=row.item_name or row.item_code)
		else:
			text = _(rules.MSG_PERIOD_REQUIRED).format(row=row.idx)
		frappe.throw(text, title=_("Rental period"))
	start = _aware(start)
	if not rental:
		return start, start + timedelta(minutes=offer.duration_minutes), offer.duration_minutes
	end = _aware(end)
	context = SimpleNamespace(zone=frappe.get_cached_doc("Booking Settings").business_time_zone, event=offer)
	with rule_errors():
		minutes = core._rental_minutes(context, start, end)
	return start, end, minutes


def _quantity(offer, minutes):
	"""The billable hours of a rental, 1 for an appointment."""
	return billable_hours(minutes, offer.rental_min_hours or 1) if offer.booking_mode == "Rental" else 1


def _offer(offers, row):
	return frappe.get_cached_doc("Booking Offer", offers[row.item_code]["offer"])


def _ruled_rate(row, list_rate):
	"""What the pricing rules of the line (its margin, then its discount) make of `list_rate`, as the cart prices it
	(`shop_logic.shop_rate`); None when no rule was applied to the line."""
	if not rules.has_rules(row.get("pricing_rules")):
		return None
	return shop_logic.shop_rate(
		flt(list_rate),
		flt(row.get("margin_rate_or_amount")),
		row.get("margin_type"),
		flt(row.get("discount_percentage")),
		flt(row.get("discount_amount")),
	)


def tier_line(doc, row, hours):
	"""Price tiers (FB-5): a rental line whose Item has a day, week or month price in the document's price list gets the
	effective rate of the cheapest combination of units for its billable hours (`hours`, the line's quantity) as the list
	rate, so that quantity x rate is the tier total (to the precision of the rate field); a pricing rule of the line then
	works on that rate, as it did on the hourly one (Webshop and ERPNext compute the line from the list rate and the
	rule). A line that is not list-priced (`orders_logic.list_priced`), a document in another currency than its price
	list and a line of an Item without tier prices is left to ERPNext, exactly as before."""
	price_list = doc.get("selling_price_list")
	if not price_list:
		return
	currency = doc.get("currency")
	if currency and currency != frappe.get_cached_value("Price List", price_list, "currency"):
		return  # the tier prices are in the currency of the list; ERPNext converts the line, this does not
	listed = row.get("price_list_rate")
	ruled = _ruled_rate(row, listed)
	places = rates.field_places("rate", currency) if ruled is not None else 2
	if not rules.list_priced(row.get("rate"), listed, row.get("quotation_item"), ruled, places):
		return
	result = rates.tiered(row.item_code, hours, price_list)
	if not result:
		return
	if result.cheaper:
		places = rates.field_places("rate", currency)
		row.price_list_rate = row.rate = float(pricing.effective_rate(result.total, hours, places))
		ruled = _ruled_rate(row, row.price_list_rate)
		if ruled is not None:
			row.rate = flt(ruled, places)
	elif row.get("rate"):  # the period got shorter: a tier rate of the line before is not its price any more
		row.price_list_rate = row.rate = None


# --- before validate: period, quantity, delivery date ------------------------------------------------------------


def _default_valid_till(doc):
	"""ERPNext's default validity of a Quotation (`quotation.js`): CRM Settings `default_valid_till` days, else a month."""
	days = frappe.utils.cint(frappe.db.get_single_value("CRM Settings", "default_valid_till"))  # a Data field
	start = doc.get("transaction_date") or frappe.utils.nowdate()
	return frappe.utils.add_days(start, days) if days else frappe.utils.add_months(start, 1)


def before_validate(doc, method=None):
	if not _ours(doc):
		return
	offers = item_offers()
	if not _touches_bookings(doc, offers):
		return
	if doc.doctype == "Quotation" and not doc.get("valid_till") and _rental_rows(doc, offers):
		doc.valid_till = _default_valid_till(doc)  # a hold needs an end: what the Desk form fills in
	for row in doc.get("items"):
		if row.item_code not in offers:
			row.is_bookable, row.booking = 0, None
			continue
		offer = _offer(offers, row)
		row.is_bookable = 1
		start, _end, minutes = _period(doc, row, offer)
		row.qty = _quantity(offer, minutes)
		if offer.booking_mode == "Rental":
			tier_line(doc, row, row.qty)
		if doc.doctype == "Sales Order":
			row.delivery_date = getdate(start.astimezone(_system_zone()))
	if not doc.get("rental_start"):  # an order made from a cart request: the lines carry the periods
		doc.rental_start, doc.rental_end = rules.header_from_lines(
			[(row.rental_start, row.rental_end) for row in doc.get("items") if row.is_bookable]
		)


# --- before save, before submit: the holds -----------------------------------------------------------------------

BOOKING_FIELDS = [
	"name",
	"offer",
	"resource",
	"start_utc",
	"end_utc",
	"status",
	"hold_expires_at",
	"sales_order",
]


def _linked(doc):
	"""The active Bookings this document holds: a Quotation's only while no Sales Order took them over."""
	if doc.is_new():
		return {}
	if doc.doctype == "Sales Order":
		filters = {"sales_order": doc.name}
	else:
		filters = {"quotation": doc.name, "sales_order": ["is", "not set"]}
	filters["status"] = ["in", list(logic.ACTIVE)]
	return {row.name: row for row in frappe.get_all("Booking", filters=filters, fields=BOOKING_FIELDS)}


def _current(doc, row, linked):
	"""The line's active Booking: its own, or (a Sales Order made from a Quotation) the one of the quotation line."""
	if row.get("booking") in linked:
		return linked[row.booking]
	if doc.doctype == "Sales Order" and row.get("quotation_item"):
		for found in frappe.get_all(
			"Booking",
			filters={"quotation_item": row.quotation_item, "status": ["in", list(logic.ACTIVE)]},
			fields=BOOKING_FIELDS,
		):
			if found.sales_order in (None, "", doc.name):
				return found
	return None


def _links(doc, row):
	values = {}
	if doc.doctype == "Sales Order":
		values.update(
			{
				"customer": doc.customer,
				"sales_order": doc.name,
				"sales_order_item": row.name,
			}
		)
		if row.get("quotation_item"):
			values.update({"quotation": row.get("prevdoc_docname"), "quotation_item": row.quotation_item})
	else:
		values.update(
			{
				"customer": doc.party_name if doc.quotation_to == "Customer" else None,
				"quotation": doc.name,
				"quotation_item": row.name,
			}
		)
	return values


def _hold_end(doc):
	if doc.doctype == "Sales Order":
		return None  # a draft order holds until it is submitted, cancelled or deleted
	valid_till = getdate(doc.valid_till) if doc.get("valid_till") else None
	return rules.quotation_hold_end(valid_till, lambda naive: logic.to_db(_aware(naive)))


def _refuse(row, offer, start, end, error):
	if isinstance(error, SlotTaken):
		if row.get("booking_resource"):
			text = _(rules.MSG_RESOURCE_BUSY).format(
				row=row.idx,
				resource=frappe.db.get_value("Booking Resource", row.booking_resource, "title")
				or row.booking_resource,
				start=_shown(start),
				end=_shown(end),
			)
		else:
			text = _(rules.MSG_NO_FREE_UNIT).format(
				row=row.idx, item=row.item_name or row.item_code, start=_shown(start), end=_shown(end)
			)
		frappe.throw(text, PeriodTaken, title=_("Period not available"))
	with rule_errors():
		raise error


def hold_lines(doc, method=None):
	"""Every rental line holds its period; moved lines are held again, Bookings of removed lines are released."""
	if not _ours(doc):
		return
	offers = item_offers()
	if not _touches_bookings(doc, offers):
		return
	linked = _linked(doc)
	expires = _hold_end(doc)
	handled = set()
	for row in _rental_rows(doc, offers):
		offer = _offer(offers, row)
		start, end, _minutes = _period(doc, row, offer)
		current = _current(doc, row, linked)
		if current and rules.booking_fits(
			current, offer.name, logic.to_db(start), logic.to_db(end), row.get("booking_resource")
		):
			values = {key: value for key, value in _links(doc, row).items() if value is not None}
			if current.status in logic.HOLDS:
				values["hold_expires_at"] = expires
			frappe.db.set_value("Booking", current.name, values)
			booking, unit = current.name, current.resource
		else:
			if current:
				hold.release_in_tx(current.name, "order line changed")
				handled.add(current.name)
			try:
				made = hold.hold_in_tx(
					offer.name,
					start,
					end,
					resource=row.get("booking_resource"),
					name=doc.get("customer_name") or doc.get("party_name") or "",
					expires=expires,
					extra=_links(doc, row),
				)
			except BookingError as error:
				_refuse(row, offer, start, end, error)
			booking, unit = made.name, made.resource
		row.booking, row.booking_resource = booking, unit
		handled.add(booking)
	for name in set(linked) - handled:
		hold.release_in_tx(name, "order line removed")


# --- submit, cancel, delete, after submit ------------------------------------------------------------------------


def on_submit(doc, method=None):
	"""A manager's Sales Order confirms its Bookings at once (no owner approval)."""
	if doc.doctype != "Sales Order":
		return
	offers = item_offers()
	for row in _rental_rows(doc, offers):
		if row.get("booking"):
			frappe.db.set_value(
				"Booking",
				row.booking,
				{"status": logic.CONFIRMED, "hold_expires_at": None, "owner_pending_since": None},
			)


def release_all(doc, method=None):
	"""`on_cancel` and `on_trash`: the Bookings the document holds are cancelled; a deleted document's links are cleared
	(before Frappe's link check, which runs after `on_trash`)."""
	if not _ours(doc):
		return
	offers = item_offers()
	if not (_rental_rows(doc, offers) or any(row.get("booking") for row in doc.get("items"))):
		return
	for name in _linked(doc):
		hold.release_in_tx(name, "order cancelled" if method == "on_cancel" else "order deleted")
	if method == "on_trash":
		if doc.doctype == "Sales Order":
			field, empty = (
				"sales_order",
				{"sales_order": None, "sales_order_item": None},
			)
		else:
			field, empty = "quotation", {"quotation": None, "quotation_item": None}
		for name in frappe.get_all("Booking", filters={field: doc.name}, pluck="name"):
			frappe.db.set_value("Booking", name, empty, update_modified=False)


def after_submit_change(doc, method=None):
	"""`on_update_after_submit`: "Set as Lost" releases the Quotation's holds; "Update Items" (which saves the lines
	before the document, so there is no earlier state to compare) may not leave a rental line that differs from its
	Booking, add one or remove one: cancel and amend instead."""
	if not _ours(doc):
		return
	offers = item_offers()
	rows = _rental_rows(doc, offers)
	if not rows and not doc.get("rental_start"):  # never had a rental line: no query
		return
	if doc.doctype == "Quotation" and doc.status == "Lost":
		for name in _linked(doc):
			hold.release_in_tx(name, "quotation lost")
		return
	for row in rows:
		offer = _offer(offers, row)
		start, end, minutes = _period(doc, row, offer)
		booking = row.get("booking") and frappe.db.get_value(
			"Booking", row.booking, ["offer", "resource", "start_utc", "end_utc"], as_dict=True
		)
		if (
			not booking
			or not rules.booking_fits(
				booking, offer.name, logic.to_db(start), logic.to_db(end), row.get("booking_resource")
			)
			or flt(row.qty) != _quantity(offer, minutes)
		):
			frappe.throw(_(rules.MSG_CANCEL_AND_AMEND).format(row=row.idx))
	parent, line = (
		("sales_order", "sales_order_item")
		if doc.doctype == "Sales Order"
		else ("quotation", "quotation_item")
	)
	removed = frappe.get_all(
		"Booking",
		filters={
			parent: doc.name,
			line: ["not in", [row.name for row in doc.get("items")]],
			"status": ["in", list(logic.ACTIVE)],
		},
		pluck=line,
		limit=1,
	)
	if removed:
		frappe.throw(_(rules.MSG_CANCEL_AND_AMEND).format(row="-"))


__all__ = [
	"after_submit_change",
	"before_validate",
	"clear_item_offers",
	"hold_lines",
	"item_offers",
	"offer_units",
	"on_submit",
	"release_all",
	"rental_items",
	"tier_line",
]
