"""PR4 on a real site: vc the Connections counts of Item, Employee, Customer, Booking Resource and Booking Offer, vb the
backfill of `item` and `employee` on bookings made before the fields existed, vr the Rental tab of an Item ("Make
rentable", the refused second offer, the rule "a rental offer needs a non-stock Item", the time unit of the site
language), vk the Booking Calendar events in a system zone that is not UTC. Run through `run_all.py --only vc,vb,vr,vk`.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import frappe
from common import PREFIX, RENTAL_ITEM, booker, insert, local_slot, rental_item

R = None
N = None
MADE = {}


def bind(report, names):
	global R, N
	R, N = report, names


def _company():
	return frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")


def _fixtures():
	"""Once per run: an Employee, a Customer, a person with that Employee, an appointment offer with an Item, and two
	bookings (one for the Customer)."""
	if MADE:
		return MADE
	from foss_booking.booking_core import service

	employee = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": f"{PREFIX} Vis",
			"gender": frappe.db.get_value("Gender", {}, "name"),
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2020-01-01",
			"company": _company(),
			"status": "Active",
		}
	).insert(ignore_permissions=True)
	customer = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": f"{PREFIX} Vis Customer",
			"customer_type": "Company",
			"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
		}
	).insert(ignore_permissions=True)
	unit = insert(
		"Booking Resource",
		title=f"{PREFIX} vis unit",
		schedule=N["week"],
		capacity=1,
		employee_doctype="Employee",
		employee=employee.name,
	)
	offer = insert(
		"Booking Offer",
		title=f"{PREFIX} vis service",
		is_published=1,
		duration_minutes=30,
		slot_step_minutes=30,
		min_notice_minutes=0,
		horizon_days=200,
		item=rental_item(f"{PREFIX} vis service"),
		resources=[{"resource": unit.name}],
	)
	frappe.db.commit()
	names = [
		service.book(offer.name, local_slot(20, hour), booker(f"vis{hour}"), resource=unit.name)["name"]
		for hour in (10, 11)
	]
	frappe.db.set_value("Booking", names[0], "customer", customer.name)
	frappe.db.commit()
	MADE.update(
		employee=employee.name,
		customer=customer.name,
		unit=unit.name,
		offer=offer.name,
		item=offer.item,
		bookings=names,
	)
	return MADE


def _boris_booking():
	"""Once per run: a booking of an offer with an Item on Boris, a resource without an Employee, on the same day as
	the bookings of the fixtures (the calendar scenario needs a booking of another resource)."""
	if MADE.get("boris"):
		return MADE["boris"]
	from foss_booking.booking_core import service

	offer = insert(
		"Booking Offer",
		title=f"{PREFIX} vis boris",
		is_published=1,
		duration_minutes=30,
		slot_step_minutes=30,
		min_notice_minutes=0,
		horizon_days=200,
		item=rental_item(f"{PREFIX} vis boris"),
		resources=[{"resource": N["boris"]}],
	)
	frappe.db.commit()
	MADE["boris"] = service.book(offer.name, local_slot(20, 13), booker("visboris"), resource=N["boris"])[
		"name"
	]
	MADE["boris_item"] = offer.item
	frappe.db.commit()
	return MADE["boris"]


def _bookings_in_connections(doctype, name):
	from frappe.desk.notifications import get_open_count

	try:
		found = get_open_count(doctype, name)["count"]["external_links_found"]
	finally:
		# `get_open_count` limits every statement of the session to 1 s (as for a web request): lift it, or the
		# slow cleanup queries of the scenarios that run after this one in the same process are cut off
		frappe.db.set_execution_timeout(0)
	return next((row["count"] for row in found if row["doctype"] == "Booking"), None)


def _group_of(doctype):
	data = frappe.get_meta(doctype).get_dashboard_data()
	return [g["label"] for g in data.transactions if "Booking" in g.get("items", [])]


def scenario_vc():
	made = _fixtures()
	first = frappe.get_doc("Booking", made["bookings"][0])
	R.check(
		"vc a new booking takes the Item of its offer and the Employee of its resource",
		first.item == made["item"] and first.employee == made["employee"],
		(first.item, first.employee),
	)
	expected = {
		"Item": (made["item"], 2),
		"Employee": (made["employee"], 2),
		"Customer": (made["customer"], 1),
		"Booking Resource": (made["unit"], 2),
		"Booking Offer": (made["offer"], 2),
	}
	for doctype, (name, number) in expected.items():
		counted = _bookings_in_connections(doctype, name)
		R.check(
			f"vc the Connections of {doctype} count its bookings in the group Online booking",
			counted == number and _group_of(doctype) == ["Online booking"],
			(counted, _group_of(doctype)),
		)
	R.check(
		"vc another Item counts none",
		_bookings_in_connections("Item", rental_item(f"{PREFIX} vis other")) == 0,
	)


def scenario_vb():
	from foss_booking.patches import backfill_booking_item_employee as patch

	made = _fixtures()
	names = made["bookings"]
	plain = insert(
		"Booking Offer",
		title=f"{PREFIX} vis no item",
		is_published=1,
		duration_minutes=30,
		slot_step_minutes=30,
		min_notice_minutes=0,
		horizon_days=200,
		resources=[{"resource": N["boris"]}],
	)
	frappe.db.commit()
	from foss_booking.booking_core import service

	other = service.book(plain.name, local_slot(20, 12), booker("visplain"), resource=N["boris"])["name"]
	boris = _boris_booking()
	# as made before the fields existed
	frappe.db.sql(
		"update `tabBooking` set item = null, employee = null where name in %s", ((*names, other, boris),)
	)
	frappe.db.commit()
	R.check(
		"vb before the patch the old bookings are not in the Connections",
		_bookings_in_connections("Item", made["item"]) == 0
		and _bookings_in_connections("Employee", made["employee"]) == 0,
	)
	patch.execute()
	patch.execute()  # safe to run again
	frappe.db.commit()
	rows = {
		r.name: r
		for r in frappe.get_all("Booking", filters={"name": ["in", [*names, other, boris]]}, fields=["*"])
	}
	R.check(
		"vb the patch fills item and employee from the offer and the resource",
		all(rows[n].item == made["item"] and rows[n].employee == made["employee"] for n in names),
		[(rows[n].item, rows[n].employee) for n in names],
	)
	R.check(
		"vb an offer without an Item and a resource without an Employee leave the fields empty",
		not rows[other].item and not rows[other].employee,
		(rows[other].item, rows[other].employee),
	)
	R.check(
		"vb an offer with an Item on a resource without an Employee: item filled, employee empty",
		rows[boris].item == MADE["boris_item"] and not rows[boris].employee,
		(rows[boris].item, rows[boris].employee),
	)
	R.check(
		"vb after the patch the Connections count the old bookings",
		_bookings_in_connections("Item", made["item"]) == 2
		and _bookings_in_connections("Employee", made["employee"]) == 2,
	)


def _refused(function):
	try:
		function()
	except frappe.ValidationError as error:
		frappe.db.rollback()
		return str(error)
	return None


def scenario_vr():
	from foss_booking import item_rental

	fields = frappe.get_all(
		"Custom Field", filters={"dt": "Item", "module": "Online Booking"}, fields=["fieldname", "fieldtype"]
	)
	R.check(
		"vr the Item form has the Rental tab with one HTML field, made by migrate",
		{(f.fieldname, f.fieldtype) for f in fields}
		== {("booking_tab", "Tab Break"), ("booking_offer_html", "HTML")},
		fields,
	)
	language = frappe.db.get_single_value("System Settings", "language")
	had = frappe.db.exists("UOM", "Година")
	try:
		frappe.db.set_single_value("System Settings", "language", "uk")
		name = item_rental.ensure_time_uom()
		item_rental.ensure_time_uom()
		R.check(
			"vr a uk site gets the UOM Година (fractions allowed), one hour, made once",
			name == "Година"
			and frappe.db.get_value("UOM", name, "must_be_whole_number") == 0
			and frappe.db.count("UOM Conversion Factor", {"from_uom": name, "to_uom": "Hour", "value": 1})
			== 1,
		)
	finally:
		frappe.db.set_single_value("System Settings", "language", language)
		if not had:
			frappe.db.delete("UOM Conversion Factor", {"from_uom": "Година"})
			frappe.delete_doc("UOM", "Година", force=True, ignore_permissions=True)
		frappe.db.commit()
	expected_uom = item_rental.time_uom_name(language)

	code = f"{RENTAL_ITEM}VIS-CRANE"
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": code,
			"item_name": f"{PREFIX} Vis Crane",
			"item_group": "All Item Groups",
			"stock_uom": "Nos",
			"is_stock_item": 1,
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	R.check(
		"vr the tab shows the button for an Item without an offer",
		item_rental.offer_of_item(code) == {"offer": None, "used": False, "can_make": True},
	)
	offer_name = item_rental.make_rentable(code)
	frappe.db.commit()
	offer = frappe.get_doc("Booking Offer", offer_name)
	unit = frappe.get_doc("Booking Resource", offer.resources[0].resource)
	item = frappe.get_doc("Item", code)
	R.check(
		"vr Make rentable makes a published rental offer of 1 hour minimum, approved by the owner",
		offer.booking_mode == "Rental"
		and offer.item == code
		and offer.rental_min_hours == 1
		and offer.is_published == 1
		and offer.confirm_mode == "Owner approves"
		and len(offer.resources) == 1,
		(offer.booking_mode, offer.rental_min_hours, offer.confirm_mode),
	)
	R.check(
		"vr ... with one machine named after the Item, capacity 1, no schedule of its own (default-for-all hours)",
		unit.title == item.item_name and unit.kind == "Resource" and unit.capacity == 1 and not unit.schedule,
		(unit.title, unit.kind, unit.capacity, unit.schedule),
	)
	R.check(
		"vr ... and the Item becomes a non-stock Item in the time unit of the site",
		item.is_stock_item == 0 and item.stock_uom == expected_uom,
		(item.is_stock_item, item.stock_uom),
	)
	R.check(
		"vr the tab then shows the link to the offer",
		item_rental.offer_of_item(code)["offer"] == {"name": offer_name, "title": offer.title},
	)
	count = frappe.db.count("Booking Offer")
	message = _refused(lambda: item_rental.make_rentable(code))
	R.check(
		"vr a second Make rentable is refused, naming the offer, and makes nothing",
		message
		and offer_name in message
		and "already has" in message
		and frappe.db.count("Booking Offer") == count,
		message,
	)
	message = _refused(  # not `insert`: that helper gives a rental offer of a scenario an Item
		lambda: frappe.get_doc(
			{
				"doctype": "Booking Offer",
				"title": f"{PREFIX} vis rental without item",
				"booking_mode": "Rental",
				"resources": [{"resource": unit.name}],
			}
		).insert(ignore_permissions=True)
	)
	R.check("vr a rental offer without an Item is refused", message and "needs an Item" in message, message)
	stock = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": f"{RENTAL_ITEM}VIS-STOCK",
			"item_name": f"{PREFIX} Vis Stock",
			"item_group": "All Item Groups",
			"stock_uom": "Nos",
			"is_stock_item": 1,
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	message = _refused(
		lambda: insert(
			"Booking Offer",
			title=f"{PREFIX} vis stock rental",
			booking_mode="Rental",
			item=stock.name,
			resources=[{"resource": unit.name}],
		)
	)
	R.check("vr a rental offer on a stock Item is refused", message and "non-stock" in message, message)
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": f"{PREFIX.lower()}-vis-stock@example.com",
			"first_name": f"{PREFIX} vis",
			"send_welcome_email": 0,
			"roles": [{"role": "Stock User"}],
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	frappe.set_user(user.name)
	try:
		refused = False
		try:
			item_rental.make_rentable(stock.name)
		except frappe.PermissionError:
			refused = True
		answer = item_rental.offer_of_item(stock.name)
	finally:
		frappe.db.rollback()
		frappe.set_user("Administrator")
	R.check(
		"vr a user who may not make offers gets no button and is refused",
		refused and answer["can_make"] is False,
		(refused, answer),
	)


def scenario_vk():
	from frappe.desk.calendar import get_events as frappe_events

	from foss_booking import visibility

	made = _fixtures()
	before = frappe.db.get_single_value("System Settings", "time_zone")
	zone = "America/New_York"
	try:
		frappe.db.set_single_value("System Settings", "time_zone", zone)
		frappe.db.commit()
		frappe.clear_cache()
		frappe.local.system_settings = None
		first = frappe.get_doc("Booking", made["bookings"][0])
		local = visibility.utc_to_zone(first.start_utc, zone)
		day = local.strftime("%Y-%m-%d")
		filters = json.dumps([["Booking", "resource", "=", made["unit"]]])
		events = visibility.get_events(f"{day} 00:00:00", f"{day} 23:59:59", filters=filters)
		R.check(
			"vk the events are the unit's bookings at their wall time of the system zone (New York), not UTC",
			[e["name"] for e in events] == made["bookings"]
			and events[0]["start"] == local.strftime("%Y-%m-%d %H:%M:%S")
			and events[0]["start"] != str(first.start_utc),
			[(e["name"], e["start"]) for e in events],
		)
		R.check(
			"vk the title is resource: customer name, else the booker",
			events[0]["title"]
			== f"{PREFIX} vis unit: {frappe.db.get_value('Customer', made['customer'], 'customer_name')}"
			and events[1]["title"] == f"{PREFIX} vis unit: {PREFIX} vis11",
			[e["title"] for e in events],
		)
		raw = frappe_events(
			"Booking",
			f"{day} 00:00:00",
			f"{day} 23:59:59",
			json.dumps({"start": "start_utc", "end": "end_utc", "title": "booker_name", "id": "name"}),
			filters,
		)
		R.check(
			"vk (why) a field_map on the UTC fields would show the booking shifted by the zone offset",
			raw and str(raw[0]["start_utc"]) != events[0]["start"],
			raw[:1],
		)
		other = json.dumps([["Booking", "resource", "=", N["boris"]]])
		status = json.dumps([["Booking", "status", "=", "Cancelled"], ["Booking", "item", "=", made["item"]]])
		R.check(
			"vk the list filters apply (another resource, a status none has)",
			not [
				e
				for e in visibility.get_events(f"{day} 00:00:00", f"{day} 23:59:59", filters=other)
				if e["name"] in made["bookings"]
			]
			and visibility.get_events(f"{day} 00:00:00", f"{day} 23:59:59", filters=status) == [],
		)
		boris = _boris_booking()
		every = [e["name"] for e in visibility.get_events(f"{day} 00:00:00", f"{day} 23:59:59")]
		email = f"{PREFIX.lower()}-vis-resource@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": f"{PREFIX} vis resource",
					"send_welcome_email": 0,
					"roles": [{"role": "Booking Resource"}],
				}
			).insert(ignore_permissions=True)
		frappe.db.set_value("Booking Resource", made["unit"], "user", email)
		frappe.db.commit()
		frappe.set_user(email)
		try:
			own = [e["name"] for e in visibility.get_events(f"{day} 00:00:00", f"{day} 23:59:59")]
		finally:
			frappe.set_user("Administrator")
			frappe.db.set_value("Booking Resource", made["unit"], "user", None)
			frappe.db.commit()
		R.check(
			"vk a Booking Resource user without filters sees only the bookings of the own resource",
			boris in every and set(made["bookings"]) <= set(every) and own == made["bookings"],
			(own, len(every)),
		)
		edge = visibility.utc_to_zone(first.end_utc, zone).strftime("%Y-%m-%d %H:%M:%S")
		later = visibility.get_events(edge, f"{day} 23:59:59", filters=filters)
		R.check(
			"vk a window that starts when the first booking ends returns only the second",
			[e["name"] for e in later] == made["bookings"][1:],
			[e["name"] for e in later],
		)
	finally:
		frappe.db.set_single_value("System Settings", "time_zone", before)
		frappe.db.commit()
		frappe.clear_cache()
		frappe.local.system_settings = None


def cleanup():
	"""What `common.teardown` does not know: the Employee (bookings, offers, resources, customers, users and the
	ZZ-RENT items are removed there)."""
	if MADE.get("employee"):
		frappe.db.sql(
			"update `tabBooking Resource` set employee = null where employee = %s", MADE["employee"]
		)
		frappe.db.sql("update `tabBooking` set employee = null where employee = %s", MADE["employee"])
		frappe.delete_doc("Employee", MADE["employee"], force=True, ignore_permissions=True)
		frappe.db.commit()
