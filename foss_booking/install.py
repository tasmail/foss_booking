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


def after_install():
	ensure_roles()
	ensure_settings()
	ensure_price_list_type()
	ensure_email_templates()
	ensure_schema()


def after_migrate():
	ensure_roles()
	ensure_price_list_type()
	ensure_email_templates()
	ensure_schema()
	from foss_booking.shadow import warn_if_shadowed

	warn_if_shadowed()
