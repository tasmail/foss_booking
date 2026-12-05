import frappe

from foss_booking.booking_core.cells import ensure_schema
from foss_booking.notify.templates import missing_templates

ROLES = ("Booking Manager", "Booking Resource")
LANGUAGES = ("uk", "ru", "en")
OFFSETS = (1440, 120)
MENU_LABEL = "Book online"
MENU_ROW = "foss_booking_menu_row"  # site default: the name of the Top Bar Item this app made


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


def sync_menu_entry(enabled, route, old_route=None):
	"""The menu entry of the booking pages: a standard Top Bar Item of Website Settings (no Website Kit needed).

	Ownership: the app remembers the `name` of the row it made in the site default `MENU_ROW` (a row name survives any
	edit of its label, address or place). Only that row is ever moved or removed; a row the owner made is never
	touched. While booking is on: nothing happens when any row already points to `/<route>`; else the app's own row is
	moved there (its label kept), else a row is made with the label in the site language. While booking is off (or the
	app's row would duplicate an owner's row) the app's row is removed. The website cache is cleared after a change.
	`old_route` is kept for the callers; the row is found by its name, not by an address."""
	target = f"/{route}"
	website = frappe.get_single("Website Settings")
	own_name = frappe.db.get_default(MENU_ROW)
	own = next((row for row in website.top_bar_items if own_name and row.name == own_name), None)
	others = [row for row in website.top_bar_items if row is not own]
	if enabled and not any(row.url == target for row in others):
		if own is not None and own.url == target:
			return
		if own is not None:
			own.url = target
		else:
			language = frappe.db.get_single_value("System Settings", "language") or "en"
			own = website.append(
				"top_bar_items", {"label": frappe._(MENU_LABEL, lang=language), "url": target}
			)
	elif own is not None:
		website.remove(own)
		own = None
	else:
		return
	website.save(ignore_permissions=True)
	frappe.db.set_default(MENU_ROW, own.name if own is not None else "")
	from frappe.website.utils import clear_website_cache

	clear_website_cache()


def sync_menu_from_settings():
	settings = frappe.get_doc("Booking Settings")
	sync_menu_entry(settings.enabled, (settings.public_route or "book").strip("/"))


def after_install():
	ensure_roles()
	ensure_settings()
	ensure_price_list_type()
	ensure_email_templates()
	ensure_schema()


def after_migrate():
	ensure_roles()
	sync_menu_from_settings()
	ensure_price_list_type()
	ensure_email_templates()
	ensure_schema()
	from foss_booking.shadow import warn_if_shadowed

	warn_if_shadowed()
