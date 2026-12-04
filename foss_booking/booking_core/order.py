"""The draft Sales Order of an approved rental (plan 5): after the owner approves, the booker gets a Customer (from his
Lead when there is one, so the CRM link stays; an existing Contact is linked, never copied) and a DRAFT Sales Order:
the Item of the service, the billable hours as the quantity at the rate stored on the booking, the interval in the
line text. The order is never submitted: the manager adds transport or an operator and submits it. Only for a rental
whose service is linked to an Item, only with ERPNext, and once per booking (`Booking.sales_order`). Runs through
`erp._guarded`: a failure is logged, sets `erp_link_failed` and never loses the approval. Needs a site: covered by
`tests/integration`."""

from contextlib import contextmanager

import frappe

from foss_booking.booking_core import erp, logic, orderlogic
from foss_booking.notify.content import display_id
from foss_booking.reports.logic import to_local


@contextmanager
def _unrestricted():
	"""The ERPNext documents of the order (Customer, Sales Order) are made on behalf of the approval, whoever approves:
	a Booking Manager without CRM or Selling rights must still get the order. ERPNext reads other documents with the
	permission of the session user while it validates them (the Item, the Customer), which a flag on the new document
	does not cover, so only these inserts run as Administrator; the user is restored on exit."""
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		yield
	finally:
		frappe.set_user(user)


def _unlinked_contact(contact, customer):
	"""Add the Customer to the links of the Contact (once)."""
	row = frappe.db.exists(
		"Dynamic Link",
		{"parent": contact, "parenttype": "Contact", "link_doctype": "Customer", "link_name": customer},
	)
	if not row:
		doc = frappe.get_doc("Contact", contact)
		doc.append("links", {"link_doctype": "Customer", "link_name": customer})
		doc.save(ignore_permissions=True)


def ensure_customer(doc):
	"""`(customer, created)`: the Customer of the booking: the one it already has, one that owns the Contact or Lead of
	the address, else a new one (from the Lead, else from the booker; `created` is then true). The Contact of the
	address ends up linked to it. The inserts skip the permission check: the manager who approves may have no CRM or
	Selling role, and the approval must not depend on it."""
	if doc.customer:
		return doc.customer, False
	created = False
	contact, customer = erp.find_party(doc.booker_email)
	if not customer:
		lead = doc.lead or frappe.db.get_value("Lead", {"email_id": doc.booker_email})
		customer = lead and frappe.db.get_value("Customer", {"lead_name": lead})  # converted before
		if not customer and lead:
			from erpnext.crm.doctype.lead.lead import _make_customer

			made = _make_customer(lead, ignore_permissions=True)
			made.customer_name = orderlogic.customer_name(
				made.customer_name, doc.booker_email, lambda name: frappe.db.exists("Customer", name)
			)
			made.customer_group = _leaf_group(made.customer_group)
			made.insert(ignore_permissions=True)
			customer, created = made.name, True
		elif not customer:
			customer, created = _new_customer(doc, has_contact=bool(contact)), True
	if contact:
		_unlinked_contact(contact, customer)
	return customer, created


def _leaf_group(name):
	"""The Customer Group of Selling Settings, or a group below it when it is a folder (ERPNext refuses a folder)."""
	if not name or not frappe.db.get_value("Customer Group", name, "is_group"):
		return name
	node = frappe.db.get_value("Customer Group", name, ["lft", "rgt"], as_dict=True)
	below = frappe.db.get_value(
		"Customer Group",
		{"is_group": 0, "lft": [">", node.lft], "rgt": ["<", node.rgt]},
		"name",
		order_by="lft asc",
	)
	return below or name


def _new_customer(doc, has_contact):
	settings = frappe.get_cached_doc("Selling Settings")
	made = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": orderlogic.customer_name(
				doc.booker_name, doc.booker_email, lambda name: frappe.db.exists("Customer", name)
			),
			"customer_type": "Individual",
			"customer_group": _leaf_group(settings.customer_group),
			"territory": settings.territory,
			# without a Contact of the address ERPNext makes the primary one from these two; with one it is linked
			"email_id": None if has_contact else doc.booker_email,
			"mobile_no": None if has_contact else (doc.booker_phone or None),
		}
	)
	made.insert(ignore_permissions=True)
	return made.name


def _line(item_code, hours, rate, text, delivery):
	stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")
	table = frappe.get_all(
		"UOM Conversion Detail",
		filters={"parent": item_code, "parenttype": "Item"},
		fields=["uom", "conversion_factor"],
	)
	uom, factor = orderlogic.line_unit(stock_uom, {r.uom: r.conversion_factor for r in table})
	return {
		"item_code": item_code,
		"qty": hours,
		"uom": uom,
		"conversion_factor": factor,
		"rate": rate,
		"price_list_rate": rate,
		"description": text,
		"delivery_date": delivery,
	}


def create(name):
	"""Create the draft Sales Order of the rental `name` when it is due; return its name or None."""
	doc = frappe.get_doc("Booking", name, for_update=True)
	event = frappe.get_cached_doc("Booking Event Type", doc.event_type)
	if (
		doc.status != logic.CONFIRMED
		or doc.sales_order
		or event.booking_mode != "Rental"
		or event.item_doctype != "Item"
		or not event.item
		or not (doc.rental_billable_hours and doc.rate_snapshot)
	):
		return None
	import erpnext
	from erpnext.setup.utils import get_exchange_rate

	from foss_booking.rental import rates

	zone = frappe.get_cached_doc("Booking Settings").business_time_zone
	start = to_local(frappe.utils.get_datetime(doc.start_utc), zone)
	end = to_local(frappe.utils.get_datetime(doc.end_utc), zone)
	company = frappe.defaults.get_global_default("company")
	company_currency = erpnext.get_company_currency(company)
	with _unrestricted():
		customer, created = ensure_customer(doc)
	text = orderlogic.interval_text(
		f"{start:%Y-%m-%d %H:%M}", f"{end:%Y-%m-%d %H:%M}", display_id(doc.public_id)
	)
	currency = doc.currency or company_currency
	rate = get_exchange_rate(currency, company_currency, start.date()) if currency != company_currency else 1
	order = frappe.get_doc(
		{
			"doctype": "Sales Order",
			"customer": customer,
			"company": company,
			"order_type": "Sales",
			"transaction_date": frappe.utils.nowdate(),
			"delivery_date": start.date(),
			"currency": currency,
			"conversion_rate": rate,
			"selling_price_list": rates.guest_price_list(),
			"price_list_currency": currency,
			"plc_conversion_rate": rate,
			"ignore_pricing_rule": 1,
			"items": [_line(event.item, doc.rental_billable_hours, doc.rate_snapshot, text, start.date())],
		}
	)
	with _unrestricted():
		order.insert(ignore_permissions=True)
	order.add_comment("Comment", f"{text} Created from the booking {doc.name}.")
	frappe.db.set_value(
		"Booking",
		name,
		{
			"sales_order_doctype": "Sales Order",
			"sales_order": order.name,
			"customer_doctype": "Customer",
			"customer": customer,
			"created_customer": int(created or bool(doc.created_customer)),
			"erp_link_failed": 0,
		},
		update_modified=False,
	)
	return order.name


def finalize(name):
	"""After a rental is Confirmed: its draft Sales Order, guarded."""
	erp._guarded(name, create)
