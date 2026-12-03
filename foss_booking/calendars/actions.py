"""The Desk button "Test connection" of a Booking Calendar Connection (Booking Manager only)."""

import frappe
from frappe import _

from foss_booking.calendars.netguard import MSG_SKIPPED
from foss_booking.calendars.provider import provider_for
from foss_booking.permissions import MANAGERS

MSG_TEST_OK = "The calendar was read: {events} events, {busy} busy periods in the next weeks."
MSG_NOT_BUILT = "This kind of connection is not available yet."


@frappe.whitelist(methods=["POST"])
def test_connection(name):
	"""Fetch the calendar of a connection without storing anything and tell the manager what happened. The answer
	holds a fixed text and numbers, never the address."""
	if not MANAGERS & set(frappe.get_roles()):
		frappe.throw(_("Only a Booking Manager can do this."), frappe.PermissionError)
	provider = provider_for(frappe.db.get_value("Booking Calendar Connection", name, "provider"))
	if provider is None:
		frappe.throw(_(MSG_NOT_BUILT))
	result = provider.test(name)
	if not result["ok"]:
		from foss_booking.calendars.netguard import message_for

		return {"ok": False, "message": _(message_for(result["code"]))}
	message = _(MSG_TEST_OK).format(events=result["events"], busy=result["busy"])
	if result["ignored"]:
		message += " " + _(MSG_SKIPPED).format(count=result["ignored"])
	return {"ok": True, "message": message}
