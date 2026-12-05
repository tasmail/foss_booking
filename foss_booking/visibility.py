"""Where the bookings are seen in the Desk: the "Online booking" group of the Connections of an Item, an Employee, a
Customer, a Booking Resource and a Booking Offer (`override_doctype_dashboards`; the Booking's own Link fields
`item`, `employee`, `customer`, `resource` and `offer` are counted), and the events of the standard Calendar view of Booking
(`booking_calendar.js`).

The calendar asks the server for its events because a Booking keeps its times in UTC (`start_utc`, `end_utc`) while
the Calendar view reads and sends wall times of the system zone and moves them into the user's zone itself; a
`field_map` on the UTC fields would show every booking shifted by the zone's offset."""

import json
from zoneinfo import ZoneInfo

import frappe
from frappe import _

UTC = ZoneInfo("UTC")
# Connections of other doctypes: the Booking field that points at the document
BOOKING_FIELD = {
	"Item": "item",
	"Employee": "employee",
	"Customer": "customer",
	"Booking Resource": "resource",
	"Booking Offer": "offer",
}
STATUS_COLOUR = {
	"Pending confirmation": "orange",
	"Pending payment": "orange",
	"Confirmed": "green",
	"Needs attention": "red",
	"Cancelled": "gray",
	"Completed": "blue",
	"No-show": "red",
	"Expired": "gray",
}


def add_bookings(data, doctype):
	"""Add the group "Online booking" with Booking to the dashboard data of `doctype` (kept when already there)."""
	fieldname = BOOKING_FIELD[doctype]
	if not data.get("fieldname"):
		data["fieldname"] = fieldname
	if data["fieldname"] != fieldname:
		data.setdefault("non_standard_fieldnames", {})["Booking"] = fieldname
	transactions = data.setdefault("transactions", [])
	if not any("Booking" in group.get("items", []) for group in transactions):
		transactions.append({"label": _("Online booking"), "items": ["Booking"]})
	return data


def item_dashboard(data):
	return add_bookings(data, "Item")


def employee_dashboard(data):
	return add_bookings(data, "Employee")


def customer_dashboard(data):
	return add_bookings(data, "Customer")


def resource_dashboard(data):
	return add_bookings(data, "Booking Resource")


def offer_dashboard(data):
	return add_bookings(data, "Booking Offer")


def utc_to_zone(value, zone):
	"""A naive UTC datetime as a naive wall time of `zone`."""
	return value.replace(tzinfo=UTC).astimezone(ZoneInfo(zone)).replace(tzinfo=None)


def zone_to_utc(value, zone):
	"""A naive wall time of `zone` as a naive UTC datetime (a wall time in a gap or a repeat is taken as the first)."""
	return value.replace(tzinfo=ZoneInfo(zone)).astimezone(UTC).replace(tzinfo=None)


def calendar_event(row, zone):
	"""One event of the Calendar view: times as wall times of the system zone, the title "resource: customer"."""
	who = row.get("customer") or row.get("booker_name") or ""
	unit = row.get("resource_title") or row.get("resource") or ""
	return {
		"name": row["name"],
		"start": utc_to_zone(row["start_utc"], zone).strftime("%Y-%m-%d %H:%M:%S"),
		"end": utc_to_zone(row["end_utc"], zone).strftime("%Y-%m-%d %H:%M:%S"),
		"title": f"{unit}: {who}" if unit and who else unit or who,
		"status": row.get("status"),
		"color": STATUS_COLOUR.get(row.get("status"), "blue"),
		"allDay": 0,
		# not draggable: a booking moves only through the booking core (its cells), never by the calendar
		"docstatus": 1,
	}


def _system_zone():
	return frappe.utils.get_system_timezone()


@frappe.whitelist()
def get_events(start, end, filters=None, **kwargs):
	"""The bookings that overlap `[start, end)` (wall times of the system zone, as the Calendar view sends them) with
	the filters of the list and the user's permissions (`get_event_conditions`)."""
	from frappe.desk.calendar import get_event_conditions

	zone = _system_zone()
	low = zone_to_utc(frappe.utils.get_datetime(start), zone)
	high = zone_to_utc(frappe.utils.get_datetime(end), zone)
	conditions = get_event_conditions(
		"Booking", json.loads(filters) if isinstance(filters, str) else filters or []
	)
	rows = frappe.db.sql(
		f"""select `tabBooking`.name, `tabBooking`.start_utc, `tabBooking`.end_utc, `tabBooking`.status,
			`tabBooking`.resource, `tabBooking`.customer, `tabBooking`.booker_name, r.title as resource_title
		from `tabBooking` left join `tabBooking Resource` r on r.name = `tabBooking`.resource
		where `tabBooking`.start_utc < %(high)s and `tabBooking`.end_utc > %(low)s {conditions}
		order by `tabBooking`.start_utc""",
		{"low": low, "high": high},
		as_dict=True,
	)
	return [calendar_event(row, zone) for row in rows]
