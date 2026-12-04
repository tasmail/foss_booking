"""Working-hours templates with a scope: the pure resolver, the rules of "Applies to", the lookup with a stub, the
unique key, and that a site without rows or flags is untouched (Release 1)."""

import json
import types

import pytest
from strings import PACKAGE

from foss_booking import rules
from foss_booking.online_booking.doctype.booking_availability_schedule.booking_availability_schedule import (
	BookingAvailabilitySchedule,
)
from foss_booking.schedule import lookup
from foss_booking.schedule import resolve as pure

ROWS = [
	("Weekdays", "Product", "crane"),
	("Saturdays", "Item Group", "Cranes"),
	("Everything", "Item Group", "Machines"),
]


def pick(unit=None, resolvable=True, event="crane", rows=ROWS, chain=(), default=None):
	return pure.resolve(unit, resolvable, event, rows, list(chain), default)[:2]


# --- the resolver ---------------------------------------------------------------------------------------------------


def test_the_unit_link_beats_everything_and_only_rental_resources_are_resolved():
	assert pick(unit="Own", chain=["Cranes"], default="Def") == ("Own", "unit")
	assert pick(unit=None, resolvable=False, chain=["Cranes"], default="Def") == (
		None,
		"unit",
	)  # Release 1 as it is
	assert pick(unit="Own", resolvable=False) == ("Own", "unit")


def test_precedence_product_then_nearest_group_then_default_then_none():
	assert pick(chain=["Cranes", "Machines"], default="Def") == ("Weekdays", "product")
	assert pick(event="loader", chain=["Cranes", "Machines"], default="Def") == ("Saturdays", "group")
	assert pick(event="loader", chain=["Tower cranes", "Cranes", "Machines"]) == ("Saturdays", "group")
	assert pick(event="loader", chain=["Machines"]) == ("Everything", "group")
	assert pick(event="loader", chain=["Vehicles"], default="Def") == ("Def", "default")
	assert pick(event="loader", chain=[]) == (None, "none")


def test_the_nearest_ancestor_wins_and_the_group_that_matched_is_named():
	found = pure.resolve(None, True, "loader", ROWS, ["Tower cranes", "Cranes", "Machines"], None)
	assert found == ("Saturdays", "group", "Cranes")


def test_a_product_row_of_another_product_and_a_missing_group_row_are_ignored():
	assert pick(event="loader", rows=[("A", "Product", "crane")], chain=["Cranes"]) == (None, "none")
	assert pick(event="loader", rows=[("A", "Item Group", "Gone")], chain=["Cranes"], default="D") == (
		"D",
		"default",
	)


def test_the_group_walk_is_bounded_and_cannot_loop():
	assert pure.group_chain("A", {"A": "B", "B": "C", "C": None}.get) == ["A", "B", "C"]
	assert pure.group_chain("A", {"A": "B", "B": "A"}.get) == ["A", "B"]
	assert pure.group_chain(None, {}.get) == []
	long = pure.group_chain("g0", lambda name: f"g{int(name[1:]) + 1}")
	assert len(long) == pure.MAX_DEPTH


# --- the rules of Applies to ----------------------------------------------------------------------------------------


def refused(own, elsewhere=None, erpnext=True, flag=False, other=None):
	with pytest.raises(rules.RuleError) as caught:
		pure.check_scopes(own, elsewhere or {}, erpnext, flag, other)
	return caught.value


def test_the_same_product_or_group_twice_in_one_schedule_is_refused():
	assert refused([("Product", "crane"), ("Product", "crane")]).template == pure.MSG_TWICE
	pure.check_scopes(
		[("Product", "crane"), ("Item Group", "crane")], {}, True, False, None
	)  # not the same scope


def test_a_product_or_group_of_another_schedule_is_refused_naming_that_schedule():
	error = refused([("Product", "crane")], {("Product", "crane"): "Weekdays"})
	assert error.template == pure.MSG_OTHER and error.params["other"] == "Weekdays"
	assert refused([("Item Group", "Cranes")], {("Item Group", "Cranes"): "Sat"}).params["other"] == "Sat"


def test_a_parent_and_a_child_group_in_different_schedules_are_allowed():
	pure.check_scopes([("Item Group", "Tower cranes")], {("Item Group", "Cranes"): "Sat"}, True, False, None)


def test_item_groups_need_erpnext_and_one_default_only():
	assert refused([("Item Group", "Cranes")], erpnext=False).template == pure.MSG_NEEDS_ERPNEXT
	pure.check_scopes([("Product", "crane")], {}, False, False, None)  # a product needs no ERPNext
	error = refused([], flag=True, other="Main")
	assert error.template == pure.MSG_TWO_DEFAULTS and error.params["other"] == "Main"
	pure.check_scopes([], {}, True, True, None)
	pure.check_scopes([], {}, True, False, "Main")  # not the default itself: nothing to say


# --- the controller -------------------------------------------------------------------------------------------------


def schedule(frappe, monkeypatch, rows=(), default=False, others=(), other_default=None):
	calls = []
	monkeypatch.setattr(
		frappe, "get_all", lambda doctype, **kw: calls.append(doctype) or list(others), raising=False
	)
	monkeypatch.setattr(frappe.db, "get_value", lambda *a, **k: other_default, raising=False)
	doc = BookingAvailabilitySchedule(
		time_zone="UTC",
		weekly=[],
		overrides=[],
		applies_to=[types.SimpleNamespace(**row) for row in rows],
		default_for_all=default,
		name="Mine",
	)
	return doc, calls


def row(kind, target):
	return {
		"scope_type": kind,
		"product": target if kind == "Product" else None,
		"item_group": target if kind == "Item Group" else None,
		"target": None,
	}


def test_a_release_1_schedule_reads_nothing_about_scopes(frappe, monkeypatch):
	doc, calls = schedule(frappe, monkeypatch)
	doc.validate()
	assert calls == []  # no rows, no flag: byte-identical to before


def test_the_target_of_a_row_follows_its_type_and_a_row_needs_one(frappe, monkeypatch):
	frappe.apps = ["erpnext"]
	doc, _calls = schedule(frappe, monkeypatch, rows=[row("Product", "crane"), row("Item Group", "Cranes")])
	doc.validate()
	assert [r.target for r in doc.applies_to] == ["crane", "Cranes"]
	empty, _ = schedule(frappe, monkeypatch, rows=[row("Product", None)])
	with pytest.raises(frappe.ValidationError):
		empty.validate()


def test_the_controller_names_the_other_schedule(frappe, monkeypatch):
	others = [types.SimpleNamespace(parent="Weekdays", scope_type="Product", target="crane")]
	doc, _ = schedule(frappe, monkeypatch, rows=[row("Product", "crane")], others=others)
	with pytest.raises(frappe.ValidationError) as caught:
		doc.validate()
	assert "Weekdays" in str(caught.value)
	flagged, _ = schedule(frappe, monkeypatch, default=True, other_default="Main")
	with pytest.raises(frappe.ValidationError) as caught:
		flagged.validate()
	assert "Main" in str(caught.value)


def test_item_groups_without_erpnext_are_refused_at_save(frappe, monkeypatch):
	frappe.apps = []
	doc, _ = schedule(frappe, monkeypatch, rows=[row("Item Group", "Cranes")])
	with pytest.raises(frappe.ValidationError):
		doc.validate()


# --- the lookup (no site) -------------------------------------------------------------------------------------------


def unit(kind="Resource", schedule=None):
	return types.SimpleNamespace(kind=kind, schedule=schedule)


def event(mode="Rental", name="loader", item="L-1"):
	return types.SimpleNamespace(booking_mode=mode, name=name, item_doctype="Item", item=item)


def test_only_a_resource_of_a_rental_without_its_own_schedule_asks_the_database(frappe, monkeypatch):
	asked = []
	monkeypatch.setattr(frappe, "get_all", lambda *a, **k: asked.append(a) or [], raising=False)
	assert lookup.resolved(unit("Person"), event()) == (None, "unit", None)
	assert lookup.resolved(unit("Resource"), event("Appointment")) == (None, "unit", None)
	assert lookup.resolved(unit(schedule="Own"), event()) == ("Own", "unit", None)
	assert asked == []  # Release 1: not one extra query


def test_the_lookup_walks_the_item_group_chain_and_skips_it_without_erpnext(frappe, monkeypatch):
	rows = [types.SimpleNamespace(parent="Sat", scope_type="Item Group", target="Cranes")]
	monkeypatch.setattr(frappe, "get_all", lambda *a, **k: rows, raising=False)
	parents = {"Tower cranes": "Cranes", "Cranes": "Machines", "Machines": None}
	values = {("Item", "L-1", "item_group"): "Tower cranes"}
	monkeypatch.setattr(
		frappe.db,
		"get_value",
		lambda doctype, name, field=None: (
			(values.get((doctype, name, field)) if doctype == "Item" else parents.get(name))
			if not isinstance(name, dict)
			else "Main"
		),
		raising=False,
	)
	frappe.apps = ["erpnext"]
	assert lookup.resolved(unit(), event()) == ("Sat", "group", "Cranes")
	frappe.apps = []  # no ERPNext: the groups are not read, the default applies
	assert lookup.resolved(unit(), event()) == ("Main", "default", None)


# --- the unique key, the loader and the DocType -----------------------------------------------------------------------


def test_the_database_has_a_unique_key_on_the_scope_as_the_backstop_for_a_race():
	body = (PACKAGE / "booking_core/cells.py").read_text(encoding="utf-8")
	assert (
		'frappe.db.add_unique("Booking Schedule Scope", ["scope_type", "target"], constraint_name=SCOPE_UNIQUE)'
		in body
	)


def test_the_loader_and_the_preview_use_the_resolver():
	for path in ("booking_core/loader.py", "online_booking/preview.py"):
		assert "schedule_name(person, event)" in (PACKAGE / path).read_text(encoding="utf-8"), path


def test_the_schedule_has_the_scope_table_and_the_default_flag_for_managers_only():
	meta = json.loads(
		(
			PACKAGE
			/ "online_booking/doctype/booking_availability_schedule/booking_availability_schedule.json"
		).read_text()
	)
	fields = {f["fieldname"]: f for f in meta["fields"]}
	assert (
		fields["applies_to"]["options"] == "Booking Schedule Scope" and fields["applies_to"]["permlevel"] == 1
	)
	assert fields["default_for_all"]["default"] == "0" and fields["default_for_all"]["permlevel"] == 1
	assert {"role": "Booking Manager", "permlevel": 1, "read": 1, "write": 1} in meta["permissions"]
	child = json.loads(
		(PACKAGE / "online_booking/doctype/booking_schedule_scope/booking_schedule_scope.json").read_text()
	)
	assert child["istable"] == 1
	by_name = {f["fieldname"]: f for f in child["fields"]}
	assert by_name["scope_type"]["options"].split("\n") == ["Product", "Item Group"]
	assert (
		by_name["item_group_doctype"]["hidden"] == 1
		and by_name["item_group"]["options"] == "item_group_doctype"
	)


def test_the_event_type_form_shows_the_hours_in_effect_for_a_rental():
	js = (PACKAGE / "online_booking/doctype/booking_event_type/booking_event_type.js").read_text()
	assert "working_hours_in_effect" in js and "Working hours in effect" in js
	assert 'frm.doc.booking_mode !== "Rental"' in js


# --- translated words, the load report, the Desk line ---------------------------------------------------------------


def test_the_scope_word_of_a_message_is_translated(frappe):
	from foss_booking.utils import rule_errors

	frappe.translated.update(
		{
			"Product": "Товар",
			pure.MSG_TWICE: "{scope} {target} вказано двічі.",
		}
	)
	with pytest.raises(frappe.ValidationError) as caught, rule_errors():
		pure.check_scopes([("Product", "crane"), ("Product", "crane")], {}, True, False, None)
	assert str(caught.value) == "Товар crane вказано двічі."


def test_the_load_report_counts_a_rental_machine_by_the_template_it_uses():
	body = (PACKAGE / "online_booking/report/load_by_specialist/load_by_specialist.py").read_text()
	assert "person_schedule(person, zone, unit_schedule_name(person))" in body


def test_a_person_or_a_unit_with_its_own_schedule_costs_no_query_in_the_load_report(frappe, monkeypatch):
	asked = []
	monkeypatch.setattr(frappe, "get_all", lambda *a, **k: asked.append(a) or [], raising=False)
	assert lookup.unit_schedule_name(unit("Person", "Own")) == "Own"
	assert lookup.unit_schedule_name(unit("Person")) is None
	assert lookup.unit_schedule_name(unit("Resource", "Own")) == "Own"
	assert asked == []


def test_a_resource_without_a_schedule_takes_the_template_of_its_first_rental_service(frappe, monkeypatch):
	events = {"b-rental": event("Rental", "b-rental"), "a-appt": event("Appointment", "a-appt")}
	monkeypatch.setattr(frappe, "get_all", lambda *a, **k: ["b-rental", "a-appt"], raising=False)
	monkeypatch.setattr(frappe, "get_cached_doc", lambda doctype, name: events[name], raising=False)
	monkeypatch.setattr(lookup, "resolved", lambda person, ev: (f"template-of-{ev.name}", "product", None))
	person = unit("Resource")
	person.name = "crane"
	assert lookup.unit_schedule_name(person) == "template-of-b-rental"
	monkeypatch.setattr(frappe, "get_all", lambda *a, **k: ["a-appt"], raising=False)
	assert lookup.unit_schedule_name(person) is None  # no rental service: round the clock


def test_the_hours_line_shows_only_what_the_user_may_read_and_names_a_person_correctly(frappe, monkeypatch):
	from foss_booking.online_booking.doctype.booking_event_type import booking_event_type as module

	people = {
		"crane": types.SimpleNamespace(kind="Resource", title="Crane", name="crane", schedule=None),
		"anna": types.SimpleNamespace(kind="Person", title="Anna", name="anna", schedule="Office"),
		"secret": types.SimpleNamespace(kind="Resource", title="Secret", name="secret", schedule=None),
	}
	doc = types.SimpleNamespace(
		booking_mode="Rental", specialists=[types.SimpleNamespace(specialist=n) for n in people]
	)
	allowed = {("Booking Event Type", "ev"), ("Booking Specialist", "crane"), ("Booking Specialist", "anna")}
	denied_schedules = {"Template", "Office"}

	def has_permission(doctype, ptype, name=None, throw=False):
		ok = (doctype, name) in allowed or (
			doctype == "Booking Availability Schedule" and name not in denied_schedules
		)
		if throw and not ok:
			raise frappe.PermissionError(name)
		return ok

	monkeypatch.setattr(frappe, "has_permission", has_permission, raising=False)
	monkeypatch.setattr(
		frappe,
		"get_doc",
		lambda doctype, name: doc if doctype == "Booking Event Type" else people[name],
		raising=False,
	)
	monkeypatch.setattr(
		lookup,
		"resolved",
		lambda person, ev: (person.schedule or "Template", "unit" if person.schedule else "product", None),
	)
	lines = module.working_hours_in_effect("ev")
	assert [line["unit"] for line in lines] == ["Crane", "Anna"]  # the unit the user may not read is left out
	assert lines[0] == {
		"unit": "Crane",
		"schedule": None,
		"source": "product",
		"group": None,
	}  # schedule not readable
	assert lines[1]["source"] == "person"
	allowed.discard(("Booking Event Type", "ev"))
	with pytest.raises(frappe.PermissionError):
		module.working_hours_in_effect("ev")
