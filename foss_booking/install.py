import frappe

from foss_booking.booking_core.cells import ensure_schema
from foss_booking.notify.templates import missing_templates

ROLES = ("Booking Manager", "Booking Resource")
LANGUAGES = ("uk", "ru", "en")
OFFSETS = (1440, 120)


def erpnext_installed():
	return "erpnext" in frappe.get_installed_apps()


def ensure_roles():
	"""The two roles of the app, made once; safe to run again (also after every migrate)."""
	for name in ROLES:
		if not frappe.db.exists("Role", name):
			frappe.get_doc({"doctype": "Role", "role_name": name, "desk_access": 1}).insert(
				ignore_permissions=True
			)


def ensure_email_templates():
	"""Add the shipped Email Templates "Booking: <kind> (<language>)" that are missing; an existing one (the owner's
	edit) is never touched."""
	existing = frappe.get_all("Email Template", filters={"name": ["like", "Booking: %"]}, pluck="name")
	for name, subject, html in missing_templates(existing):
		frappe.get_doc(
			{
				"doctype": "Email Template",
				"name": name,
				"subject": subject,
				"use_html": 1,
				"response_html": html,
			}
		).insert(ignore_permissions=True)


def ensure_settings():
	"""First-install values of Booking Settings: the three languages, the default language (uk on a Ukrainian site,
	else en), the business zone of the System Settings, the reminders 24 h and 2 h before and (with ERPNext) a Lead for a new booker. `enabled` stays off."""
	settings = frappe.get_doc("Booking Settings")
	if not settings.languages_offered:
		for language in LANGUAGES:
			settings.append("languages_offered", {"language": language})
	if not settings.default_language:
		settings.default_language = "uk" if (frappe.local.lang or "en").startswith("uk") else "en"
	if not settings.business_time_zone:
		settings.business_time_zone = frappe.db.get_single_value("System Settings", "time_zone") or None
	if erpnext_installed():  # first install only: a Lead for a new booker is the useful default with ERPNext
		settings.create_lead = 1
	if not settings.reminder_offsets:
		for minutes in OFFSETS:
			settings.append("reminder_offsets", {"minutes_before": minutes})
	settings.save(ignore_permissions=True)


def ensure_price_list_type():
	"""The hidden type of `rental_price_list` (a Dynamic Link): Frappe refuses a link whose type is empty, and a site
	that saved its settings before the field existed has no stored value (a Single has no default for old rows)."""
	frappe.db.set_single_value("Booking Settings", "rental_price_list_doctype", "Price List")


RENTAL_LINES = "eval:(doc.items||[]).some(r => r.is_bookable)"
# a line without its own start takes the document's: then the document's start is needed
OPEN_LINES = "eval:(doc.items||[]).some(r => r.is_bookable && !r.rental_start)"


def _header_fields():
	return [
		{
			"fieldname": "rental_period_section",
			"fieldtype": "Section Break",
			"label": "Rental period",
			"insert_after": "ignore_pricing_rule",
			"depends_on": RENTAL_LINES,
		},
		{
			"fieldname": "rental_start",
			"fieldtype": "Datetime",
			"label": "Rental start",
			"insert_after": "rental_period_section",
			"depends_on": RENTAL_LINES,
			"mandatory_depends_on": OPEN_LINES,
		},
		{"fieldname": "rental_period_column", "fieldtype": "Column Break", "insert_after": "rental_start"},
		{
			"fieldname": "rental_end",
			"fieldtype": "Datetime",
			"label": "Rental end",
			"insert_after": "rental_period_column",
			"depends_on": RENTAL_LINES,
			"description": "Applies to every rental line that has no period of its own.",
		},
	]


def _line_fields():
	return [
		{
			"fieldname": "is_bookable",
			"fieldtype": "Check",
			"label": "Rental line",
			"insert_after": "item_code",
			"hidden": 1,
			"read_only": 1,
		},
		{
			"fieldname": "rental_section",
			"fieldtype": "Section Break",
			"label": "Rental period",
			"insert_after": "item_name",
			"depends_on": "eval:doc.is_bookable",
		},
		{
			"fieldname": "rental_start",
			"fieldtype": "Datetime",
			"label": "Rental start",
			"insert_after": "rental_section",
			"description": "Empty: the period of the document.",
		},
		{
			"fieldname": "rental_end",
			"fieldtype": "Datetime",
			"label": "Rental end",
			"insert_after": "rental_start",
		},
		{"fieldname": "rental_column", "fieldtype": "Column Break", "insert_after": "rental_end"},
		{
			"fieldname": "booking_resource",
			"fieldtype": "Link",
			"options": "Booking Resource",
			"label": "Resource",
			"insert_after": "rental_column",
			"description": "Empty: a free one is chosen on save.",
		},
		{
			"fieldname": "booking",
			"fieldtype": "Link",
			"options": "Booking",
			"label": "Booking",
			"insert_after": "booking_resource",
			"read_only": 1,
			"no_copy": 1,
		},
	]


def order_fields():
	"""The Custom Fields of a rental or booking on Quotation and Sales Order (plan C5): the period of the document and
	the line's own period, unit and Booking. Module "Online Booking", so uninstalling the app removes them."""
	fields = {
		"Quotation": _header_fields(),
		"Sales Order": _header_fields(),
		"Quotation Item": _line_fields(),
		"Sales Order Item": _line_fields(),
	}
	for rows in fields.values():
		for row in rows:
			row["module"] = "Online Booking"
	return fields


def ensure_order_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(order_fields(), update=True)


def ensure_lost_reasons():
	"""The Quotation Lost Reasons of a declined request and of a customer's cancellation ("Set as Lost" needs one), in
	the site language; made once (a reason the owner deleted later is not made again), never renamed."""
	from foss_booking.orders import LOST_REASONS

	if frappe.db.get_default("foss_booking_lost_reasons_seeded"):
		return
	language = frappe.db.get_single_value("System Settings", "language") or "en"
	for text in LOST_REASONS:
		names = {text, frappe._(text, lang=language)}
		if not any(frappe.db.exists("Quotation Lost Reason", name) for name in names):
			frappe.get_doc(
				{"doctype": "Quotation Lost Reason", "order_lost_reason": frappe._(text, lang=language)}
			).insert(ignore_permissions=True)
	frappe.db.set_default("foss_booking_lost_reasons_seeded", "1")


def after_install():
	ensure_roles()
	ensure_settings()
	ensure_price_list_type()
	ensure_email_templates()
	ensure_schema()
	ensure_order_fields()
	ensure_lost_reasons()


def after_migrate():
	ensure_roles()
	ensure_price_list_type()
	ensure_email_templates()
	ensure_schema()
	ensure_order_fields()
	ensure_lost_reasons()
	from foss_booking.shadow import warn_if_shadowed

	warn_if_shadowed()
