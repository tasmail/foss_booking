"""Fill `Booking.created_utc` of the bookings made before the field existed, from `creation` (a wall-clock time of the
system time zone). A row with no `creation` is skipped and keeps a NULL `created_utc`, which the reminder
rule does not treat as "made too late"."""

import frappe

from foss_booking.booking_core import logic


def execute():
	zone = frappe.utils.get_system_timezone()
	for name, creation in frappe.db.sql("select name, creation from `tabBooking` where created_utc is null"):
		created = logic.creation_to_utc(creation, zone)
		if created is not None:  # a row without `creation` stays NULL
			frappe.db.set_value("Booking", name, "created_utc", created, update_modified=False)
