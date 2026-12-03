import importlib
import json

import strings

PLAN_DOCTYPES = {
	"Booking Settings",
	"Booking Translation",
	"Booking Specialist",
	"Booking Availability Schedule",
	"Booking Event Type",
	"Booking Question",
	"Booking Calendar Connection",
	"Booking Busy Interval",
	"Booking",
	"Booking Slot Cell",
	"Booking Data Request",
	"Booking Reminder Log",
	"Booking Specialist Row",
	"Booking Answer",
	"Booking Email Text",
}
CORE = {"Language", "User", "Contact", "Event", "Currency", "Integration Request"}  # present on every site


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


def test_links_point_at_our_doctypes_or_core_ones_never_at_optional_apps():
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
	booking = {f["fieldname"]: f for f in load()["Booking"]["fields"]}
	assert (
		booking["customer"]["fieldtype"] == "Dynamic Link"
		and booking["customer_doctype"]["default"] == "Customer"
	)


def test_the_settings_keep_the_public_pages_closed_and_confirm_by_email():
	fields = {f["fieldname"]: f for f in load()["Booking Settings"]["fields"]}
	assert load()["Booking Settings"]["issingle"] == 1
	assert fields["enabled"]["default"] == "0" and fields["confirm_by_email"]["default"] == "1"
	assert fields["languages_offered"]["options"] == "Booking Offered Language"
	assert fields["default_language"]["options"].split("\n") == ["uk", "ru", "en"]
	assert fields["email_texts"]["options"] == "Booking Email Text"
	for name in (
		"retention_months",
		"mail_body_retention_days",
		"max_mails_per_recipient_per_day",
		"create_lead",
	):
		assert name in fields


def test_event_type_assignment_and_booking_children():
	metas = load()
	assignment = {f["fieldname"]: f for f in metas["Booking Event Type"]["fields"]}["assignment"]
	assert assignment["options"].split("\n") == ["Customer chooses", "Round robin", "Collective"]
	booking = {f["fieldname"]: f for f in metas["Booking"]["fields"]}
	assert booking["specialist_rows"]["options"] == "Booking Specialist Row"
	assert {f["fieldname"] for f in metas["Booking Specialist Row"]["fields"]} == {
		"specialist",
		"seat",
		"event",
	}
	assert booking["customer"] and booking["lead"] and booking["contact"]["options"] == "Contact"


def test_permissions_guests_nothing_specialists_only_what_the_plan_gives():
	metas = load()
	for name, meta in metas.items():
		roles = {p["role"] for p in meta.get("permissions", [])}
		assert not roles & {"Guest", "All"}, name
		if not meta.get("istable"):
			assert "Booking Manager" in roles or name == "Booking Slot Cell", name
	cells = metas["Booking Slot Cell"]["permissions"]
	assert cells == [{"role": "System Manager", "read": 1}]
	for name in ("Booking", "Booking Specialist", "Booking Availability Schedule"):
		rows = [p for p in metas[name]["permissions"] if p["role"] == "Booking Specialist"]
		assert rows and not any(p.get("create") or p.get("delete") for p in rows), name
	for name in ("Booking Settings", "Booking Calendar Connection", "Booking Busy Interval"):
		assert "Booking Specialist" not in {p["role"] for p in metas[name]["permissions"]}, name


def test_a_specialist_cannot_edit_the_fields_that_decide_ownership():
	fields = {f["fieldname"]: f for f in load()["Booking Specialist"]["fields"]}
	for name in ("user", "schedule", "capacity", "active", "slug", "employee"):
		assert fields[name]["permlevel"] == 1, name
	levels = {p["role"]: p for p in load()["Booking Specialist"]["permissions"] if p.get("permlevel") == 1}
	assert set(levels) == {"Booking Manager", "System Manager", "Booking Specialist"}
	assert levels["Booking Specialist"] == {"role": "Booking Specialist", "permlevel": 1, "read": 1}


def test_the_manager_has_all_rights_on_the_main_doctypes():
	for name in ("Booking", "Booking Event Type", "Booking Specialist", "Booking Availability Schedule"):
		rows = load()[name]["permissions"]
		row = next(p for p in rows if p["role"] == "Booking Manager" and not p.get("permlevel"))
		assert all(row.get(right) for right in ("read", "write", "create", "delete")), name


def test_the_desk_lists_show_the_useful_columns_and_filters():
	metas = load()
	for name in ("Booking", "Booking Event Type", "Booking Specialist", "Booking Availability Schedule"):
		assert any(f.get("in_list_view") for f in metas[name]["fields"]), name
	booking = {f["fieldname"]: f for f in metas["Booking"]["fields"]}
	assert booking["status"].get("in_standard_filter") and booking["specialist"].get("in_standard_filter")
	assert booking["booker_email_hash"]["hidden"] == 1 and booking["token_hash"]["hidden"] == 1


def test_slugs_are_set_only_once_and_the_server_owned_booking_fields_are_manager_only():
	for name in ("Booking Specialist", "Booking Event Type"):
		fields = {f["fieldname"]: f for f in load()[name]["fields"]}
		assert fields["slug"]["set_only_once"] == 1 and fields["slug"]["unique"] == 1
	booking = load()["Booking"]
	fields = {f["fieldname"]: f for f in booking["fields"]}
	for name in ("status", "token_hash", "start_utc", "end_utc", "specialist", "public_id", "price_snapshot"):
		assert fields[name]["permlevel"] == 1, name
	assert not fields["staff_notes"].get("permlevel") and fields["notes"]["permlevel"] == 1
	level1 = {p["role"]: p for p in booking["permissions"] if p.get("permlevel") == 1}
	assert level1["Booking Specialist"] == {"role": "Booking Specialist", "permlevel": 1, "read": 1}
	assert level1["Booking Manager"]["write"] == 1
