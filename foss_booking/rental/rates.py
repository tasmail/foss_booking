"""The hourly rate of a rental and the ONE price of an interval. The rate comes from the Item Price of ERPNext when
the Event Type is linked to an Item (the same `get_price` call the Webshop product page makes, a guest's price, no
party), else from the `price` field of the Event Type (also when there is no ERPNext). The quote of the form, the
notice to the owner and the snapshot on the Booking all call `price`, so they show one number. Needs a site; the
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


def item_rate(item_code):
	"""`(hourly rate, currency)` of the Item for a guest, or None when there is no price (no ERPNext, no list, no
	Item Price, a price that is not a number)."""
	if not _installed("erpnext") or not item_code or not frappe.db.exists("Item", item_code):
		return None
	price_list, group, company = price_list_and_party()
	if not price_list:
		return None
	from erpnext.utilities.product import get_price

	found = get_price(item_code, price_list, group, company)
	if not found or not found.get("price_list_rate"):
		return None
	stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")
	price_uom = frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": price_list}, "uom")
	table = frappe.get_all(
		"UOM Conversion Detail",
		filters={"parent": item_code, "parenttype": "Item"},
		fields=["uom", "conversion_factor"],
	)
	try:
		rate = pricing.hourly_rate(
			found["price_list_rate"], price_uom, stock_uom, {r.uom: r.conversion_factor for r in table}
		)
	except pricing.PricingError:
		return None
	return rate, found.get("currency")


def rate_of(event):
	"""`(rate, currency, source)` of one hour of the Event Type, or None when it has no rate."""
	if event.item and event.item_doctype == "Item":
		found = item_rate(event.item)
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
