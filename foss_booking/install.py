import frappe

from foss_booking.booking_core.cells import ensure_schema
from foss_booking.integration import LABEL as MENU_LABEL
from foss_booking.notify.templates import missing_templates

ROLES = ("Booking Manager", "Booking Resource")
LANGUAGES = ("uk", "ru", "en")
OFFSETS = (1440, 120)
MENU_ROW = "foss_booking_menu_row"  # site default: the name of the Top Bar Item this app made
MENU_ROUTE = "foss_booking_menu_route"  # site default: the address that row was made for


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


def sync_menu_entry(enabled, route):
	"""The menu entry of the booking pages: a standard Top Bar Item of Website Settings (no Website Kit needed).

	Ownership: the app remembers the `name` of the row it made in the site default `MENU_ROW` (a row name survives any
	edit of its label, address or place) and the address it made it for in `MENU_ROUTE`. Only that row is ever moved
	or removed; a row the owner made is never touched. While booking is on: nothing happens when any other row already
	points to `/<route>`, or when the owner deleted the app's row and the address is still the same (a deleted row
	stays deleted); else the app's own row is moved there (its label kept), else a row is made. The label is the
	English source "Online booking": the navbar of Frappe and of the kit translate it for each visitor. While booking
	is off (or the app's row would duplicate an owner's row) the app's row is removed and the app forgets it, so
	switching on again makes a new one. The website cache is cleared after a change."""
	target = f"/{route}"
	website = frappe.get_single("Website Settings")
	own_name = frappe.db.get_default(MENU_ROW)
	own = next((row for row in website.top_bar_items if own_name and row.name == own_name), None)
	others = [row for row in website.top_bar_items if row is not own]
	if enabled and not any(row.url == target for row in others):
		if own is not None and own.url == target:
			return
		if own is None and own_name and frappe.db.get_default(MENU_ROUTE) == target:
			return  # the owner deleted the app's row: it stays deleted until the address or the switch changes
		if own is not None:
			own.url = target
		else:
			own = website.append("top_bar_items", {"label": MENU_LABEL, "url": target})
	elif own is not None:
		website.remove(own)
		own = None
	else:
		if own_name:  # nothing of the app's left in the menu: forget it
			frappe.db.set_default(MENU_ROW, "")
			frappe.db.set_default(MENU_ROUTE, "")
		return
	website.save(ignore_permissions=True)
	frappe.db.set_default(MENU_ROW, own.name if own is not None else "")
	frappe.db.set_default(MENU_ROUTE, target if own is not None else "")
	from frappe.website.utils import clear_website_cache

	clear_website_cache()


def sync_menu_from_settings():
	"""The menu entry in line with Booking Settings. It is only a link: an error (for example a Website Settings that
	does not validate any more) is logged and never stops a migrate or the save of Booking Settings."""
	try:
		settings = frappe.get_doc("Booking Settings")
		sync_menu_entry(settings.enabled, (settings.public_route or "book").strip("/"))
	except Exception:  # noqa: BLE001 - the menu entry must never stop a migrate
		frappe.log_error(title="Booking: menu entry not synced")


def before_uninstall():
	"""Remove the menu row this app made (never one the owner made)."""
	sync_menu_entry(False, "")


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
