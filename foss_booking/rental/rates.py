"""The hourly rate of a rental and the ONE price of an interval. The rate comes from the Item Price of ERPNext when
the Offer is linked to an Item (a guest's price: the list of the Webshop, else of Booking Settings), else from
the `price` field of the Offer (also when there is no ERPNext, and when the lookup fails). The quote of the
form, the notice to the owner and the snapshot on the Booking all call `price`, so they show one number. The form
sends no amount: the quote shown and the price stored on the Booking are each computed on the server, at their own
moment.

Price tiers (FB-5): the Item may have more Item Prices in the same list, one per UOM, whose UOM is 24, 168 or 720 hours
(`pricing.split_rows`): the price of a day, a week and a month. For a period the hours are priced as the cheapest
combination (`pricing.tier_quote`) and `price` returns the effective hourly rate of that total, so every consumer's
hours x rate is the tier total. Without such rows nothing changes. Needs a site; the arithmetic is in `pricing`
(pure)."""

from dataclasses import dataclass
from datetime import timedelta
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


def guest_price_list():
	"""The Price List of the guest price: the Webshop's own when Webshop is installed and has one, else
	`Booking Settings.rental_price_list`."""
	if _installed("webshop"):
		listed = frappe.get_cached_doc("Webshop Settings").price_list
		if listed:
			return listed
	return frappe.get_cached_doc("Booking Settings").get("rental_price_list")


def _price_rows(item_code, price_list):
	"""The Item Prices that apply to a guest today, each with its rate, UOM and currency: of this list and Item, for
	everybody (no customer or batch), selling, valid today; the newest start of validity first, then the newest row.
	Empty when there is none, or the list is not an enabled selling list."""
	today = frappe.utils.nowdate()
	return frappe.db.sql(
		"""select p.price_list_rate as rate, p.uom, p.currency from `tabItem Price` p
		join `tabPrice List` l on l.name = p.price_list and l.enabled = 1 and l.selling = 1
		where p.item_code = %(item)s and p.price_list = %(list)s and p.selling = 1
			and ifnull(p.customer, '') = '' and ifnull(p.batch_no, '') = ''
			and (p.valid_from is null or p.valid_from <= %(today)s)
			and (p.valid_upto is null or p.valid_upto >= %(today)s)
		order by p.valid_from desc, p.creation desc""",
		{"item": item_code, "list": price_list, "today": today},
		as_dict=True,
	)


@dataclass(frozen=True)
class ItemRates:
	"""The `currency` of an Item's price rows and its `rates`: `{"hour": per hour}` plus `"day"`, `"week"` and `"month"`
	(the price of ONE such unit) for each the Item has."""

	currency: str
	rates: dict


def item_rates(item_code, price_list=None):
	"""`ItemRates` of the Item in a price list (default: the guest's), or None when there is no price (no ERPNext, no
	list, an Item that is disabled or not for sale, no Item Price, a price that is not a number). A variant without a
	price of its own takes the price of its template. Pricing rules are not applied: the price of the list is the
	price. The hourly rate is the row that is not a day, week or month price (`pricing.split_rows`), converted as
	`pricing.hourly_rate` does; a tier row in another currency, of no price or not a number is left out."""
	if not _installed("erpnext") or not item_code:
		return None
	item = frappe.db.get_value(
		"Item", item_code, ["disabled", "is_sales_item", "stock_uom", "variant_of"], as_dict=True
	)
	if not item or item.disabled or not item.is_sales_item:
		return None
	price_list = price_list or guest_price_list()
	if not price_list:
		return None
	rows = _price_rows(item_code, price_list) or (
		item.variant_of and _price_rows(item.variant_of, price_list)
	)
	if not rows:
		return None
	table = frappe.get_all(
		"UOM Conversion Detail",
		filters={"parent": item_code, "parenttype": "Item"},
		fields=["uom", "conversion_factor"],
	)
	conversions = {r.uom: r.conversion_factor for r in table}
	base, tiers = pricing.split_rows(rows, item.stock_uom, conversions)
	if not base or not base.rate:
		return None
	try:
		rates = {pricing.HOUR_UNIT: pricing.hourly_rate(base.rate, base.uom, item.stock_uom, conversions)}
	except pricing.PricingError:
		return None
	for unit, row in tiers.items():
		if row.currency == base.currency and row.rate:
			try:
				rates[unit] = pricing.to_rate(row.rate)
			except pricing.PricingError:
				continue
	return ItemRates(base.currency, rates)


def item_rate(item_code):
	"""`(hourly rate, currency)` of the Item for a guest, or None when there is no price (see `item_rates`)."""
	found = item_rates(item_code)
	return (found.rates[pricing.HOUR_UNIT], found.currency) if found else None


def field_places(fieldname, currency=None):
	"""The decimals of a money field (`rate`, `amount`) of an order line: ERPNext's currency precision unless the site set
	one. The rate of a line is rounded to them, so a total made of a rate and the hours is exact only to those."""
	from frappe.model.meta import get_field_precision

	return get_field_precision(frappe.get_meta("Quotation Item").get_field(fieldname), None, currency)


def tiered(item_code, hours, price_list=None, hour_rate=None):
	"""The `pricing.Tiered` price of `hours` of the Item, or None when it has no day, week or month price (then the
	price is `hours x rate`, exactly as before; `Tiered.cheaper` says whether the tiers make the period cheaper).
	`hour_rate` is the hourly rate to use instead of the Item Price's (the one ERPNext puts on the line)."""
	found = item_rates(item_code, price_list)
	if not found or len(found.rates) < 2:
		return None
	return pricing.tier_quote(hours, {**found.rates, **({pricing.HOUR_UNIT: hour_rate} if hour_rate else {})})


def rate_of(event, hours=None):
	"""`(rate, currency, source)` of one hour of the Offer, or None when it has no rate. With `hours` (the billable hours
	of a period) and tier prices that make the period cheaper, the rate is the effective hourly rate of the tier total."""
	if event.item:
		try:
			found = item_rate(event.item)
			if found and found[0] > 0 and found[1] and hours:
				result = tiered(event.item, hours)
				if result and result.cheaper:
					found = (
						pricing.effective_rate(result.total, hours, field_places("rate", found[1])),
						found[1],
					)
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
	found = rate_of(event, pricing.billable_hours(minutes, min_hours))
	if not found:
		return None
	return Priced(pricing.quote(minutes, found[0], min_hours), found[1], found[2])


def stored_price(booking, event):
	"""`Priced` from what the Booking stored at the request (its hours and rate), or None for a booking that has no
	price (made without a rate, or before the price was stored): such a booking is never priced again."""
	if not (booking.rental_billable_hours and booking.rate_snapshot):
		return None
	return price(event, booking.duration_minutes or 1, rate=booking.rate_snapshot, currency=booking.currency)


def hourly_first(doc, method=None):
	"""`on_update` of an Item Price: Webshop's price block (product page, list, wishlist, variant selector) shows the
	FIRST Item Price of the Item and list, and ERPNext reads them by `modified` ascending, that is the row edited longest
	ago. When the hourly row of a rental Item is saved, the day, week and month rows of the same list that are not newer
	than it are moved to just after it (`modified` only, no event), so the hourly price stays the one the page shows."""
	if not doc.item_code or not frappe.db.exists("Booking Offer", {"item": doc.item_code}):
		return
	stock_uom = frappe.db.get_value("Item", doc.item_code, "stock_uom")
	table = {
		row.uom: row.conversion_factor
		for row in frappe.get_all(
			"UOM Conversion Detail",
			filters={"parent": doc.item_code, "parenttype": "Item"},
			fields=["uom", "conversion_factor"],
		)
	}

	def tier(uom):
		return pricing.tier_of(pricing.unit_hours(uom, stock_uom, table))

	if tier(doc.uom):
		return  # a tier row was saved: the hourly row is older than it
	saved = frappe.utils.get_datetime(doc.modified)
	for row in frappe.get_all(
		"Item Price",
		filters={"item_code": doc.item_code, "price_list": doc.price_list, "name": ["!=", doc.name]},
		fields=["name", "uom", "modified"],
	):
		if tier(row.uom) and frappe.utils.get_datetime(row.modified) <= saved:
			frappe.db.set_value(
				"Item Price", row.name, "modified", saved + timedelta(microseconds=1), update_modified=False
			)
