"""Rental core, part 2 (no site): the rules of the rental fields of a service, the booking of an interval, and what a
rental is not (collective, public, priced by the service)."""

import types

import pytest
from strings import PACKAGE

from foss_booking import rules
from foss_booking.booking_core import logic
from foss_booking.engine import rental
from foss_booking.engine.rental import RentalError
from foss_booking.online_booking.doctype.booking_event_type.booking_event_type import BookingEventType


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


# --- the shared rule for the product ------------------------------------------------------------------------------


def test_a_rental_error_is_a_rule_error_so_the_desk_and_the_core_show_it():
	assert issubclass(RentalError, rules.RuleError)
	error = RentalError("x", rental.MSG_NO_COLLECTIVE)
	assert error.template == rental.MSG_NO_COLLECTIVE and error.code == "x"


def test_collective_is_forbidden_for_a_rental():
	with pytest.raises(RentalError) as caught:
		rental.check_product("Collective", 1, None, 60)
	assert caught.value.code == "collective"
	assert rental.check_product("Customer chooses", 1, None, 60) == 744
	assert rental.check_product("Round robin", 2, 48, 30) == 48


def test_the_longest_rental_with_its_buffers_must_fit_one_booking():
	assert rental.MAX_BLOCKED_MINUTES == logic.MAX_CELLS * 5 - 5
	assert rental.check_product("Round robin", 1, None, 60, 1440, 1440) == 744  # a day of buffer each side
	with pytest.raises(RentalError) as caught:
		rental.check_product("Round robin", 1, None, 60, 3000, 1000)
	assert caught.value.code == "cap" and caught.value.params["days"] == 33
	rental.check_product("Round robin", 1, 24, 60, 3000, 1000)  # a shorter maximum leaves room


# --- the Event Type controller ---------------------------------------------------------------------------------


def service(frappe, **values):
	base = {
		"booking_mode": "Rental",
		"assignment": "Customer chooses",
		"slot_step_minutes": 60,
		"buffer_before": 0,
		"buffer_after": 0,
		"rental_min_hours": None,
		"rental_max_hours": None,
		"confirm_mode": "Automatic",
		"duration_minutes": 30,
		"name": "crane",
		"item_doctype": "Item",
		"item": "CRANE-1",
		"_new": True,
	}
	doc = BookingEventType(**{**base, **values})
	doc.meta = types.SimpleNamespace(get_label=lambda name: name)
	return doc


def test_a_rental_is_always_approved_by_the_owner_and_gets_a_minimum_duration(frappe, monkeypatch):
	monkeypatch.setattr(frappe.db, "exists", lambda *args, **kwargs: False)
	doc = service(frappe, rental_min_hours=3)
	doc.check_rental()
	assert doc.confirm_mode == "Owner approves" and doc.duration_minutes == 180
	empty = service(frappe)
	empty.check_rental()
	assert empty.rental_min_hours == 1 and empty.duration_minutes == 60


def test_one_item_belongs_to_one_rental_service_only(frappe, monkeypatch):
	monkeypatch.setattr(frappe.db, "exists", lambda *args, **kwargs: True)
	with pytest.raises(RentalError) as caught:
		service(frappe).check_rental()
	assert caught.value.code == "item_used"
	monkeypatch.setattr(frappe.db, "exists", lambda *args, **kwargs: False)
	service(frappe).check_rental()
	service(frappe, item=None).check_rental()  # no Item: nothing to be unique


def test_the_item_check_asks_only_among_rental_services_and_leaves_the_service_itself_out(
	frappe, monkeypatch
):
	asked = []
	monkeypatch.setattr(
		frappe.db, "exists", lambda doctype, filters=None: asked.append((doctype, filters)) or False
	)
	service(frappe).check_rental()
	doctype, filters = asked[-1]
	assert doctype == "Booking Event Type" and filters["booking_mode"] == "Rental"
	assert filters["item"] == "CRANE-1" and filters["name"] == ["!=", "crane"]


def test_the_booking_mode_is_locked_while_there_are_open_bookings(frappe, monkeypatch):
	doc = service(
		frappe, _new=False, booking_mode="Appointment", _before=types.SimpleNamespace(booking_mode="Rental")
	)
	monkeypatch.setattr(frappe.db, "exists", lambda *args, **kwargs: True)
	with pytest.raises(RentalError) as caught:
		doc.check_mode_unchanged()
	assert caught.value.code == "mode_locked"
	monkeypatch.setattr(frappe.db, "exists", lambda *args, **kwargs: False)
	doc.check_mode_unchanged()
	same = service(frappe, _new=False, _before=types.SimpleNamespace(booking_mode="Rental"))
	monkeypatch.setattr(frappe.db, "exists", lambda *args, **kwargs: True)
	same.check_mode_unchanged()  # the mode did not change
	service(frappe, _new=True).check_mode_unchanged()


# --- booking an interval -------------------------------------------------------------------------------------------


def test_book_takes_an_end_and_goes_through_the_shared_check_and_the_rental_engine():
	body = read("booking_core/service.py")
	book = body[body.index("def book(") : body.index("# --- reading a booking")]
	assert "end=None" in book and "_aware(end) if end else None" in book
	once = body[body.index("def _book_once") : body.index("def _recount_daily")]
	assert (
		"_rental_minutes(ctx, start, end)" in once and "_offered_rental(ctx, start, end, now, chosen)" in once
	)
	assert "is_rental or event.confirm_mode" in once  # a rental is always approved by the owner
	assert "MSG_NO_COLLECTIVE" in once and "MSG_END_FOR_APPOINTMENT" in once
	checked = body[body.index("def _rental_minutes") : body.index("def _book_once")]
	assert "rental.check_interval(" in checked and "start_second=bool(local_start.fold)" in checked
	assert "end_second=bool(local_end.fold)" in checked and "ctx.event.rental_min_hours" in checked


def test_a_rental_has_no_daily_limit_and_no_service_price_on_the_booking():
	body = read("booking_core/service.py")
	assert "if not override and not minutes:" in body
	assert (
		'return None if event.booking_mode == "Rental" else event.price' in body
		and "price=_price_snapshot(event)" in body
	)
	assert "_window(ctx, plan, db_start, minutes)" in body[body.index("def _write") : body.index("def book(")]


def test_a_rental_is_not_listed_or_found_by_the_public_pages_yet():
	body = read("pages/service.py")
	assert '"booking_mode": ["!=", "Rental"]' in body
	assert (
		'event.booking_mode == "Rental"' in body[body.index("def get_event") : body.index("def specialists")]
	)


def test_the_reschedule_variable_no_longer_shadows_the_engine_module():
	body = read("booking_core/service.py")
	moved = body[body.index("def _reschedule") : body.index("def reschedule_booking")]
	assert "is_rental" in moved and "\n\trental = " not in moved


@pytest.mark.parametrize("target,before", [("Appointment", "Rental"), ("Rental", "Appointment")])
def test_the_mode_is_locked_in_both_directions_by_every_open_status(frappe, monkeypatch, target, before):
	asked = []
	monkeypatch.setattr(frappe.db, "exists", lambda doctype, filters=None: asked.append(filters) or True)
	doc = service(frappe, _new=False, booking_mode=target, _before=types.SimpleNamespace(booking_mode=before))
	with pytest.raises(RentalError) as caught:
		doc.check_mode_unchanged()
	assert caught.value.code == "mode_locked"
	statuses = asked[-1]["status"][1]
	assert set(statuses) == {"Pending confirmation", "Pending payment", "Confirmed", "Needs attention"}
	assert not {"Cancelled", "Completed", "No-show", "Expired"} & set(statuses)  # the final ones do not lock


def test_the_buffers_of_a_specialists_row_count_for_the_cap(frappe, monkeypatch):
	monkeypatch.setattr(frappe.db, "exists", lambda *args, **kwargs: False)
	row = lambda **values: types.SimpleNamespace(get=lambda name: values.get(name))
	long_buffers = service(frappe, specialists=[row(buffer_before=3000, buffer_after=1000)])
	with pytest.raises(RentalError) as caught:
		long_buffers.check_rental()
	assert caught.value.code == "cap"
	fine = service(frappe, specialists=[row(buffer_before=1440, buffer_after=1440), row()])
	fine.check_rental()
	inherited = service(frappe, buffer_before=3000, buffer_after=1000, specialists=[row()])
	with pytest.raises(RentalError):
		inherited.check_rental()


def test_a_cell_overflow_is_a_translated_booking_error_not_a_value_error():
	body = read("booking_core/service.py")
	assert "def _cap_errors" in body and "raise BookingError(MSG_CAP, days=CAP_DAYS)" in body
	assert (
		body.count("with _cap_errors():") == 3
	)  # the booking write, and the hold clean-up and insert of a moved one
