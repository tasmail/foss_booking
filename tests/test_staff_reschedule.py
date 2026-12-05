"""Staff reschedule and the delete rule of a Booking (the parts that need no site)."""

import io
from types import SimpleNamespace

import pytest
from strings import PACKAGE

from foss_booking.online_booking.doctype.booking.booking import Booking

ACTIONS = (PACKAGE / "booking_core/actions.py").read_text(encoding="utf-8")
FORM = (PACKAGE / "online_booking/doctype/booking/booking.js").read_text(encoding="utf-8")


def trash(status, ignore):
	doc = SimpleNamespace(status=status, flags=SimpleNamespace(ignore_permissions=ignore))
	return Booking.on_trash(doc)


def test_a_person_deletes_only_a_cancelled_or_completed_booking():
	import frappe

	for status in ("Cancelled", "Completed"):
		trash(status, False)
	for status in ("Confirmed", "Pending confirmation", "Needs attention", "No-show", "Expired"):
		with pytest.raises(frappe.ValidationError):
			trash(status, False)


def test_cleanup_code_with_ignore_permissions_is_not_blocked():
	trash("Confirmed", True)


def test_the_reschedule_action_checks_who_may_act_and_uses_the_core():
	body = ACTIONS[ACTIONS.index("def reschedule") : ACTIONS.index("def mark_completed")]
	assert "_own(name)" in body and "service.reschedule_booking(" in body and "override" not in body


def test_the_form_offers_reschedule_for_open_bookings_only():
	block = FORM[FORM.index("if (open.includes") : FORM.index('__("Cancel booking")')]
	assert "booking_core.actions.reschedule" in block and "Reschedule booking" in block


def test_the_delete_message_and_buttons_are_translated():
	import csv

	from strings import PACKAGE as pkg

	for code in ("uk", "ru"):
		rows = {
			r[0]
			for r in csv.reader(
				io.StringIO((pkg / "translations" / f"{code}.csv").read_text(encoding="utf-8"))
			)
		}
		assert (
			"Only a cancelled or completed booking can be deleted." in rows and "Reschedule booking" in rows
		)


def test_the_settings_buttons_show_for_a_booking_manager_or_a_system_manager():
	js = (PACKAGE / "online_booking/doctype/booking_settings/booking_settings.js").read_text(encoding="utf-8")
	role_check = 'frappe.user.has_role("Booking Manager") || frappe.user.has_role("System Manager")'
	for button in ("Preview slots", "Create demo data"):
		before = js[: js.index(f'__("{button}")')]
		assert before.rstrip().rsplit("if (", 1)[1].startswith(role_check), button
	before = js[: js.index('__("E-mail templates")')]  # standard Email Templates: only who may write them
	assert before.rstrip().rsplit("if (", 1)[1].startswith('frappe.model.can_write("Email Template")')
