"""The hourly rate of a rental and the ONE price of an interval. The rate comes from the Item Price of ERPNext when
the Event Type is linked to an Item (a guest's price: the list of the Webshop, else of Booking Settings), else from
the `price` field of the Event Type (also when there is no ERPNext, and when the lookup fails). The quote of the
form, the notice to the owner and the snapshot on the Booking all call `price`, so they show one number. The form
sends no amount: the quote shown and the price stored on the Booking are each computed on the server, at their own
moment. Needs a site; the
arithmetic is in `pricing` (pure)."""

from dataclasses import dataclass
from decimal import Decimal

import frappe

from foss_booking.rental import pricing


@dataclass(frozen=True)
class Priced:
	"""A `pricing.Quote`, its `currency` and where the rate came from (`item` or `event`)."""

	quote: pricing.Quote
	currency: str
	source: str


def _installed(app):
	return app in frappe.get_installed_apps()


def price_list_and_party():
	"""`(price list, customer group, company)` of the guest price: the Webshop's own settings when Webshop is
	installed and has a list, else `Booking Settings.rental_price_list` with the Selling Settings group and the
	default company."""
	if _installed("webshop"):
		shop = frappe.get_cached_doc("Webshop Settings")
		if shop.price_list:
			return shop.price_list, shop.default_customer_group, shop.company
	group = frappe.db.get_single_value("Selling Settings", "customer_group")
	company = frappe.defaults.get_global_default("company")
	listed = frappe.get_cached_doc("Booking Settings").get("rental_price_list")
	return listed, group, company


def _price_row(item_code, price_list):
	"""The ONE Item Price that applies to a guest today, rate, UOM and currency from the same row: of this list and
	Item, for everybody (no customer or batch), selling, valid today; the newest start of
	validity first, then the newest row. None when there is none, or the list is not an enabled selling list."""
	today = frappe.utils.nowdate()
	rows = frappe.db.sql(
		"""select p.price_list_rate as rate, p.uom, p.currency from `tabItem Price` p
		join `tabPrice List` l on l.name = p.price_list and l.enabled = 1 and l.selling = 1
		where p.item_code = %(item)s and p.price_list = %(list)s and p.selling = 1
			and ifnull(p.customer, '') = '' and ifnull(p.batch_no, '') = ''
			and (p.valid_from is null or p.valid_from <= %(today)s)
			and (p.valid_upto is null or p.valid_upto >= %(today)s)
		order by p.valid_from desc, p.creation desc limit 1""",
		{"item": item_code, "list": price_list, "today": today},
		as_dict=True,
	)
	return rows[0] if rows else None


def item_rate(item_code):
	"""`(hourly rate, currency)` of the Item for a guest, or None when there is no price (no ERPNext, no list, an Item
	that is disabled or not for sale, no Item Price, a price that is not a number). A variant without a price of its
	own takes the price of its template. Pricing rules are not applied: the price of the list is the price."""
	if not _installed("erpnext") or not item_code:
		return None
	item = frappe.db.get_value(
		"Item", item_code, ["disabled", "is_sales_item", "stock_uom", "variant_of"], as_dict=True
	)
	if not item or item.disabled or not item.is_sales_item:
		return None
	price_list = price_list_and_party()[0]
	if not price_list:
		return None
	row = _price_row(item_code, price_list) or (item.variant_of and _price_row(item.variant_of, price_list))
	if not row or not row.rate:
		return None
	table = frappe.get_all(
		"UOM Conversion Detail",
		filters={"parent": item_code, "parenttype": "Item"},
		fields=["uom", "conversion_factor"],
	)
	try:
		rate = pricing.hourly_rate(
			row.rate, row.uom, item.stock_uom, {r.uom: r.conversion_factor for r in table}
		)
	except pricing.PricingError:
		return None
	return rate, row.currency


def rate_of(event):
	"""`(rate, currency, source)` of one hour of the Event Type, or None when it has no rate."""
	if event.item and event.item_doctype == "Item":
		try:
			found = item_rate(event.item)
		except Exception:  # noqa: BLE001 - an ERPNext failure never breaks a quote or a request: the price field is used
			frappe.log_error(title="Booking: Item Price lookup failed", message=frappe.get_traceback())
			found = None
		if found and found[0] > 0 and found[1]:
			return found[0], found[1], "item"
	if event.price and Decimal(str(event.price)) > 0:
		return Decimal(str(event.price)), event.currency or "", "event"
	return None


def price(event, minutes, rate=None, currency=None):
	"""`Priced` of a rental of `minutes`, or None when the service has no rate. `rate` (and `currency`) is a rate that
	was stored on a booking: it is used as it is, never looked up again."""
	min_hours = event.rental_min_hours or 1
	if rate is not None:
		return Priced(pricing.quote(minutes, rate, min_hours), currency or event.currency or "", "snapshot")
	found = rate_of(event)
	if not found:
		return None
	return Priced(pricing.quote(minutes, found[0], min_hours), found[1], found[2])


def stored_price(booking, event):
	"""`Priced` from what the Booking stored at the request (its hours and rate), or None for a booking that has no
	price (made without a rate, or before the price was stored): such a booking is never priced again."""
	if not (booking.rental_billable_hours and booking.rate_snapshot):
		return None
	return price(event, booking.duration_minutes or 1, rate=booking.rate_snapshot, currency=booking.currency)
