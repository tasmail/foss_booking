"""Rental core, part 1 (no site): the Resource may have no schedule, long bookings are read by overlap, durations of
existing bookings are the booking's own and read in days and hours, and the rental messages are translated."""

import csv
import io

import pytest
from strings import PACKAGE

from foss_booking import rules
from foss_booking.engine import rental
from foss_booking.notify import layout
from foss_booking.notify.layout_texts import STRINGS
from foss_booking.pages import logic as pages_logic


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


def test_a_resource_needs_no_schedule_and_a_person_does():
	rules.check_schedule_chosen("Week")
	rules.check_schedule_chosen("", "Resource")
	rules.check_schedule_chosen(None, "Resource")
	for args in (("",), ("", "Person"), (None, "Person"), ("", "Anything")):  # only a Resource is exempt
		with pytest.raises(rules.RuleError):
			rules.check_schedule_chosen(*args)


def test_the_controller_passes_the_kind():
	assert "check_schedule_chosen(self.schedule, self.kind)" in read(
		"online_booking/doctype/booking_specialist/booking_specialist.py"
	)


def test_bookings_are_read_by_the_overlap_of_their_blocked_range():
	body = read("online_booking/preview.py")
	query = body[body.index("def _bookings") : body.index("def person_schedule")]
	assert '"blocked_start_utc": ["<", high]' in query and '"blocked_end_utc": [">", low]' in query
	assert '"start_utc": ["between"' not in query


def test_every_loader_and_the_load_report_take_the_schedule_through_one_function():
	for path in (
		"booking_core/loader.py",
		"online_booking/preview.py",
		"online_booking/report/load_by_specialist/load_by_specialist.py",
	):
		assert "person_schedule(" in read(path), path
	assert 'frappe.get_doc("Booking Availability Schedule", person.schedule)' not in read(
		"booking_core/loader.py"
	)


def test_a_rental_is_moved_with_its_own_length():
	body = read("booking_core/service.py")
	moved = body[body.index("def _reschedule") : body.index("def reschedule_booking")]
	assert '"duration_minutes", "status"' in moved or '"duration_minutes"]' in moved
	assert "_window(ctx, plan, db_start, minutes)" in moved
	assert '"duration_minutes": ctx.event.duration_minutes' not in moved
	assert "_offered_rental(" in moved and 'booking_mode") == "Rental"' in moved


@pytest.mark.parametrize(
	"minutes,expected",
	[
		(30, "30 min"),
		(90, "90 min"),  # below a day the mail reads as it always did
		(1439, "1439 min"),
		(1440, "1 d"),
		(1500, "1 d 1 h"),
		(2 * 1440 + 90, "2 d 1 h 30 min"),
		(3 * 1440, "3 d"),
		(744 * 60, "31 d"),
	],
)
def test_the_mail_length_reads_in_days_from_a_day_on(minutes, expected):
	assert layout.duration_phrase(minutes, STRINGS["en"]) == expected


def test_the_page_length_reads_in_days_from_a_day_on():
	text = pages_logic.duration_text
	assert [
		text(30, "en"),
		text(90, "en"),
		text(120, "en"),
		text(1440, "en"),
		text(1500, "uk"),
		text(2 * 1440, "ru"),
	] == [
		"30 min",
		"1 h 30 min",
		"2 h",
		"1 d",
		"1 дн 1 год",
		"2 дн",
	]


def test_every_language_has_the_word_for_days():
	for code, words in STRINGS.items():
		assert "{n}" in words["days"], code


def test_every_rental_message_is_translated():
	names = [n for n in dir(rental) if n.startswith("MSG_")]
	assert len(names) >= 10
	for code in ("uk", "ru"):
		rows = {r[0] for r in csv.reader(io.StringIO(read(f"translations/{code}.csv")))}
		for name in names:
			assert getattr(rental, name) in rows, (code, name)


def test_the_event_type_has_a_booking_mode_defaulting_to_appointment():
	import json

	meta = json.loads(read("online_booking/doctype/booking_event_type/booking_event_type.json"))
	field = {f["fieldname"]: f for f in meta["fields"]}["booking_mode"]
	assert field["options"].split("\n") == ["Appointment", "Rental"] and field["default"] == "Appointment"
	order = meta["field_order"]
	assert order.index("booking_mode") < order.index("rental_min_hours") < order.index("rental_max_hours")
	assert order.index("rental_max_hours") < order.index("assignment")
	fields = {f["fieldname"]: f for f in meta["fields"]}
	assert fields["rental_min_hours"]["default"] == "1" and "rental_max_hours" in fields
