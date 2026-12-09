"""PR4 (no site): the bookings in the Connections of Item, Employee, Customer, Booking Resource and Booking Offer, the
real `item` and `employee` of a Booking, the Calendar view in the system zone, the Rental tab of an Item and the rule
"a rental offer needs a non-stock Item"."""

import importlib
import json
import sys
import types
from datetime import datetime

import pytest
from helpers import Row
from strings import PACKAGE

from foss_booking import item_rental, visibility
from foss_booking.engine import rental
from foss_booking.engine.rental import RentalError
from foss_booking.online_booking.doctype.booking.booking import Booking
from foss_booking.online_booking.doctype.booking_offer.booking_offer import BookingOffer


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


# --- Connections -----------------------------------------------------------------------------------------------------


def test_every_form_gets_one_online_booking_group_counted_by_its_own_booking_field():
	hooks = importlib.import_module("foss_booking.hooks")
	for doctype, fieldname in visibility.BOOKING_FIELD.items():
		path = hooks.override_doctype_dashboards[doctype]
		module, function = path.rsplit(".", 1)
		hook = getattr(importlib.import_module(module), function)
		data = hook({})
		assert data["fieldname"] == fieldname and "non_standard_fieldnames" not in data, doctype
		assert data["transactions"] == [{"label": "Online booking", "items": ["Booking"]}]
		assert hook(data)["transactions"] == data["transactions"]  # a second call adds nothing
	booking = {
		f["fieldname"]: f for f in json.loads(read("online_booking/doctype/booking/booking.json"))["fields"]
	}
	for doctype, fieldname in visibility.BOOKING_FIELD.items():
		assert booking[fieldname]["fieldtype"] == "Link" and booking[fieldname]["options"] == doctype


def test_erpnext_dashboards_keep_their_own_fieldname_and_count_the_booking_by_its_field():
	item = {
		"fieldname": "item_code",
		"non_standard_fieldnames": {"Work Order": "production_item"},
		"transactions": [],
	}
	visibility.item_dashboard(item)
	assert item["fieldname"] == "item_code"
	assert item["non_standard_fieldnames"] == {"Work Order": "production_item", "Booking": "item"}
	customer = visibility.customer_dashboard(
		{"fieldname": "customer", "transactions": [{"label": "x", "items": []}]}
	)
	assert customer["fieldname"] == "customer" and "non_standard_fieldnames" not in customer
	assert customer["transactions"][-1]["items"] == ["Booking"] and len(customer["transactions"]) == 2


# --- Booking: item and employee ----------------------------------------------------------------------------------------


def booking_with(frappe, monkeypatch, values, **fields):
	monkeypatch.setattr(
		frappe.db, "get_value", lambda doctype, name, field: values.get((doctype, name, field))
	)
	return Booking(**fields)


def test_a_booking_takes_the_item_of_its_offer_and_the_employee_of_its_resource(frappe, monkeypatch):
	doc = booking_with(
		frappe,
		monkeypatch,
		{
			("Booking Offer", "crane", "item"): "CRANE-25",
			("Booking Resource", "unit-1", "employee"): "HR-EMP-1",
		},
		offer="crane",
		resource="unit-1",
		item="OLD",
		employee="OLD",
	)
	doc.fill_links()
	assert doc.item == "CRANE-25" and doc.employee == "HR-EMP-1"


def test_no_item_or_employee_leaves_the_fields_empty_not_blank(frappe, monkeypatch):
	doc = booking_with(
		frappe, monkeypatch, {("Booking Offer", "talk", "item"): ""}, offer="talk", resource="anna", item="X"
	)
	doc.fill_links()
	assert doc.item is None and doc.employee is None
	none = booking_with(frappe, monkeypatch, {})
	none.fill_links()
	assert none.item is None and none.employee is None


def test_validate_fills_the_links_before_the_rules():
	source = read("online_booking/doctype/booking/booking.py")
	body = source[source.index("def validate(self):") :]
	assert body.index("self.fill_links()") < body.index("check_booking_times(")


def test_the_backfill_fills_only_empty_values_from_the_offer_and_the_resource():
	from foss_booking.patches import backfill_booking_item_employee as patch

	assert "set b.item = o.item" in patch.ITEM and "ifnull(b.item, '') = ''" in patch.ITEM
	assert "set b.employee = r.employee" in patch.EMPLOYEE and "ifnull(b.employee, '') = ''" in patch.EMPLOYEE
	# each field depends on its own source only: the Item does not need an Employee, nor the reverse
	assert "Booking Resource" not in patch.ITEM and "employee" not in patch.ITEM
	assert "Booking Offer" not in patch.EMPLOYEE and "item" not in patch.EMPLOYEE
	assert (
		"foss_booking.patches.backfill_booking_item_employee"
		in read("patches.txt").split("[post_model_sync]")[1]
	)


# --- Calendar ----------------------------------------------------------------------------------------------------------


def test_utc_and_wall_times_of_a_zone_round_trip():
	utc = datetime(2027, 1, 15, 15, 0)
	assert visibility.utc_to_zone(utc, "America/New_York") == datetime(2027, 1, 15, 10, 0)
	assert visibility.utc_to_zone(utc, "Europe/Kyiv") == datetime(2027, 1, 15, 17, 0)
	assert visibility.zone_to_utc(datetime(2027, 7, 1, 12, 0), "Europe/Kyiv") == datetime(2027, 7, 1, 9, 0)
	assert visibility.zone_to_utc(visibility.utc_to_zone(utc, "Asia/Tokyo"), "Asia/Tokyo") == utc


def test_a_calendar_event_has_local_times_a_title_and_cannot_be_dragged():
	row = Row(
		name="BKG-1",
		start_utc=datetime(2027, 1, 15, 15, 0),
		end_utc=datetime(2027, 1, 15, 17, 30),
		status="Confirmed",
		resource="crane-1",
		resource_title="Crane 25 t",
		customer="Acme",
		booker_name="Anna",
	)
	event = visibility.calendar_event(row, "America/New_York")
	assert event["start"] == "2027-01-15 10:00:00" and event["end"] == "2027-01-15 12:30:00"
	assert event["title"] == "Crane 25 t: Acme" and event["color"] == "green" and event["docstatus"] == 1
	row["customer"] = None
	assert visibility.calendar_event(row, "UTC")["title"] == "Crane 25 t: Anna"
	row.update(resource_title=None, booker_name=None, status="Odd")
	assert visibility.calendar_event(row, "UTC")["title"] == "crane-1"
	assert visibility.calendar_event(row, "UTC")["color"] == "blue"


def test_get_events_reads_through_get_list_in_utc_and_answers_in_the_system_zone(frappe, monkeypatch):
	asked = {}

	def get_list(doctype, **kwargs):
		asked.update(doctype=doctype, **kwargs)
		return [
			Row(
				name="BKG-1",
				start_utc=datetime(2027, 1, 15, 15, 0),
				end_utc=datetime(2027, 1, 15, 16, 0),
				status="Pending confirmation",
				resource="r",
				customer="CUST-0001",
				booker_name="Bo",
			),
			Row(
				name="BKG-2",
				start_utc=datetime(2027, 1, 15, 17, 0),
				end_utc=datetime(2027, 1, 15, 18, 0),
				status="Confirmed",
				resource="r",
				booker_name="Al",
			),
		]

	def get_all(doctype, filters=None, fields=None, as_list=False):
		asked.setdefault("titles", []).append((doctype, sorted(filters["name"][1]), fields))
		return {"Booking Resource": [("r", "Unit")], "Customer": [("CUST-0001", "Acme Ltd")]}[doctype]

	monkeypatch.setattr(frappe, "get_list", get_list, raising=False)
	monkeypatch.setattr(frappe, "get_all", get_all)
	monkeypatch.setattr(
		frappe,
		"utils",
		types.SimpleNamespace(
			get_system_timezone=lambda: "America/New_York", get_datetime=datetime.fromisoformat
		),
		raising=False,
	)
	events = visibility.get_events(
		"2027-01-15 00:00:00", "2027-01-16 00:00:00", filters='[["Booking", "status", "=", "x"]]', doctype="x"
	)
	assert asked["doctype"] == "Booking"  # get_list: the user's permissions and user permissions apply
	assert asked["filters"] == [
		["Booking", "status", "=", "x"],
		["start_utc", "<", datetime(2027, 1, 16, 5, 0)],
		["end_utc", ">", datetime(2027, 1, 15, 5, 0)],
	]
	assert asked["order_by"] == "start_utc asc" and asked["limit_page_length"] == 0
	assert asked["titles"] == [
		("Booking Resource", ["r"], ["name", "title"]),
		("Customer", ["CUST-0001"], ["name", "customer_name"]),
	]
	assert events[0]["start"] == "2027-01-15 10:00:00" and events[0]["title"] == "Unit: Acme Ltd"
	assert events[1]["title"] == "Unit: Al"
	asked.clear()
	monkeypatch.setattr(frappe, "get_list", lambda doctype, **kwargs: [], raising=False)
	assert visibility.get_events("2027-01-15 00:00:00", "2027-01-16 00:00:00") == []
	assert "titles" not in asked  # nothing to look up


def test_the_calendar_view_reads_the_server_events_not_the_utc_fields():
	js = read("online_booking/doctype/booking/booking_calendar.js")
	assert 'get_events_method: "foss_booking.visibility.get_events"' in js
	assert "start_utc" not in js and "end_utc" not in js
	for name in ("resource", "offer", "item"):
		assert f'fieldname: "{name}"' in js
	booking = {
		f["fieldname"]: f for f in json.loads(read("online_booking/doctype/booking/booking.json"))["fields"]
	}
	assert all(booking[name].get("in_standard_filter") for name in ("status", "resource", "offer", "item"))


# --- the rental offer needs a non-stock Item -----------------------------------------------------------------------------


def offer(**values):
	doc = BookingOffer(**{"booking_mode": "Rental", "name": "crane", "item": "CRANE-25", **values})
	doc.meta = types.SimpleNamespace(get_label=lambda name: name)
	return doc


def test_a_rental_offer_without_an_item_is_refused(frappe, monkeypatch):
	monkeypatch.setattr(frappe.db, "get_value", lambda *args, **kwargs: 0)
	with pytest.raises(RentalError) as caught:
		offer(item=None).check_rental_item()
	assert caught.value.code == "item_required" and caught.value.template == rental.MSG_ITEM_REQUIRED
	offer().check_rental_item()


def test_a_rental_offer_on_a_stock_item_is_refused(frappe, monkeypatch):
	monkeypatch.setattr(frappe.db, "get_value", lambda doctype, name, field: 1)
	with pytest.raises(RentalError) as caught:
		offer().check_rental_item()
	assert caught.value.code == "item_stock" and caught.value.params == {"item": "CRANE-25"}


def test_only_a_rental_is_checked_for_its_item():
	source = read("online_booking/doctype/booking_offer/booking_offer.py")
	body = source[source.index("def validate(self):") :]
	block = body[body.index('if self.booking_mode == "Rental":') :]
	assert (
		block.index("self.check_rental_item()")
		< block.index("self.check_rental()")
		< block.index("check_limits(")
	)


# --- the Rental tab and the time unit ------------------------------------------------------------------------------------


class _Db:
	def __init__(self, existing, language="uk"):
		self.existing = existing
		self.language = language

	def get_single_value(self, doctype, field):
		return self.language

	def exists(self, doctype, name=None):
		return (doctype, name) in self.existing


@pytest.mark.parametrize("language", ["uk", "ru", "en", "en-US", None])
def test_the_time_unit_is_the_stock_hour_whatever_the_site_language(frappe, monkeypatch, language):
	assert not hasattr(item_rental, "TIME_UOMS") and not hasattr(item_rental, "time_uom_name")
	monkeypatch.setattr(frappe, "db", _Db({("UOM", "Hour")}, language))
	made = []
	monkeypatch.setattr(frappe, "get_doc", made.append)
	assert item_rental.ensure_time_uom() == "Hour" and made == []


def test_the_hour_is_made_once_only_when_the_site_lacks_it(frappe, monkeypatch):
	db = _Db(set())
	monkeypatch.setattr(frappe, "db", db)
	made = []

	class Doc:
		def __init__(self, values):
			self.values = values

		def insert(self, ignore_permissions=False):
			made.append(self.values)
			db.existing.add(("UOM", self.values["uom_name"]))

	monkeypatch.setattr(frappe, "get_doc", Doc)
	assert item_rental.ensure_time_uom() == "Hour"
	assert made == [{"doctype": "UOM", "uom_name": "Hour", "must_be_whole_number": 0, "enabled": 1}]
	assert item_rental.ensure_time_uom() == "Hour" and len(made) == 1  # nothing twice


def test_ensure_setup_makes_the_hour_after_the_tab_fields(monkeypatch):
	calls = []
	custom_field = types.ModuleType("frappe.custom.doctype.custom_field.custom_field")
	custom_field.create_custom_fields = lambda *a, **k: calls.append("fields")
	monkeypatch.setitem(sys.modules, "frappe.custom.doctype.custom_field.custom_field", custom_field)
	monkeypatch.setattr(item_rental, "ensure_time_uom", lambda: calls.append("unit"))
	item_rental.ensure_setup()
	assert calls == ["fields", "unit"]


def test_an_earlier_language_unit_is_left_alone(frappe, monkeypatch):
	# a site that has the unit of an earlier version next to the Hour: nothing is made, renamed or removed
	monkeypatch.setattr(frappe, "db", _Db({("UOM", "Година"), ("UOM", "Hour")}))
	made = []
	monkeypatch.setattr(frappe, "get_doc", made.append)
	assert item_rental.ensure_time_uom() == "Hour" and made == []


def test_the_rental_tab_is_a_tab_with_one_html_field_of_the_module():
	fields = item_rental.ITEM_FIELDS["Item"]
	assert [f["fieldtype"] for f in fields] == ["Tab Break", "HTML"]
	assert fields[0]["label"] == "Rental" and fields[1]["insert_after"] == fields[0]["fieldname"]
	assert all(f["module"] == "Online Booking" for f in fields)  # removed with the app
	hooks = importlib.import_module("foss_booking.hooks")
	assert "foss_booking.item_rental.ensure_setup" in hooks.after_install
	assert "foss_booking.item_rental.ensure_setup" in hooks.after_migrate
	assert hooks.doctype_js["Item"] == "public/js/item.js"


def test_the_item_script_shows_the_offer_or_the_button_and_no_booking_list():
	js = read("public/js/item.js")
	assert "foss_booking.item_rental.offer_of_item" in js and "foss_booking.item_rental.make_rentable" in js
	assert 'frm.get_field("booking_offer_html")' in js
	assert "frappe.utils.escape_html" not in js and ".html(" not in js  # text only, no markup from data
	assert "Booking List" not in js and "frappe.db.get_list" not in js


def test_a_free_slug_adds_a_number_when_taken(frappe, monkeypatch):
	taken = {"crane-25", "crane-25-2"}
	monkeypatch.setattr(
		frappe.db,
		"exists",
		lambda doctype, name: name in taken if isinstance(name, str) else name["slug"] in taken,
	)
	assert item_rental._free_slug("Booking Resource", "Crane 25") == "crane-25-3"
	assert item_rental._free_slug("Booking Offer", "Кран") == "kran"
	assert item_rental._free_slug("Booking Offer", "!!!") == "rental"


class Doc(Row):
	"""A document stand-in whose attributes are its values (so a change made by the code is seen in the dict)."""

	__setattr__ = dict.__setitem__


class _Site:
	"""A small stand-in of the site for `make_rentable`: an Item, the offers by Item, stock rows, prices, inserts."""

	def __init__(self, item, offers=None, stock=False, price=False):
		self.item, self.offers, self.stock, self.price = item, offers or {}, stock, price
		self.inserted, self.saved, self.permissions = [], [], []

	def get_value(self, doctype, filters, field, as_dict=False):
		name = self.offers.get(filters["item"])
		if as_dict:
			return Row(name=name, title=f"Title {name}") if name else None
		return name

	def exists(self, doctype, name=None):
		if doctype == "Stock Ledger Entry":
			return self.stock
		if doctype == "Item Price":
			return self.price
		return False

	def get_single_value(self, doctype, field):
		return "uk"


def site_for(frappe, monkeypatch, site, readable=True):
	monkeypatch.setattr(frappe, "db", site)
	monkeypatch.setattr(item_rental, "ensure_time_uom", lambda: "Hour")

	def has_permission(doctype, ptype="read", doc=None, throw=False):
		site.permissions.append((doctype, ptype, doc, throw))
		return readable

	def get_doc(arg, name=None):
		if arg == "Item":
			return site.item
		doc = Row(arg)
		doc.insert = lambda: site.inserted.append(doc) or Row(name=doc["slug"])
		return doc

	object.__setattr__(site.item, "save", lambda: site.saved.append(dict(site.item)))
	monkeypatch.setattr(frappe, "has_permission", has_permission, raising=False)
	monkeypatch.setattr(frappe, "get_doc", get_doc)


def test_make_rentable_makes_one_machine_and_a_rental_offer_with_the_defaults(frappe, monkeypatch):
	item = Doc(
		name="CRANE-25", item_name="Crane 25 t", is_stock_item=1, stock_uom="Nos", uoms=[Row(uom="Nos")]
	)
	site = _Site(item)
	site_for(frappe, monkeypatch, site)
	assert item_rental.make_rentable("CRANE-25") == "crane-25-t"
	assert ("Item", "read", "CRANE-25", True) in site.permissions
	assert ("Booking Offer", "create", None, True) in site.permissions
	assert site.saved == [{**item, "is_stock_item": 0, "stock_uom": "Hour"}]
	unit, offer = site.inserted
	assert unit["doctype"] == "Booking Resource" and unit["kind"] == "Resource" and unit["capacity"] == 1
	assert unit["title"] == "Crane 25 t" and not unit.get("schedule")  # the default-for-all hours apply
	assert offer["doctype"] == "Booking Offer" and offer["booking_mode"] == "Rental"
	assert offer["rental_min_hours"] == 1 and offer["item"] == "CRANE-25" and offer["is_published"] == 1
	assert offer["resources"] == [{"resource": "crane-25-t"}]


def test_make_rentable_keeps_the_unit_of_an_item_that_has_prices_or_conversions(frappe, monkeypatch):
	item = Doc(name="HALL", item_name="Hall", is_stock_item=1, stock_uom="Nos", uoms=[Row(uom="Nos")])
	site = _Site(item, price=True)
	site_for(frappe, monkeypatch, site)
	item_rental.make_rentable("HALL")
	assert site.saved[0]["is_stock_item"] == 0 and site.saved[0]["stock_uom"] == "Nos"
	plain = Doc(name="VAN", item_name="Van", is_stock_item=0, stock_uom="Hour", uoms=[])
	site = _Site(plain)
	site_for(frappe, monkeypatch, site)
	item_rental.make_rentable("VAN")
	assert site.saved == [] and len(site.inserted) == 2  # nothing to change on the Item
	old = Doc(name="OLD", item_name="Old", is_stock_item=0, stock_uom="Година", uoms=[Row(uom="Година")])
	site = _Site(old, price=True)
	site_for(frappe, monkeypatch, site)
	item_rental.make_rentable("OLD")
	assert site.saved == [] and len(site.inserted) == 2  # an Item with a price keeps its earlier unit


def test_make_rentable_refuses_a_second_offer_and_an_item_with_stock(frappe, monkeypatch):
	item = Doc(name="CRANE-25", item_name="Crane", is_stock_item=0, stock_uom="Hour", uoms=[])
	site = _Site(item, offers={"CRANE-25": "crane"})
	site_for(frappe, monkeypatch, site)
	with pytest.raises(frappe.ValidationError) as caught:
		item_rental.make_rentable("CRANE-25")
	assert "already has the booking offer crane" in str(caught.value) and site.inserted == []
	stocked = Doc(name="DRILL", item_name="Drill", is_stock_item=1, stock_uom="Nos", uoms=[])
	site = _Site(stocked, stock=True)
	site_for(frappe, monkeypatch, site)
	with pytest.raises(frappe.ValidationError) as caught:
		item_rental.make_rentable("DRILL")
	assert "has stock transactions" in str(caught.value) and site.inserted == [] and site.saved == []


def test_the_tab_answer_hides_an_offer_the_user_may_not_read(frappe, monkeypatch):
	site = _Site(Doc(name="CRANE-25"), offers={"CRANE-25": "crane"})
	site_for(frappe, monkeypatch, site)
	assert item_rental.offer_of_item("CRANE-25") == {
		"offer": {"name": "crane", "title": "Title crane"},
		"used": True,
		"can_make": True,
	}
	site_for(frappe, monkeypatch, site, readable=False)
	answer = item_rental.offer_of_item("CRANE-25")
	assert answer["offer"] is None and answer["used"] is True and answer["can_make"] is False
	assert item_rental.offer_of_item("OTHER")["used"] is False


def test_the_backfill_runs_both_updates(frappe, monkeypatch):
	from foss_booking.patches import backfill_booking_item_employee as patch

	ran = []
	monkeypatch.setattr(frappe.db, "sql", ran.append, raising=False)
	patch.execute()
	assert ran == [patch.ITEM, patch.EMPLOYEE]
