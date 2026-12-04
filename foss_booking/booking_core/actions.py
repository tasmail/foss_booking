"""Whitelisted Desk actions: the staff "New booking" and the actions of a Booking Specialist on bookings of their own.

A specialist can write only `staff_notes`, the internal note (permlevel 1 on the rest), so these actions check who
may act and then call the core, which saves with `ignore_permissions`. Who may act is decided here, by the Desk
permission of the Booking (`permissions.has_booking_permission`), never by a role name alone.
"""

import frappe
from frappe import _

from foss_booking.booking_core import logic, service
from foss_booking.booking_core.errors import MSG_NO_ZONE, MSG_NOT_PERMITTED, BookingError
from foss_booking.engine.tz import first_instant, load_zone
from foss_booking.permissions import MANAGERS
from foss_booking.rules import parse_datetime
from foss_booking.utils import rule_errors


def _manager():
	if not MANAGERS & set(frappe.get_roles()):
		frappe.throw(_("Only a Booking Manager can do this."), frappe.PermissionError)


def _own(name):
	"""The Booking the user may change: a manager, or a specialist of the booking (Desk permission, with hooks)."""
	doc = frappe.get_doc("Booking", name)
	if not doc.has_permission("write"):
		frappe.throw(_(MSG_NOT_PERMITTED), frappe.PermissionError)
	return doc


@frappe.whitelist(methods=["POST"])
def new_booking(
	event_type, start, booker_name, booker_email, booker_phone=None, specialist=None, notes=None, override=0
):
	"""Staff "New booking" (Booking Manager only), through the same `book()`. `start` is the wall-clock time
	`YYYY-MM-DD HH:MM` in the business time zone. `override` ignores minimum notice, working hours and the daily
	limit; it never ignores the cell table. The booking is Confirmed at once."""
	_manager()
	settings = frappe.get_cached_doc("Booking Settings")
	with rule_errors():
		if not settings.business_time_zone:
			raise BookingError(MSG_NO_ZONE)
		instant = first_instant(load_zone(settings.business_time_zone), parse_datetime(start))
		result = service.book(
			event_type,
			instant,
			{
				"name": booker_name,
				"email": booker_email,
				"phone": booker_phone,
				"notes": notes,
				"language": settings.default_language,
			},
			specialist=specialist,
			source="Staff",
			through="Desk",
			override=bool(int(override)),
		)
	return {"name": result["name"], "status": result["status"]}


@frappe.whitelist(methods=["POST"])
def approve(name):
	"""Approve a booking that waits for the owner (Booking Manager only)."""
	_manager()
	with rule_errors():
		return service.approve_booking(name)


@frappe.whitelist(methods=["POST"])
def cancel(name, reason=None):
	"""Cancel a booking: a manager, or a specialist of that booking."""
	_own(name)
	with rule_errors():
		return service.cancel_booking(name, by="Staff", reason=logic.cap(reason, logic.MAX_REASON))


@frappe.whitelist(methods=["POST"])
def reschedule(name, start):
	"""Move a booking to `start` (wall clock `YYYY-MM-DD HH:MM` in the business time zone): a manager, or a specialist
	of that booking. The core moves it and sends the usual reschedule mail; the rules of the service apply."""
	_own(name)
	settings = frappe.get_cached_doc("Booking Settings")
	with rule_errors():
		if not settings.business_time_zone:
			raise BookingError(MSG_NO_ZONE)
		instant = first_instant(load_zone(settings.business_time_zone), parse_datetime(start))
		result = service.reschedule_booking(name, instant, by="Staff")
	return {"name": result["name"], "status": result["status"], "changed": result["changed"]}


@frappe.whitelist(methods=["POST"])
def mark_completed(name):
	"""Mark a booking that has started as Completed: a manager, or a specialist of that booking."""
	_own(name)
	with rule_errors():
		return service.mark_done(name, logic.COMPLETED)


@frappe.whitelist(methods=["POST"])
def mark_no_show(name):
	"""Mark a booking that has started as No-show: a manager, or a specialist of that booking."""
	_own(name)
	with rule_errors():
		return service.mark_done(name, logic.NO_SHOW)
