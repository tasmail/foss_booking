import importlib
import json

import strings

PLAN_DOCTYPES = {
	"Booking Settings",
	"Booking Translation",
	"Booking Resource",
	"Booking Availability Schedule",
	"Booking Offer",
	"Booking Question",
	"Booking Calendar Connection",
	"Booking Busy Interval",
	"Booking",
	"Booking Slot Cell",
	"Booking Data Request",
	"Booking Reminder Log",
	"Booking Resource Row",
	"Booking Answer",
}
CORE = {
	"Language",
	"User",
	"Contact",
	"Event",
	"Currency",
	"Integration Request",
	"Item",
	"Quotation",
	"Customer",
	"Sales Order",
	"Employee",
}  # Item, Quotation, Customer, Sales Order, Employee: ERPNext is required


def load():
	return {
		json.loads(p.read_text(encoding="utf-8"))["name"]: json.loads(p.read_text(encoding="utf-8"))
		for p in strings.doctype_files()
	}


def test_every_doctype_of_the_plan_is_there_with_a_controller():
	metas = load()
	assert PLAN_DOCTYPES <= set(metas)
	for name, meta in metas.items():
		folder = name.lower().replace(" ", "_")
		module = importlib.import_module(f"foss_booking.online_booking.doctype.{folder}.{folder}")
		assert getattr(module, name.replace(" ", "")), name
		assert meta["module"] == "Online Booking" and meta["field_order"] == [
			f["fieldname"] for f in meta["fields"]
		]


def test_links_point_at_our_doctypes_or_core_ones_or_the_item_of_erpnext():
	metas = load()
	for name, meta in metas.items():
		for field in meta["fields"]:
			if field["fieldtype"] in ("Link", "Table", "Table MultiSelect"):
				target = field["options"]
				assert target in metas or target in CORE, (name, field["fieldname"], target)
			if field["fieldtype"] in ("Table", "Table MultiSelect"):
				assert metas[field["options"]].get("istable") == 1, (name, field["fieldname"])


def test_optional_app_links_are_dynamic_links_with_a_hidden_select():
	for name, meta in load().items():
		by_name = {f["fieldname"]: f for f in meta["fields"]}
		for field in meta["fields"]:
			if field["fieldtype"] == "Dynamic Link":
				pointer = by_name[field["options"]]
				assert pointer["fieldtype"] == "Select" and pointer["hidden"] == 1, (name, field["fieldname"])
				assert pointer["options"] == pointer["default"]
	offer = {f["fieldname"]: f for f in load()["Booking Offer"]["fields"]}
	assert (
		offer["item"]["fieldtype"] == "Link"
		and offer["item"]["options"] == "Item"
		and offer["item"]["unique"] == 1
	)
	assert "item_doctype" not in offer
	booking = {f["fieldname"]: f for f in load()["Booking"]["fields"]}
	for name, target in (("customer", "Customer"), ("item", "Item"), ("employee", "Employee")):
		assert booking[name]["fieldtype"] == "Link" and booking[name]["options"] == target, name
		assert booking[name]["permlevel"] == 1 and booking[name]["search_index"] == 1, name
	assert booking["item"]["read_only"] == 1 and booking["employee"]["read_only"] == 1
	assert (booking["sales_order"]["fieldtype"], booking["sales_order"]["options"]) == ("Link", "Sales Order")
	assert "customer_doctype" not in booking and "sales_order_doctype" not in booking


def test_the_settings_keep_the_public_pages_closed_and_confirm_by_email():
	fields = {f["fieldname"]: f for f in load()["Booking Settings"]["fields"]}
	assert load()["Booking Settings"]["issingle"] == 1
	assert fields["enabled"]["default"] == "0" and fields["confirm_by_email"]["default"] == "1"
	assert fields["languages_offered"]["options"] == "Booking Offered Language"
	assert fields["default_language"]["options"].split("\n") == ["uk", "ru", "en"]
	assert "email_texts" not in fields  # the mail texts are Email Template records
	for name in (
		"retention_months",
		"mail_body_retention_days",
		"max_mails_per_recipient_per_day",
		"create_lead",
	):
		assert name in fields


def test_offer_assignment_and_booking_children():
	metas = load()
	assignment = {f["fieldname"]: f for f in metas["Booking Offer"]["fields"]}["assignment"]
	assert assignment["options"].split("\n") == ["Customer chooses", "Round robin", "Collective"]
	booking = {f["fieldname"]: f for f in metas["Booking"]["fields"]}
	assert booking["resource_rows"]["options"] == "Booking Resource Row"
	assert {f["fieldname"] for f in metas["Booking Resource Row"]["fields"]} == {
		"resource",
		"seat",
		"event",
	}
	assert booking["customer"] and booking["lead"] and booking["contact"]["options"] == "Contact"


def test_permissions_guests_nothing_resources_only_what_the_plan_gives():
	metas = load()
	for name, meta in metas.items():
		roles = {p["role"] for p in meta.get("permissions", [])}
		assert not roles & {"Guest", "All"}, name
		if not meta.get("istable"):
			assert "Booking Manager" in roles or name == "Booking Slot Cell", name
	cells = metas["Booking Slot Cell"]["permissions"]
	assert cells == [{"role": "System Manager", "read": 1}]
	for name in ("Booking", "Booking Resource", "Booking Availability Schedule"):
		rows = [p for p in metas[name]["permissions"] if p["role"] == "Booking Resource"]
		assert rows and not any(p.get("create") or p.get("delete") for p in rows), name
	for name in ("Booking Settings", "Booking Calendar Connection", "Booking Busy Interval"):
		assert "Booking Resource" not in {p["role"] for p in metas[name]["permissions"]}, name


def test_a_resource_cannot_edit_the_fields_that_decide_ownership():
	fields = {f["fieldname"]: f for f in load()["Booking Resource"]["fields"]}
	for name in ("user", "schedule", "capacity", "active", "slug", "employee"):
		assert fields[name]["permlevel"] == 1, name
	levels = {p["role"]: p for p in load()["Booking Resource"]["permissions"] if p.get("permlevel") == 1}
	assert set(levels) == {"Booking Manager", "System Manager", "Booking Resource"}
	assert levels["Booking Resource"] == {"role": "Booking Resource", "permlevel": 1, "read": 1}


def test_the_manager_has_all_rights_on_the_main_doctypes():
	for name in ("Booking", "Booking Offer", "Booking Resource", "Booking Availability Schedule"):
		rows = load()[name]["permissions"]
		row = next(p for p in rows if p["role"] == "Booking Manager" and not p.get("permlevel"))
		assert all(row.get(right) for right in ("read", "write", "create", "delete")), name


def test_the_desk_lists_show_the_useful_columns_and_filters():
	metas = load()
	for name in ("Booking", "Booking Offer", "Booking Resource", "Booking Availability Schedule"):
		assert any(f.get("in_list_view") for f in metas[name]["fields"]), name
	booking = {f["fieldname"]: f for f in metas["Booking"]["fields"]}
	assert booking["status"].get("in_standard_filter") and booking["resource"].get("in_standard_filter")
	assert booking["booker_email_hash"]["hidden"] == 1 and booking["token_hash"]["hidden"] == 1


def test_slugs_are_set_only_once_and_the_server_owned_booking_fields_are_manager_only():
	for name in ("Booking Resource", "Booking Offer"):
		fields = {f["fieldname"]: f for f in load()[name]["fields"]}
		assert fields["slug"]["set_only_once"] == 1 and fields["slug"]["unique"] == 1
	booking = load()["Booking"]
	fields = {f["fieldname"]: f for f in booking["fields"]}
	for name in ("status", "token_hash", "start_utc", "end_utc", "resource", "public_id", "price_snapshot"):
		assert fields[name]["permlevel"] == 1, name
	assert not fields["staff_notes"].get("permlevel") and fields["notes"]["permlevel"] == 1
	level1 = {p["role"]: p for p in booking["permissions"] if p.get("permlevel") == 1}
	assert level1["Booking Resource"] == {"role": "Booking Resource", "permlevel": 1, "read": 1}
	assert level1["Booking Manager"]["write"] == 1


SERVICE_TABLES = {
	"Booking Slot Cell",
	"Booking Busy Interval",
	"Booking Reminder Log",
	"Booking Data Request",
}


def test_the_frappe_16_sidebar_lists_every_working_doctype_and_report_but_no_service_table():
	"""Frappe 16 builds the menu of a module from all its doctypes; our own file leaves the service tables to
	the search, where they stay."""
	root = strings.doctype_files()[0].parents[2]
	sidebar = json.loads(
		(root / "sidebar" / "online_booking" / "online_booking.json").read_text(encoding="utf-8")
	)
	assert (sidebar["app"], sidebar["module"], sidebar["standard"]) == ("foss_booking", "Online Booking", 1)
	links = {(i["link_type"], i["link_to"]) for i in sidebar["items"] if i["type"] == "Link"}
	working = {n for n, meta in load().items() if not meta.get("istable") and n != "Booking Translation"}
	assert {to for kind, to in links if kind == "DocType"} == working - SERVICE_TABLES
	reports = {json.loads(p.read_text(encoding="utf-8"))["name"] for p in (root / "report").glob("*/*.json")}
	assert {to for kind, to in links if kind == "Report"} == reports
	assert ("Workspace", "Online Booking") in links
