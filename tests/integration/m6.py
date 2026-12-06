"""PR5: rental and booking lines on a Desk Quotation and Sales Order (`foss_booking/orders.py`, `booking_core/hold.py`).

oa the Sales Order: header period and a line's own period, hours as the quantity at the first save, a free unit chosen,
	the manager's unit, the delivery date, the Booking linked both ways, overlaps refused, a moved and a removed line, submit
	confirms, "Update Items" refused, cancel, amend and delete release;
ob the Quotation: its hold ends with `valid_till`, "Create Sales Order" takes the Booking over, a lapsed hold is held again
	at submit or the submit is refused, "Set as Lost" releases, "Lost" after a partial order is refused, delete releases;
oc a document without a rental line: no query of ours, no rental value;
od an API caller gets HTTP 409 for a taken period;
oe two processes save the same period at the same moment: one wins, the other gets the refusal.
Everything is named `ZZ ...` and removed at the end. Needs ERPNext.
"""

import multiprocessing
import time
from datetime import datetime, timedelta, timezone

import frappe
from common import PREFIX, connect, insert, local_slot

R = N = SITE = SITES = None
HALL_ROUNDS, CRANE_ROUNDS = 6, 4  # rounds of the parallel saves (scenario oe)
ITEMS = ("ZZ-ORD-CRANE", "ZZ-ORD-HALL", "ZZ-ORD-NUT")
CUSTOMER = "ZZ Order Customer"


def bind(report, names, site, sites_path):
	global R, N, SITE, SITES
	R, N, SITE, SITES = report, names, site, sites_path


# --- fixtures ----------------------------------------------------------------------------------------------------


def _system_zone():
	from foss_booking.engine.tz import load_zone

	return load_zone(frappe.utils.get_system_timezone())


def field(instant):
	"""An aware instant as the value of a Datetime field (naive, system zone)."""
	return instant.astimezone(_system_zone()).replace(tzinfo=None)


def db_utc(instant):
	return instant.astimezone(timezone.utc).replace(tzinfo=None)


def fixtures():
	"""Two cranes (one rental Offer, round robin), one hall (its own Offer), a plain Item; a Customer; prices."""
	frappe.set_user("Administrator")
	if not frappe.db.exists("Customer", CUSTOMER):
		insert(
			"Customer",
			customer_name=CUSTOMER,
			customer_type="Company",
			customer_group=frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name", limit=1)[
				0
			],
			territory=frappe.get_all("Territory", filters={"is_group": 0}, pluck="name", limit=1)[0],
		)
	price_list = frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Standard Selling"
	for code, rate in zip(ITEMS, (100, 50, 7), strict=True):
		if not frappe.db.exists("Item", code):
			insert(
				"Item",
				item_code=code,
				item_name=code.replace("-", " ").title(),
				item_group="Services",
				stock_uom="Hour" if code != "ZZ-ORD-NUT" else "Nos",
				is_stock_item=0,
			)
			insert("Item Price", item_code=code, price_list=price_list, price_list_rate=rate)
	units = {}
	for title in ("ZZ Order Crane 1", "ZZ Order Crane 2", "ZZ Order Hall"):
		name = frappe.db.get_value("Booking Resource", {"title": title})
		units[title] = name or insert("Booking Resource", title=title, kind="Resource", capacity=1).name
	offers = {}
	for title, item, people, mode in (
		("ZZ Order Crane", "ZZ-ORD-CRANE", ["ZZ Order Crane 1", "ZZ Order Crane 2"], "Round robin"),
		("ZZ Order Hall", "ZZ-ORD-HALL", ["ZZ Order Hall"], "Customer chooses"),
	):
		name = frappe.db.get_value("Booking Offer", {"title": title})
		offers[title] = (
			name
			or insert(
				"Booking Offer",
				title=title,
				is_published=1,
				booking_mode="Rental",
				assignment=mode,
				slot_step_minutes=60,
				rental_min_hours=1,
				min_notice_minutes=0,
				horizon_days=700,
				item=item,
				resources=[{"resource": units[p]} for p in people],
			).name
		)
	frappe.db.commit()
	return {
		"crane1": units["ZZ Order Crane 1"],
		"crane2": units["ZZ Order Crane 2"],
		"hall": units["ZZ Order Hall"],
	}, offers


def teardown():
	from foss_booking.booking_core import cells

	frappe.db.rollback()
	frappe.set_user("Administrator")
	for doctype in ("Sales Order", "Quotation"):
		parents = set(frappe.get_all(f"{doctype} Item", filters={"item_code": ["in", ITEMS]}, pluck="parent"))
		for name in sorted(parents, reverse=True):
			doc = frappe.get_doc(doctype, name)
			if doc.docstatus == 1:
				doc.cancel()
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	offers = frappe.get_all("Booking Offer", filters={"title": ["like", "ZZ Order%"]}, pluck="name")
	for name in frappe.get_all("Booking", filters={"offer": ["in", offers or [""]]}, pluck="name"):
		cells.delete_cells([name])
		frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
	for name in offers:
		frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
	for name in frappe.get_all("Booking Resource", filters={"title": ["like", "ZZ Order%"]}, pluck="name"):
		frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
	for code in ITEMS:
		for row in frappe.get_all("Item Price", filters={"item_code": code}, pluck="name"):
			frappe.delete_doc("Item Price", row, force=True, ignore_permissions=True)
		if frappe.db.exists("Item", code):
			frappe.delete_doc("Item", code, force=True, ignore_permissions=True)
	if frappe.db.exists("Customer", CUSTOMER):
		frappe.delete_doc("Customer", CUSTOMER, force=True, ignore_permissions=True)
	frappe.db.commit()


def order(start=None, end=None, lines=(), doctype="Sales Order", **extra):
	values = {"doctype": doctype, "company": frappe.defaults.get_global_default("company"), **extra}
	if doctype == "Sales Order":
		values["customer"] = CUSTOMER
	else:
		values.update({"quotation_to": "Customer", "party_name": CUSTOMER, "order_type": "Sales"})
	if start:
		values.update({"rental_start": field(start), "rental_end": field(end)})
	elif doctype == "Sales Order":
		values.setdefault("delivery_date", frappe.utils.add_days(frappe.utils.nowdate(), 7))
	values["items"] = [{"qty": 1, **line} for line in lines]
	return frappe.get_doc(values)


def booking(name):
	return frappe.db.get_value("Booking", name, ["*"], as_dict=True) if name else None


def cell_count(name):
	return frappe.db.count("Booking Slot Cell", {"booking": name})


def orphans():
	"""Active order Bookings without cells: what a failed attempt would leave without the savepoint."""
	return frappe.db.sql(
		"""select count(*) from `tabBooking` b where b.source = 'Order line'
		and b.status in ('Pending confirmation', 'Confirmed')
		and not exists (select 1 from `tabBooking Slot Cell` c where c.booking = b.name)"""
	)[0][0]


def refusal(call):
	"""The exception class and text of a refused call (the transaction is rolled back), or None."""
	try:
		call()
	except Exception as error:  # noqa: BLE001 - the kind is what is checked
		frappe.db.rollback()
		return type(error).__name__, str(error)
	return None


def guarded(function):
	def run():
		if "erpnext" not in frappe.get_installed_apps():
			return
		teardown()
		try:
			function()
		finally:
			teardown()

	run.__name__ = function.__name__
	return run


# --- oa: the Sales Order -----------------------------------------------------------------------------------------


@guarded
def scenario_oa():
	from foss_booking import orders

	units, _offers = fixtures()
	start, end = local_slot(40, 9), local_slot(40, 12)
	own = (local_slot(40, 13), local_slot(40, 17))
	so = order(
		start,
		end,
		[
			{"item_code": "ZZ-ORD-CRANE"},
			{"item_code": "ZZ-ORD-HALL", "rental_start": field(own[0]), "rental_end": field(own[1])},
			{"item_code": "ZZ-ORD-NUT", "qty": 5},
		],
	).insert()
	frappe.db.commit()
	crane, hall, nut = so.items
	R.check(
		"oa the first save has the hours as quantity and the right totals (header 3 h, the line's own 4 h)",
		(crane.qty, hall.qty, nut.qty) == (3, 4, 5)
		and (crane.amount, hall.amount, nut.amount) == (300, 200, 35)
		and so.total == 535,
		(crane.qty, hall.qty, nut.qty, crane.amount, hall.amount, so.total),
	)
	b1, b2 = booking(crane.booking), booking(hall.booking)
	R.check(
		"oa every rental line holds its period as a Booking linked both ways; the plain line has none",
		b1
		and b2
		and not nut.booking
		and (b1.sales_order, b1.sales_order_item, b2.sales_order_item) == (so.name, crane.name, hall.name)
		and (b1.start_utc, b1.end_utc) == (db_utc(start), db_utc(end))
		and (b2.start_utc, b2.end_utc) == (db_utc(own[0]), db_utc(own[1]))
		and b1.status == b2.status == "Pending confirmation"
		and b1.hold_expires_at is None
		and (b1.source, b1.created_through, b1.customer) == ("Order line", "Desk", CUSTOMER)
		and cell_count(b1.name) == 36
		and cell_count(b2.name) == 48,
		(b1 and (b1.status, b1.sales_order, b1.start_utc), b2 and b2.start_utc),
	)
	R.check(
		"oa a free unit was chosen and shown on the line; the line is marked as a rental line",
		crane.booking_resource == b1.resource
		and b1.resource in (units["crane1"], units["crane2"])
		and hall.booking_resource == units["hall"]
		and crane.is_bookable == hall.is_bookable == 1
		and not nut.is_bookable,
		(crane.booking_resource, b1.resource),
	)
	R.check(
		"oa the delivery date of a rental line is the day of its start (system zone), the header follows ERPNext",
		str(crane.delivery_date) == str(field(start).date())
		and str(hall.delivery_date) == str(field(own[0]).date()),
		(crane.delivery_date, so.delivery_date),
	)
	second = order(start, end, [{"item_code": "ZZ-ORD-CRANE"}]).insert()
	frappe.db.commit()
	other = booking(second.items[0].booking)
	R.check(
		"oa a second order of the same period gets the other crane",
		other and other.resource != b1.resource and other.resource in (units["crane1"], units["crane2"]),
		other and other.resource,
	)
	before = frappe.db.count("Booking")
	third = refusal(lambda: order(start, end, [{"item_code": "ZZ-ORD-CRANE"}]).insert())
	R.check(
		"oa a third overlapping order does not save: no unit is free, a clear message, nothing left behind",
		third
		and third[0] == "PeriodTaken"
		and "Row 1" in third[1]
		and crane.item_name in third[1]
		and frappe.db.count("Booking") == before,
		third,
	)
	from foss_booking.notify.wording import format_when

	zone = frappe.db.get_single_value("Booking Settings", "business_time_zone") or "UTC"
	R.check(
		"oa the refusal names the period like a mail (business zone, words, no seconds)",
		third
		and format_when(start.astimezone(timezone.utc), zone, "UTC", frappe.local.lang.split("-")[0])
		in third[1]
		and ":00:00" not in third[1],
		third,
	)
	R.check("oa no active order Booking without cells after the refusals", orphans() == 0, orphans())
	busy = refusal(
		lambda: order(
			local_slot(40, 10),
			local_slot(40, 11),
			[{"item_code": "ZZ-ORD-CRANE", "booking_resource": b1.resource}],
		).insert()
	)
	R.check(
		"oa the manager's unit that is busy is refused by name",
		busy
		and busy[0] == "PeriodTaken"
		and frappe.db.get_value("Booking Resource", b1.resource, "title") in busy[1],
		busy,
	)
	picked = order(
		local_slot(41, 9),
		local_slot(41, 10),
		[{"item_code": "ZZ-ORD-CRANE", "booking_resource": units["crane2"]}],
	).insert()
	frappe.db.commit()
	R.check(
		"oa the unit picked by the manager is the one held",
		booking(picked.items[0].booking).resource == units["crane2"],
	)
	off_step = refusal(
		lambda: order(local_slot(41, 9, 30), local_slot(41, 11), [{"item_code": "ZZ-ORD-CRANE"}]).insert()
	)
	R.check(
		"oa a period off the step of the Offer is refused by the rule of the Offer",
		off_step is not None,
		off_step,
	)
	missing = refusal(lambda: order(None, None, [{"item_code": "ZZ-ORD-CRANE"}]).insert())
	R.check("oa a rental line without any period is refused", missing and "Row 1" in missing[1], missing)

	# move and remove on the draft
	so.reload()
	old = so.items[0].booking
	so.rental_start, so.rental_end = field(local_slot(42, 9)), field(local_slot(42, 11))
	so.save()
	frappe.db.commit()
	moved = booking(so.items[0].booking)
	R.check(
		"oa a moved period is held again; the old Booking is cancelled and frees its cells; the quantity follows",
		moved.name != old
		and moved.start_utc == db_utc(local_slot(42, 9))
		and booking(old).status == "Cancelled"
		and cell_count(old) == 0
		and so.items[0].qty == 2,
		(moved.name, old, booking(old).status, so.items[0].qty),
	)
	gone = so.items[1].booking
	so.remove(so.items[1])
	so.save()
	frappe.db.commit()
	R.check(
		"oa a removed line's Booking is cancelled",
		booking(gone).status == "Cancelled" and cell_count(gone) == 0,
	)

	# submit, Update Items, cancel, amend
	so.submit()
	frappe.db.commit()
	R.check(
		"oa the manager's submit confirms at once (no owner approval)",
		booking(so.items[0].booking).status == "Confirmed",
	)
	from erpnext.controllers.accounts_controller import update_child_qty_rate

	rows = [
		{
			"docname": row.name,
			"item_code": row.item_code,
			"qty": row.qty + (1 if row.item_code == "ZZ-ORD-CRANE" else 0),
			"rate": row.rate,
			"conversion_factor": row.conversion_factor,
			"delivery_date": str(row.delivery_date),
		}
		for row in so.items
	]
	import json

	changed = refusal(lambda: update_child_qty_rate("Sales Order", json.dumps(rows), so.name))
	R.check(
		'oa "Update Items" may not change a rental line: cancel and amend',
		changed
		and "cancel and amend" in changed[1].lower()
		and booking(so.items[0].booking).status == "Confirmed",
		changed,
	)
	held = so.items[0].booking
	so.reload()
	so.cancel()
	frappe.db.commit()
	R.check("oa cancel releases the Booking", booking(held).status == "Cancelled" and cell_count(held) == 0)
	amended = frappe.copy_doc(so)
	amended.amended_from = so.name
	amended.insert()
	frappe.db.commit()
	again = booking(amended.items[0].booking)
	R.check(
		"oa the amended order holds again with a new Booking (the link is not copied)",
		again
		and again.name != held
		and again.status == "Pending confirmation"
		and again.sales_order == amended.name,
		again and again.name,
	)

	# delete a draft
	draft_booking = second.items[0].booking
	frappe.delete_doc("Sales Order", second.name)
	frappe.db.commit()
	R.check(
		"oa deleting a draft is not blocked by the link, releases its Booking and clears the link",
		not frappe.db.exists("Sales Order", second.name)
		and booking(draft_booking).status == "Cancelled"
		and not booking(draft_booking).sales_order
		and cell_count(draft_booking) == 0,
		booking(draft_booking).status,
	)

	# the Booking desk does not approve an order's hold; Frappe still protects what a Booking links to
	from foss_booking.booking_core import service

	approve = refusal(lambda: service.approve_booking(again.name))
	R.check(
		"oa Approve in the Booking desk is refused for an order line's hold (its order confirms it)",
		approve and approve[0] == "BookingError" and booking(again.name).status == "Pending confirmation",
		approve,
	)
	amended.reload()
	amended.submit()
	frappe.db.commit()
	offer = booking(amended.items[0].booking).offer
	gone = refusal(lambda: frappe.delete_doc("Booking Offer", offer))
	R.check(
		"oa a Booking Offer with a Confirmed order Booking cannot be deleted (link protection intact)",
		gone and gone[0] == "LinkExistsError" and frappe.db.exists("Booking Offer", offer),
		gone,
	)

	# a seller (Sales User, no read on Booking Resource) gets the Offer's units in the unit search
	seller = f"{PREFIX.lower()}-orders-seller@example.com"
	if not frappe.db.exists("User", seller):
		insert(
			"User", email=seller, first_name="ZZ Seller", send_welcome_email=0, roles=[{"role": "Sales User"}]
		)
		frappe.db.commit()
	try:
		frappe.set_user(seller)
		found = orders.offer_units(
			"Booking Resource", "", "name", 0, 20, {"item_code": "ZZ-ORD-CRANE", "doctype": "Sales Order"}
		)
		other = orders.offer_units(
			"Booking Resource", "", "name", 0, 20, {"item_code": "ZZ-ORD-NUT", "doctype": "Sales Order"}
		)
	finally:
		frappe.set_user("Administrator")
		frappe.delete_doc("User", seller, force=True, ignore_permissions=True)
		frappe.db.commit()
	stranger = f"{PREFIX.lower()}-orders-stranger@example.com"
	if not frappe.db.exists("User", stranger):
		insert(
			"User",
			email=stranger,
			first_name="ZZ Stranger",
			send_welcome_email=0,
			roles=[{"role": "Booking Resource"}],
		)
		frappe.db.commit()
	try:
		frappe.set_user(stranger)
		denied = refusal(
			lambda: orders.offer_units(
				"Booking Resource", "", "name", 0, 20, {"item_code": "ZZ-ORD-CRANE", "doctype": "Sales Order"}
			)
		)
	finally:
		frappe.set_user("Administrator")
		frappe.delete_doc("User", stranger, force=True, ignore_permissions=True)
		frappe.db.commit()
	R.check(
		"oa the unit search refuses a user who may not write the order (Booking Resource role only)",
		denied and denied[0] == "PermissionError",
		denied,
	)
	R.check(
		"oa the unit search gives a Sales User the two cranes, a plain Item none",
		sorted(row[0] for row in found) == sorted([units["crane1"], units["crane2"]]) and other == [],
		(found, other),
	)
	orders.clear_item_offers()


# --- ob: the Quotation -------------------------------------------------------------------------------------------


@guarded
def scenario_ob():
	from erpnext.selling.doctype.quotation.quotation import make_sales_order

	from foss_booking.booking_core import hold
	from foss_booking.engine.tz import first_instant

	units, _offers = fixtures()
	start, end = local_slot(43, 9), local_slot(43, 13)
	valid = frappe.utils.add_days(frappe.utils.nowdate(), 30)
	quote = order(start, end, [{"item_code": "ZZ-ORD-CRANE"}], doctype="Quotation", valid_till=valid).insert()
	frappe.db.commit()
	held = booking(quote.items[0].booking)
	end_of_day = first_instant(
		_system_zone(), datetime.combine(frappe.utils.getdate(valid) + timedelta(days=1), datetime.min.time())
	)
	R.check(
		"ob a Quotation line holds until the end of its valid_till day, linked to the quotation line",
		held
		and held.hold_expires_at == db_utc(end_of_day)
		and (held.quotation, held.quotation_item) == (quote.name, quote.items[0].name)
		and quote.items[0].qty == 4,
		held and (held.hold_expires_at, db_utc(end_of_day)),
	)
	quote.submit()
	frappe.db.commit()
	so = make_sales_order(quote.name)
	so.insert()
	frappe.db.commit()
	taken = booking(so.items[0].booking)
	R.check(
		"ob Create Sales Order takes the same Booking over: the order's line, no expiry while it is a draft",
		taken.name == held.name
		and (taken.sales_order, taken.sales_order_item) == (so.name, so.items[0].name)
		and taken.hold_expires_at is None
		and so.items[0].quotation_item == quote.items[0].name
		and so.rental_start == quote.rental_start,
		(taken.name, held.name, taken.sales_order),
	)
	so.submit()
	frappe.db.commit()
	R.check(
		"ob the submit confirms it; the Quotation is Ordered",
		booking(held.name).status == "Confirmed"
		and frappe.db.get_value("Quotation", quote.name, "status") == "Ordered",
	)

	# a lapsed hold: held again at submit when free, refused when another order took the period
	def lapsed_quote(week):
		doc = order(
			local_slot(week, 9),
			local_slot(week, 10),
			[{"item_code": "ZZ-ORD-HALL"}],
			doctype="Quotation",
			valid_till=valid,
		).insert()
		doc.submit()
		frappe.db.set_value("Booking", doc.items[0].booking, "hold_expires_at", datetime(2000, 1, 1))
		frappe.db.commit()
		return doc

	free = lapsed_quote(44)
	order_free = make_sales_order(free.name)
	order_free.insert()
	order_free.submit()
	frappe.db.commit()
	R.check(
		"ob a lapsed hold whose period is still free is held again and confirmed at submit",
		booking(order_free.items[0].booking).status == "Confirmed"
		and cell_count(order_free.items[0].booking) == 12,
	)
	lost = lapsed_quote(45)
	thief = order(local_slot(45, 9), local_slot(45, 10), [{"item_code": "ZZ-ORD-HALL"}]).insert()
	frappe.db.commit()
	late = make_sales_order(lost.name)
	refused = refusal(lambda: late.insert())
	R.check(
		"ob a lapsed hold whose period another order took refuses the Sales Order with the period",
		refused
		and refused[0] == "PeriodTaken"
		and booking(thief.items[0].booking).status == "Pending confirmation",
		refused,
	)

	# Set as Lost, and Lost after a partial order
	declined = order(
		local_slot(46, 9), local_slot(46, 11), [{"item_code": "ZZ-ORD-CRANE"}], doctype="Quotation"
	).insert()
	declined.submit()
	frappe.db.commit()
	reason = frappe.get_all("Quotation Lost Reason", pluck="name", limit=1)[0]
	declined.reload()
	declined.declare_enquiry_lost([{"lost_reason": reason}], [])
	frappe.db.commit()
	R.check(
		'ob "Set as Lost" releases the hold (a seeded Lost Reason exists)',
		booking(declined.items[0].booking).status == "Cancelled"
		and cell_count(declined.items[0].booking) == 0,
	)
	R.check(
		"ob the Lost Reasons Declined and Cancelled by customer are seeded in the site language",
		all(
			frappe.db.exists(
				"Quotation Lost Reason",
				frappe._(text, lang=frappe.db.get_single_value("System Settings", "language")),
			)
			or frappe.db.exists("Quotation Lost Reason", text)
			for text in ("Declined", "Cancelled by customer")
		),
	)
	two = order(
		local_slot(47, 9),
		local_slot(47, 11),
		[{"item_code": "ZZ-ORD-CRANE"}, {"item_code": "ZZ-ORD-HALL"}],
		doctype="Quotation",
		valid_till=valid,
	).insert()
	two.submit()
	frappe.db.commit()
	frappe.flags.selected_children = {
		"items": [two.items[0].name]
	}  # what "Create > Sales Order" with a selection sends
	try:
		part = make_sales_order(two.name)
	finally:
		frappe.flags.selected_children = None
	part.insert()
	part.submit()
	frappe.db.commit()
	two.reload()
	partial = refusal(lambda: two.declare_enquiry_lost([{"lost_reason": reason}], []))
	R.check(
		'ob "Lost" after a partial order is refused by ERPNext; the unordered line keeps its hold until valid_till',
		partial
		and "Sales Order is made" in partial[1]
		and booking(two.items[1].booking).status == "Pending confirmation"
		and booking(two.items[0].booking).status == "Confirmed"
		and len(part.items) == 1,
		(
			partial,
			booking(two.items[1].booking).status,
			booking(two.items[0].booking).status,
			len(part.items),
		),
	)

	# delete a draft Quotation; release_in_tx is a no-op on a released Booking
	draft = order(
		local_slot(48, 9), local_slot(48, 10), [{"item_code": "ZZ-ORD-CRANE"}], doctype="Quotation"
	).insert()
	frappe.db.commit()
	name = draft.items[0].booking
	frappe.delete_doc("Quotation", draft.name)
	frappe.db.commit()
	R.check(
		"ob deleting a draft Quotation releases its hold and clears the link; a second release changes nothing",
		booking(name).status == "Cancelled"
		and not booking(name).quotation
		and hold.release_in_tx(name) is False,
	)

	bare = order(local_slot(48, 13), local_slot(48, 14), [{"item_code": "ZZ-ORD-HALL"}], doctype="Quotation")
	bare.valid_till = None
	bare.insert()
	frappe.db.commit()
	R.check(
		"ob a Quotation without valid_till (server, REST) gets the default validity, so its hold ends",
		bare.valid_till and booking(bare.items[0].booking).hold_expires_at is not None,
		(bare.valid_till, booking(bare.items[0].booking).hold_expires_at),
	)
	kept = frappe.db.get_single_value("CRM Settings", "default_valid_till")
	frappe.db.set_single_value("CRM Settings", "default_valid_till", "14")  # a Data field: text
	try:
		fourteen = order(
			local_slot(48, 15), local_slot(48, 16), [{"item_code": "ZZ-ORD-HALL"}], doctype="Quotation"
		)
		fourteen.valid_till = None
		fourteen.insert()
		frappe.db.commit()
		R.check(
			"ob with CRM Settings default_valid_till 14 the Quotation is valid 14 days and holds until then",
			str(fourteen.valid_till) == str(frappe.utils.add_days(fourteen.transaction_date, 14))
			and booking(fourteen.items[0].booking).hold_expires_at is not None,
			fourteen.valid_till,
		)
	finally:
		frappe.db.set_single_value("CRM Settings", "default_valid_till", kept)
		frappe.db.commit()
	from foss_booking import install

	reasons = frappe.get_all("Quotation Lost Reason", pluck="name")
	victim = next((r for r in reasons if r in ("Declined", frappe._("Declined"))), None)
	if victim and frappe.db.get_default("foss_booking_lost_reasons_seeded"):
		frappe.delete_doc("Quotation Lost Reason", victim, force=True, ignore_permissions=True)
		install.ensure_lost_reasons()
		again = frappe.db.exists("Quotation Lost Reason", victim)
		frappe.get_doc({"doctype": "Quotation Lost Reason", "order_lost_reason": victim}).insert(
			ignore_permissions=True
		)
		frappe.db.commit()
		R.check("ob a Lost Reason the owner deleted is not made again by a migrate", not again, victim)
	_ = units


# --- oc: documents without a rental line -------------------------------------------------------------------------


@guarded
def scenario_oc():
	from foss_booking import orders

	fixtures()
	orders.item_offers()  # warm the cache, as any earlier request does
	plain = order(None, None, [{"item_code": "ZZ-ORD-NUT", "qty": 3}])
	queries = []
	real = frappe.db.sql

	def counted(*args, **kwargs):
		queries.append(str(args[0])[:80])
		return real(*args, **kwargs)

	frappe.db.sql = counted
	try:
		for hook in (orders.before_validate, orders.hold_lines):
			hook(plain)
	finally:
		frappe.db.sql = real
	R.check("oc a document without a rental line: our save hooks run no query", queries == [], queries)
	cart = refusal(
		lambda: order(None, None, [{"item_code": "ZZ-ORD-HALL"}], order_type="Shopping Cart").insert()
	)
	R.check(
		"oc a Webshop order line without a period is refused with the shop wording",
		cart and "product page" in cart[1] and "Row 1" in cart[1],
		cart,
	)
	plain.insert()
	frappe.db.commit()
	before = frappe.get_doc("Sales Order", plain.name)
	plain._doc_before_save = before
	queries.clear()
	frappe.db.sql = counted
	try:
		for hook in (orders.before_validate, orders.hold_lines, orders.after_submit_change):
			hook(plain)
		orders.release_all(plain, "on_cancel")
		orders.release_all(plain, "on_trash")
	finally:
		frappe.db.sql = real
	R.check(
		"oc ... also on a saved document, submit changes, cancel and delete; nothing of the rental is set",
		queries == []
		and not plain.items[0].is_bookable
		and not plain.items[0].booking
		and not plain.rental_start
		and plain.items[0].qty == 3,
		queries,
	)


# --- od: HTTP 409 for an API caller ------------------------------------------------------------------------------


@guarded
def scenario_od():
	import json

	import m4

	fixtures()
	start, end = local_slot(49, 9), local_slot(49, 11)
	order(start, end, [{"item_code": "ZZ-ORD-HALL"}]).insert()
	frappe.db.commit()
	user = f"{PREFIX.lower()}-orders-api@example.com"
	key, secret = frappe.generate_hash(length=15), frappe.generate_hash(length=15)
	if not frappe.db.exists("User", user):
		insert(
			"User",
			email=user,
			first_name="ZZ Orders API",
			send_welcome_email=0,
			roles=[{"role": "Sales Manager"}, {"role": "Sales User"}, {"role": "Stock User"}],
		)
	doc = frappe.get_doc("User", user)
	doc.api_key, doc.api_secret = key, secret
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	try:
		m4.start_server()
		body = {
			"customer": CUSTOMER,
			"company": frappe.defaults.get_global_default("company"),
			"rental_start": str(field(start)),
			"rental_end": str(field(end)),
			"items": [{"item_code": "ZZ-ORD-HALL", "qty": 1}],
		}
		answer = m4.http_call(
			"POST",
			"/api/resource/Sales Order".replace(" ", "%20"),
			{"data": json.dumps(body)},
			headers={"Authorization": f"token {key}:{secret}", "Accept": "application/json"},
		)
		R.check(
			"od an API caller gets HTTP 409 with the message for a taken period",
			answer.status == 409 and "Row 1" in answer.text,
			(answer.status, answer.text[:200]),
		)
	finally:
		frappe.db.rollback()
		frappe.delete_doc("User", user, force=True, ignore_permissions=True)
		frappe.db.commit()


# --- oe: two saves of the same period at the same moment ---------------------------------------------------------


def _chain(error):
	"""The causes of a refusal, innermost last (a deadlock and a lock wait read differently)."""
	found, seen = [], error
	while seen is not None and len(found) < 5:
		found.append(f"{type(seen).__name__}: {str(seen)[:80]}")
		seen = seen.__cause__ or seen.__context__
	return found


def _worker(index, site, sites_path, barrier, jobs, queue):
	"""One process: for each job, its own draft order gets the rental line; all save at the same moment."""
	connect(site, sites_path)
	for job in jobs:
		doc = frappe.get_doc("Sales Order", job["orders"][index])
		doc.rental_start = field(datetime.fromisoformat(job["start"]))
		doc.rental_end = field(datetime.fromisoformat(job["end"]))
		doc.append("items", {"item_code": job["item"], "qty": 1})
		barrier.wait(timeout=120)
		try:
			doc.save()
			frappe.db.commit()
			row = doc.items[-1]
			outcome = {"ok": True, "booking": row.booking, "unit": row.booking_resource}
		except Exception as error:  # noqa: BLE001 - reported to the parent
			frappe.db.rollback()
			outcome = {
				"ok": False,
				"kind": type(error).__name__,
				"status": getattr(error, "http_status_code", 0),
				"text": str(error)[:160],
				"chain": _chain(error),
			}
		queue.put((index, job["id"], outcome))
	frappe.destroy()


@guarded
def scenario_oe():
	"""The drafts exist before (their names come from the naming series, which would serialise two inserts): the two
	saves meet only at the cell table, the arbiter of a hold."""
	fixtures()

	def drafts():
		made = [order(None, None, [{"item_code": "ZZ-ORD-NUT"}]).insert().name for _ in range(2)]
		frappe.db.commit()
		return made

	jobs = [
		{
			"id": r,
			"item": "ZZ-ORD-HALL",
			"start": local_slot(50 + r, 9).isoformat(),
			"end": local_slot(50 + r, 12).isoformat(),
			"orders": drafts(),
		}
		for r in range(HALL_ROUNDS)
	]
	jobs += [
		{
			"id": 100 + r,
			"item": "ZZ-ORD-CRANE",
			"start": local_slot(60 + r, 9).isoformat(),
			"end": local_slot(60 + r, 12).isoformat(),
			"orders": drafts(),
		}
		for r in range(CRANE_ROUNDS)
	]
	ctx = multiprocessing.get_context("spawn")
	barrier, queue = ctx.Barrier(2), ctx.Queue()
	workers = [ctx.Process(target=_worker, args=(i, SITE, SITES, barrier, jobs, queue)) for i in range(2)]
	started = time.time()
	for process in workers:
		process.start()
	results = {}
	for _ in range(2 * len(jobs)):
		_index, job, outcome = queue.get(timeout=300)
		results.setdefault(job, []).append(outcome)
	for process in workers:
		process.join(timeout=60)
	frappe.db.rollback()
	for r in range(HALL_ROUNDS):
		wins = [o for o in results[r] if o["ok"]]
		losses = [o for o in results[r] if not o["ok"]]
		R.check(
			f"oe round {r}: one hall, two parallel saves: one order wins, the other is refused with 409",
			len(wins) == 1
			and len(losses) == 1
			and losses[0]["kind"] == "PeriodTaken"
			and losses[0]["status"] == 409
			and cell_count(wins[0]["booking"]) == 36,
			results[r],
		)
	for r in range(CRANE_ROUNDS):
		both = results[100 + r]
		R.check(
			f"oe round {r}: two cranes, two parallel saves: both win, on different cranes",
			all(o["ok"] for o in both) and len({o["unit"] for o in both}) == 2,
			both,
		)
	R.check(
		"oe no active order Booking without cells (a failed attempt left behind)", orphans() == 0, orphans()
	)
	print(f"TIMING oe {time.time() - started:.1f}s")
