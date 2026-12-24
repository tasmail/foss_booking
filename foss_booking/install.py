import os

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
	"""Remove the menu row this app made (never one the owner made) and the two site defaults that name it. Like the
	sync of a migrate it is only a link: an error is logged and never stops the uninstall."""
	try:
		sync_menu_entry(False, "")
		frappe.db.delete("DefaultValue", {"defkey": ("in", (MENU_ROW, MENU_ROUTE))})
	except Exception:  # noqa: BLE001 - the menu entry must never stop an uninstall
		frappe.log_error(title="Booking: menu entry not removed")
	remove_dock()


def remove_dock():
	"""Drop the app's `Dock` (Frappe 16 only) and every dock row that names its module."""
	if not frappe.db.exists("DocType", "Dock"):
		return
	from frappe.desk.doctype.dock.dock import remove_sidebar_rows

	for name in frappe.get_all("Dock", filters={"app": "foss_booking"}, pluck="name"):
		frappe.delete_doc("Dock", name, ignore_permissions=True, force=True)
	remove_sidebar_rows("Online Booking")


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
	sync_menu_from_settings()
	ensure_price_list_type()
	ensure_email_templates()
	ensure_schema()
	ensure_order_fields()
	ensure_lost_reasons()
	from foss_booking.shadow import warn_if_shadowed

	warn_if_shadowed()


def check_cart_templates():
	"""`after_install` and `after_migrate`: Webshop's cart templates and its order page are overridden by the app
	installed last; when Webshop was installed after this app its templates win, a rental cart shows no period (the
	guards still refuse a direct order) and the order page has no working Pay. When the page `order` of ANOTHER app
	(not ERPNext, not Webshop) is the one this app replaces, that is named too. Each is logged once per migrate as an
	Error Log row."""
	if "webshop" not in frappe.get_installed_apps():
		return
	from frappe.utils.jinja import get_jenv

	from foss_booking.payment import order_page_app

	frappe.local.jloader = (
		None  # a loader cached earlier in this process may not know this app yet (install-app)
	)
	frappe.local.jenv = None
	for name in ("cart_items.html", "place_order.html"):
		path = get_jenv().get_template(f"templates/includes/cart/{name}").filename or ""
		if "foss_booking" not in path:
			frappe.log_error(
				title="Booking: Webshop cart templates win over the rental cart",
				message=f"templates/includes/cart/{name} resolves to {path}: install foss_booking after webshop.",
			)
			break
	# the route of a page follows the installation order alone: `template_apps` changes the template, not the route
	winner = order_page_app()
	if winner != "foss_booking":
		frappe.log_error(
			title="Booking: the order page of another app wins over the payment page",
			message=f"The page `order` resolves to the app {winner}, so there is no Pay of foss_booking on it: install "
			"foss_booking after webshop (the order page of another app, if that is the one, is used as it is).",
		)
		return
	replaced = [
		app
		for app in frappe.get_installed_apps()
		if app not in ("frappe", "erpnext", "webshop", "foss_booking")
		and any(
			os.path.isfile(frappe.get_app_path(app, "templates", "pages", f"order.{ext}"))
			for ext in ("html", "py")
		)
	]
	if replaced:
		frappe.log_error(
			title="Booking: the order page of another app is replaced by the payment page",
			message=f"The app {', '.join(replaced)} ships its own page `order`; the page of foss_booking replaces it "
			"(it was installed earlier). Install foss_booking before it if that page is the one to keep.",
		)
