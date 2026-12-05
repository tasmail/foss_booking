"""The "Rental" tab of an Item: the link to its booking offer, or the "Make rentable" button that makes the offer with
the defaults (minimum one hour, one machine named after the Item, no schedule of its own, so the default-for-all
working hours apply, round the clock when there is none). The list of the Item's requests and bookings is the
"Online booking" group of the Connections of the same form (`visibility.py`), not a second list here.

Also the time unit of rental Items in the site language (owner decision K15): a UOM "Година" (uk) or "Час" (ru), one
hour each, is made when it is missing; an English site uses ERPNext's "Hour"."""

import frappe
from frappe import _

from foss_booking.engine.rental import MSG_ITEM_USED, RentalError
from foss_booking.rules import make_slug
from foss_booking.utils import rule_errors

MODULE = "Online Booking"
HOUR = "Hour"
TIME_UOMS = {"uk": "Година", "ru": "Час"}  # by the language of the site; any other language: ERPNext's "Hour"
ITEM_FIELDS = {
	"Item": [
		{
			"fieldname": "booking_tab",
			"fieldtype": "Tab Break",
			"label": "Rental",
			"insert_after": "total_projected_qty",
			"module": MODULE,
		},
		{
			"fieldname": "booking_offer_html",
			"fieldtype": "HTML",
			"label": "Booking offer",
			"insert_after": "booking_tab",
			"module": MODULE,
		},
	]
}
MSG_HAS_STOCK = "The item {item} has stock transactions: it cannot become a rental item."


def time_uom_name(language):
	"""The name of the time unit for a site language (`uk`, `ru`, `en-US` ...)."""
	return TIME_UOMS.get((language or "").split("-")[0].lower(), HOUR)


def ensure_time_uom():
	"""The time unit of the site language, made when missing (fractions allowed, one hour); returns its name."""
	name = time_uom_name(frappe.db.get_single_value("System Settings", "language"))
	if not frappe.db.exists("UOM", name):
		frappe.get_doc({"doctype": "UOM", "uom_name": name, "must_be_whole_number": 0, "enabled": 1}).insert(
			ignore_permissions=True
		)
	# the category of ERPNext's "Hour" (its name follows the language of the setup wizard, e.g. "Time" or "Время")
	category = frappe.db.get_value(
		"UOM Conversion Factor", {"to_uom": HOUR}, "category"
	) or frappe.db.get_value("UOM Conversion Factor", {"from_uom": HOUR}, "category")
	if (
		name != HOUR
		and category
		and not frappe.db.exists("UOM Conversion Factor", {"from_uom": name, "to_uom": HOUR})
	):
		frappe.get_doc(
			{
				"doctype": "UOM Conversion Factor",
				"category": category,
				"from_uom": name,
				"to_uom": HOUR,
				"value": 1,
			}
		).insert(ignore_permissions=True)
	return name


def ensure_setup():
	"""After install and every migrate: the Rental tab fields of Item and the time unit of the site language."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(ITEM_FIELDS, update=True)
	ensure_time_uom()


def _free_slug(doctype, title):
	"""An address part from the title that no record of `doctype` uses yet (`-2`, `-3` ... added when taken)."""
	base = make_slug(title) or "rental"
	slug, number = base, 1
	while frappe.db.exists(doctype, slug) or frappe.db.exists(doctype, {"slug": slug}):
		number += 1
		slug = f"{base}-{number}"
	return slug


@frappe.whitelist()
def offer_of_item(item):
	"""For the Rental tab: the Item's offer (name and title) when the user may read it, whether the Item already has
	one, and whether the user may make one."""
	frappe.has_permission("Item", "read", item, throw=True)
	offer = frappe.db.get_value("Booking Offer", {"item": item}, ["name", "title"], as_dict=True)
	readable = offer and frappe.has_permission("Booking Offer", "read", offer.name)
	return {
		"offer": offer if readable else None,
		"used": bool(offer),
		"can_make": bool(
			frappe.has_permission("Booking Offer", "create")
			and frappe.has_permission("Booking Resource", "create")
		),
	}


@frappe.whitelist(methods=["POST"])
def make_rentable(item):
	"""Make the rental offer of an Item with the defaults: one machine named after the Item (capacity 1, no schedule
	of its own), the offer (Rental, minimum one hour, published). A stock Item without stock transactions becomes a
	non-stock Item; an Item with no Item Price and no extra UOM gets the time unit of the site; an Item with stock
	transactions, or one that already has an offer, is refused. Every insert and save checks the user's own
	permissions; returns the offer's name."""
	frappe.has_permission("Item", "read", item, throw=True)
	frappe.has_permission("Booking Offer", "create", throw=True)
	doc = frappe.get_doc("Item", item)
	other = frappe.db.get_value("Booking Offer", {"item": doc.name}, "name")
	with rule_errors():
		if other:
			raise RentalError("item_used", MSG_ITEM_USED, item=doc.name, offer=other)
	if doc.is_stock_item and frappe.db.exists(
		"Stock Ledger Entry", {"item_code": doc.name, "is_cancelled": 0}
	):
		frappe.throw(_(MSG_HAS_STOCK).format(item=doc.name))
	uom = ensure_time_uom()
	# ERPNext empties the UOM conversion table when the stock UOM changes, and an Item Price keeps its own UOM:
	# the unit is changed only on an Item that has neither, so nothing the owner set up is lost
	plain = len(doc.uoms) <= 1 and not frappe.db.exists("Item Price", {"item_code": doc.name})
	if doc.is_stock_item or (plain and doc.stock_uom != uom):
		doc.is_stock_item = 0
		if plain:
			doc.stock_uom = uom
		doc.save()
	title = doc.item_name or doc.name
	unit = frappe.get_doc(
		{
			"doctype": "Booking Resource",
			"title": title,
			"slug": _free_slug("Booking Resource", title),
			"kind": "Resource",
			"capacity": 1,
			"active": 1,
		}
	).insert()
	offer = frappe.get_doc(
		{
			"doctype": "Booking Offer",
			"title": title,
			"slug": _free_slug("Booking Offer", title),
			"booking_mode": "Rental",
			"rental_min_hours": 1,
			"is_published": 1,
			"item": doc.name,
			"resources": [{"resource": unit.name}],
		}
	).insert()
	return offer.name
