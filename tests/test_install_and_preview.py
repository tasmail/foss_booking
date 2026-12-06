from datetime import date, datetime, timedelta

import pytest
from helpers import Row

from foss_booking import install
from foss_booking.default_texts import TEXTS
from foss_booking.online_booking import preview as glue


@pytest.fixture(autouse=True)
def schema_calls(monkeypatch):
	"""The database schema step (the cell constraint) needs a site; here it is only counted."""
	calls = []
	monkeypatch.setattr(install, "ensure_schema", lambda: calls.append(1))
	# the Custom Fields and the Lost Reasons need ERPNext on a site: counted apart (tests/test_orders.py)
	monkeypatch.setattr(install, "ensure_order_fields", lambda: None)
	monkeypatch.setattr(install, "ensure_lost_reasons", lambda: None)
	return calls


class WebsiteSettings:
	"""Website Settings with its menu rows (Top Bar Items); a new row gets its name when the document is saved."""

	def __init__(self, frappe, rows=()):
		self.frappe, self.top_bar_items = frappe, [Row(row) for row in rows]
		frappe.docs[("Website Settings", "Website Settings")] = self

	def append(self, table, row):
		row = Row(row)
		getattr(self, table).append(row)
		return row

	def remove(self, row):
		self.top_bar_items.remove(row)

	def save(self, ignore_permissions=False):
		for number, row in enumerate(self.top_bar_items):
			row.setdefault("name", f"row{number}-{len(self.frappe.saved)}")
		self.frappe.saved.append(self)

	def menu(self):
		return [(row.label, row.url) for row in self.top_bar_items]


@pytest.fixture(autouse=True)
def website_cache(monkeypatch):
	import sys
	import types

	calls = []
	utils = types.ModuleType("frappe.website.utils")
	utils.clear_website_cache = lambda: calls.append(1)
	monkeypatch.setitem(sys.modules, "frappe.website", types.ModuleType("frappe.website"))
	monkeypatch.setitem(sys.modules, "frappe.website.utils", utils)
	return calls


def test_install_and_migrate_ensure_the_cell_constraint(frappe, schema_calls):
	settings_doc(frappe)
	WebsiteSettings(frappe)
	install.after_install()
	install.after_migrate()
	assert len(schema_calls) == 2


def settings_doc(frappe, **extra):
	from foss_booking.online_booking.doctype.booking_settings.booking_settings import BookingSettings

	doc = BookingSettings(**{"languages_offered": [], "reminder_offsets": [], **extra})
	frappe.docs[("Booking Settings", "Booking Settings")] = doc
	return doc


# --- install -----------------------------------------------------------------------------------------------------


def test_the_menu_entry_is_a_top_bar_item_that_follows_the_switch_and_the_route(frappe, website_cache):
	website = WebsiteSettings(frappe, [{"label": "Products", "url": "/all-products", "name": "p"}])
	install.sync_menu_entry(0, "book")
	assert website.menu() == [("Products", "/all-products")] and not frappe.saved  # off: nothing to add
	install.sync_menu_entry(1, "book")
	assert website.menu() == [
		("Products", "/all-products"),
		("Online booking", "/book"),
	]  # translated per visitor
	assert frappe.defaults[install.MENU_ROW] == website.top_bar_items[1].name and website_cache == [1]
	assert frappe.defaults[install.MENU_ROUTE] == "/book"
	install.sync_menu_entry(1, "book")
	assert len(website.menu()) == 2 and len(frappe.saved) == 1  # already there: no second row, no save
	website.top_bar_items[1].label = "Book a visit"  # the owner edits the label of the app's row
	install.sync_menu_entry(1, "reserve")
	assert website.menu() == [("Products", "/all-products"), ("Book a visit", "/reserve")]
	install.sync_menu_entry(0, "reserve")
	assert website.menu() == [("Products", "/all-products")]  # off: the app's row would lead to a 404
	assert not frappe.defaults[install.MENU_ROW] and len(website_cache) == 3


def test_a_row_the_owner_deleted_stays_deleted_until_the_address_or_the_switch_changes(frappe):
	website = WebsiteSettings(frappe)
	install.sync_menu_entry(1, "book")
	website.top_bar_items.clear()  # the owner deletes the app's row
	install.sync_menu_entry(1, "book")
	install.sync_menu_entry(1, "book")  # every migrate
	assert website.menu() == [] and len(frappe.saved) == 1
	install.sync_menu_entry(1, "reserve")  # a new address: a new row
	assert website.menu() == [("Online booking", "/reserve")]
	website.top_bar_items.clear()
	install.sync_menu_entry(0, "reserve")  # switched off: the app forgets its deleted row ...
	assert not frappe.defaults[install.MENU_ROW]
	install.sync_menu_entry(1, "reserve")  # ... and switching on again makes one
	assert website.menu() == [("Online booking", "/reserve")]


def test_the_menu_entry_never_touches_a_row_the_owner_made(frappe):
	own = {"label": "Our booking", "url": "/book", "name": "mine"}
	website = WebsiteSettings(frappe, [own])
	install.sync_menu_entry(1, "book")
	assert website.menu() == [("Our booking", "/book")] and not frappe.saved  # no duplicate
	install.sync_menu_entry(0, "book")
	assert website.menu() == [("Our booking", "/book")] and not frappe.saved  # not removed: not the app's
	install.sync_menu_entry(1, "reserve")
	assert website.menu() == [
		("Our booking", "/book"),
		("Online booking", "/reserve"),
	]  # not moved: a new row
	website.top_bar_items[0].url = "/reserve"  # the owner points their own row at the booking pages too
	install.sync_menu_entry(1, "reserve")
	assert website.menu() == [("Our booking", "/reserve")]  # the app's row would be a duplicate: removed


def test_uninstall_removes_only_the_apps_row_and_its_defaults(frappe):
	website = WebsiteSettings(frappe, [{"label": "Our link", "url": "/book", "name": "mine"}])
	install.sync_menu_entry(1, "reserve")
	deleted = []
	frappe.db.delete = lambda doctype, filters: deleted.append((doctype, filters))
	try:
		install.before_uninstall()
	finally:
		del frappe.db.delete
	assert website.menu() == [("Our link", "/book")] and not frappe.defaults[install.MENU_ROW]
	assert deleted == [("DefaultValue", {"defkey": ("in", (install.MENU_ROW, install.MENU_ROUTE))})]


def test_a_menu_error_never_stops_the_uninstall(frappe):
	website = WebsiteSettings(frappe)
	install.sync_menu_entry(1, "book")

	def refuse(ignore_permissions=False):
		raise frappe.ValidationError("Enable Google API in Google Settings.")

	website.save = refuse
	logged = []
	frappe.log_error = lambda title=None, **kwargs: logged.append(title)
	try:
		install.before_uninstall()
	finally:
		del frappe.log_error
	assert logged == ["Booking: menu entry not removed"]


def test_a_menu_error_is_logged_and_never_stops_a_migrate(frappe):
	settings_doc(frappe, enabled=1, public_route="book")
	website = WebsiteSettings(frappe)

	def refuse(ignore_permissions=False):
		raise frappe.ValidationError("Enable Google API in Google Settings.")

	website.save = refuse
	logged = []
	frappe.log_error = lambda title=None, **kwargs: logged.append(title)
	try:
		install.sync_menu_from_settings()
	finally:
		del frappe.log_error
	assert logged == ["Booking: menu entry not synced"]


def test_migrate_puts_the_menu_entry_in_line_with_the_settings(frappe):
	settings_doc(frappe, enabled=1, public_route="/reserve/")
	website = WebsiteSettings(frappe)
	install.sync_menu_from_settings()
	assert website.menu() == [("Online booking", "/reserve")]


def test_first_install_fills_the_defaults_and_keeps_the_site_closed(frappe):
	doc = settings_doc(frappe)
	frappe.values[("System Settings", "System Settings", "time_zone")] = "Europe/Kyiv"
	frappe.local.lang = "uk"
	install.after_install()
	assert [row.language for row in doc.languages_offered] == ["uk", "ru", "en"]
	assert [row.minutes_before for row in doc.reminder_offsets] == [1440, 120]
	assert doc.default_language == "uk" and doc.business_time_zone == "Europe/Kyiv" and not doc.enabled
	assert frappe.saved and len(templates_made(frappe)) == 48
	assert [row["role_name"] for row in frappe.inserted if "role_name" in row] == [
		"Booking Manager",
		"Booking Resource",
	]


def test_the_default_language_is_en_on_a_site_in_another_language_and_an_unset_zone_stays_empty(frappe):
	doc = settings_doc(frappe)
	frappe.local.lang = "de"
	install.ensure_settings()
	assert doc.default_language == "en" and doc.business_time_zone is None


def test_the_installer_never_overwrites_what_the_owner_set(frappe):
	frappe.rows["Email Template"] = [Row({"name": "Booking: reminder (ru)"})]  # the owner's edited template
	doc = settings_doc(
		frappe,
		languages_offered=[Row({"language": "uk"})],
		reminder_offsets=[Row({"minutes_before": 60})],
		default_language="ru",
		business_time_zone="Asia/Tokyo",
	)
	frappe.values[("System Settings", "System Settings", "time_zone")] = "Europe/Kyiv"
	install.after_install()
	assert [row.language for row in doc.languages_offered] == ["uk"]
	assert [row.minutes_before for row in doc.reminder_offsets] == [60]
	assert doc.default_language == "ru" and doc.business_time_zone == "Asia/Tokyo"
	made = templates_made(frappe)
	assert len(made) == 47 and "Booking: reminder (ru)" not in {row["name"] for row in made}


def templates_made(frappe):
	return [row for row in frappe.inserted if row.get("doctype") == "Email Template"]


def test_migrate_adds_only_the_missing_templates_with_the_shipped_html(frappe):
	settings_doc(frappe)
	WebsiteSettings(frappe)
	install.after_migrate()
	made = templates_made(frappe)
	assert len(made) == 48 and len({row["name"] for row in made}) == 48
	first = next(row for row in made if row["name"] == "Booking: confirmation (uk)")
	assert first["use_html"] == 1 and first["subject"] == TEXTS["uk"]["confirmation"][0]
	assert "{% for label, value, href in summary %}" in first["response_html"]
	frappe.inserted.clear()
	frappe.rows["Email Template"] = [Row({"name": row["name"]}) for row in made]
	install.after_migrate()
	assert templates_made(frappe) == []


# --- preview slots (the database glue; the logic is in test_preview_core) ----------------------------------------

DAY = date.today() + timedelta(days=10)
EVERY_DAY = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def world(frappe, assignment="Customer chooses", roles=("Booking Manager",), names=("anna",), capacity=1):
	frappe.roles[:] = list(roles)
	frappe.docs[("Booking Settings", "Booking Settings")] = Row(
		{"business_time_zone": "Europe/Kyiv", "buffers_may_overlap_time_off": 0}
	)
	schedule = Row(
		{
			"time_zone": "Europe/Kyiv",
			"weekly": [
				Row({"weekday": d, "from_time": "09:00:00", "to_time": "12:00:00"}) for d in EVERY_DAY
			],
			"overrides": [],
			"closed_days": [],
		}
	)
	frappe.docs[("Booking Availability Schedule", "Weekdays")] = schedule
	for name in names:
		frappe.values[("Booking Resource", name, "active")] = 1
		frappe.docs[("Booking Resource", name)] = Row(
			{
				"name": name,
				"schedule": "Weekdays",
				"capacity": capacity,
				"time_off": [],
				"calendar_connections": [Row({"connection": "ics1", "use_for_busy": 1})],
			}
		)
	frappe.docs[("Booking Offer", "consultation")] = Row(
		{
			"assignment": assignment,
			"duration_minutes": 30,
			"slot_step_minutes": 30,
			"buffer_before": 0,
			"buffer_after": 0,
			"min_notice_minutes": 0,
			"horizon_days": 0,
			"daily_limit": 0,
			"resources": [Row({"resource": name}) for name in names],
		}
	)


def test_preview_lists_the_slots_of_the_chosen_resource(frappe):
	world(frappe)
	result = glue.preview_slots("consultation", str(DAY), "anna", "America/New_York")
	assert (
		result["zone"] == "Europe/Kyiv"
		and result["date"] == str(DAY)
		and result["visitor_zone"] == "America/New_York"
	)
	assert [s["start"][11:] for s in result["slots"]] == [
		"09:00",
		"09:30",
		"10:00",
		"10:30",
		"11:00",
		"11:30",
	]
	assert result["slots"][0]["start_visitor"].endswith("02:00")


def test_preview_removes_booked_and_busy_time_and_ignores_expired_holds(frappe):
	world(frappe)
	start = datetime.combine(DAY, datetime.min.time())
	live = timedelta(hours=1)
	frappe.rows["Booking"] = [
		Row(
			{
				"name": "B1",
				"resource": "anna",
				"status": "Confirmed",
				"hold_expires_at": None,
				"start_utc": start + timedelta(hours=7),
				"end_utc": start + timedelta(hours=7, minutes=30),
				"blocked_start_utc": None,
				"blocked_end_utc": None,
			}
		),
		Row(
			{
				"name": "B2",
				"resource": "anna",
				"status": "Pending payment",
				"hold_expires_at": datetime(2020, 1, 1),
				"start_utc": start + timedelta(hours=8),
				"end_utc": start + timedelta(hours=8, minutes=30),
				"blocked_start_utc": None,
				"blocked_end_utc": None,
			}
		),
		Row(
			{
				"name": "B3",
				"resource": "boris",
				"status": "Pending payment",
				"hold_expires_at": datetime.now() + live,
				"start_utc": start + timedelta(hours=8, minutes=30),
				"end_utc": start + timedelta(hours=9),
				"blocked_start_utc": None,
				"blocked_end_utc": None,
			}
		),
	]
	frappe.rows["Booking Resource Row"] = [Row({"parent": "B3", "resource": "anna"})]
	frappe.rows["Booking Calendar Connection"] = [
		Row({"name": "ics1"})
	]  # the names `pluck` finds: an enabled connection
	frappe.rows["Booking Busy Interval"] = [
		Row({"start_utc": start + timedelta(hours=9), "end_utc": start + timedelta(hours=9, minutes=30)})
	]
	result = glue.preview_slots("consultation", str(DAY), "anna")
	# Kyiv is UTC+2 or +3: 07:00 UTC is 09:00/10:00 local; compare by the instants instead of the local text
	taken = {start + timedelta(hours=7), start + timedelta(hours=8, minutes=30), start + timedelta(hours=9)}
	offered = {datetime.fromisoformat(s["start_utc"]).replace(tzinfo=None) for s in result["slots"]}
	assert not offered & taken and start + timedelta(hours=8) in offered


def test_a_team_service_previews_every_resource_and_ignores_the_chosen_one(frappe):
	world(frappe, "Collective", names=("anna", "boris"))
	result = glue.preview_slots("consultation", str(DAY))
	assert result["slots"] and result["slots"][0]["resources"] == ["anna", "boris"]


def test_inactive_resources_are_left_out(frappe):
	world(frappe, "Round robin", names=("anna", "boris"))
	frappe.values[("Booking Resource", "boris", "active")] = 0
	result = glue.preview_slots("consultation", str(DAY))
	assert result["slots"][0]["resources"] == ["anna"]


def test_preview_refuses_wrong_input(frappe):
	world(frappe)
	for args in [
		("consultation", str(DAY), None),
		("consultation", str(DAY), "boris"),
		("consultation", str(DAY), "anna", "Foo/Bar"),
		("consultation", "2027-13-45", "anna"),
		("consultation", "9999-12-31", "anna"),
		("consultation", "0001-01-01", "anna"),
	]:
		with pytest.raises(frappe.ValidationError):
			glue.preview_slots(*args)
	frappe.docs[("Booking Settings", "Booking Settings")] = Row({"business_time_zone": None})
	with pytest.raises(frappe.ValidationError):
		glue.preview_slots("consultation", str(DAY), "anna")


@pytest.mark.parametrize("roles", [[], ["Booking Resource"], ["System Manager"]])
def test_only_a_booking_manager_may_preview(frappe, roles):
	world(frappe, roles=roles)
	with pytest.raises(frappe.PermissionError):
		glue.preview_slots("consultation", str(DAY), "anna")
