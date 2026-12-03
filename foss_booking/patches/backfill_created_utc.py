"""Fill `Booking.created_utc` of the bookings made before the field existed, from `creation` (a wall-clock time of the
system time zone)."""

import frappe

from foss_booking.booking_core import logic


def execute():
	zone = frappe.utils.get_system_timezone()
	for name, creation in frappe.db.sql("select name, creation from `tabBooking` where created_utc is null"):
		frappe.db.set_value(
			"Booking", name, "created_utc", logic.creation_to_utc(creation, zone), update_modified=False
		)
