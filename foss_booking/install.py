import frappe

from foss_booking.booking_core.cells import ensure_schema
from foss_booking.default_texts import missing_texts

ROLES = ("Booking Manager", "Booking Specialist")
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


def ensure_email_texts():
	"""Add the default e-mail texts whose (kind, language) pair is missing; an existing text is never touched."""
	settings = frappe.get_doc("Booking Settings")
	added = missing_texts((row.kind, row.language) for row in settings.email_texts)
	for kind, language, subject, body in added:
		settings.append("email_texts", {"kind": kind, "language": language, "subject": subject, "body": body})
	if added:
		settings.save(ignore_permissions=True)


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
	ensure_email_texts()
	ensure_schema()


def after_migrate():
	ensure_roles()
	ensure_price_list_type()
	ensure_email_texts()
	ensure_schema()
	from foss_booking.shadow import warn_if_shadowed

	warn_if_shadowed()
