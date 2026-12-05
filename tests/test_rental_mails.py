"""Mails and papers of a rental (no site): the stages and kinds, From and Until, the owner's notice with hours and
total, no promise to the customer, no reschedule button, the calendar file of a multi-day interval."""

from datetime import datetime, timezone

import pytest
from strings import PACKAGE

from foss_booking.notify import content, layout
from foss_booking.notify.layout_texts import STRINGS
from foss_booking.notify.sample import sample_mail
from foss_booking.reports import logic as reports_logic
from foss_booking.rules import KINDS, LANGUAGES

FIXED = {
	"business_name": "Acme Studio",
	"contact_email": "hello@example.com",
	"footer_text": "Open Monday to Friday",
	"zone": "Europe/Kyiv",
	"now": datetime(2027, 2, 26, 12, 0, tzinfo=timezone.utc),
}


def mail(kind, language="en", **extra):
	return sample_mail(kind, language, **{**FIXED, **extra})


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


def test_the_stages_of_a_rental_have_their_own_kinds_and_every_other_stage_is_the_same():
	assert content.stage_kinds("waiting", True) == ("rental_received", "owner_rental_new")
	assert content.stage_kinds("confirmed", True) == ("confirmation", "owner_new")  # nothing to decide
	assert content.stage_kinds("declined", True) == ("rental_declined", "owner_cancelled")
	assert content.stage_kinds("waiting", False) == ("owner_new",)
	assert (
		content.stage_kinds("declined", False) == content.STAGES["cancelled"]
	)  # not a rental: a plain cancel
	for stage in ("hold", "approved", "cancelled", "rescheduled", "manage", "reminder", "attention"):
		assert content.stage_kinds(stage, True) == content.stage_kinds(stage, False) == content.STAGES[stage]


def test_the_new_kinds_are_known_everywhere():
	for kind in ("rental_received", "rental_declined", "owner_rental_new"):
		assert kind in KINDS and kind in content.AUDIENCES
	assert content.AUDIENCES["owner_rental_new"] == (content.STAFF,)
	assert (
		content.ICS_METHODS["owner_rental_new"] == "REQUEST" and "rental_received" not in content.ICS_METHODS
	)
	assert content.booker_may_receive(
		"rental_received", "Pending confirmation", None
	)  # the address is confirmed
	assert not content.booker_may_receive(
		"rental_received", "Pending confirmation", datetime.now(timezone.utc)
	)


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_rental_summary_says_from_and_until_and_a_request_promises_nothing(language):
	words = STRINGS[language]["label"]
	for kind in ("rental_received", "confirmation"):
		built = mail(kind, language, rental=True)
		assert f"{words['from']}: " in built.text and f"{words['until']}: " in built.text
		assert words["when"] + ":" not in built.text  # not a single date and time
		assert STRINGS[language]["days"].format(n=3) in built.text  # the length in days
		assert (
			words["total"] not in built.text and words["billed"] not in built.text
		)  # no price to the customer
		assert "VAT" not in built.text and "ПДВ" not in built.text and "НДС" not in built.text


def test_the_owner_gets_the_hours_the_total_and_a_desk_button_and_the_customer_does_not():
	owner = mail("owner_rental_new")
	assert "Billed hours: 77" in owner.text and "Total (without VAT): 539 000 UAH" in owner.text
	assert "Open in the Desk: https://example.com/app/booking/SAMPLE" in owner.text
	assert "Until:" in owner.text and "From:" in owner.text
	assert "Desk" not in mail("rental_received").text


def test_a_rental_mail_offers_no_reschedule_and_says_nothing_about_a_policy():
	rental = mail("confirmation", rental=True)
	plain = mail("confirmation")
	assert "Reschedule booking" in plain.text and "You can cancel or reschedule" in plain.text
	assert "Reschedule booking" not in rental.text and "You can cancel or reschedule" not in rental.text
	assert (
		"Cancel booking" in rental.text and "Manage booking" in rental.text
	)  # the customer can still cancel
	assert (
		"Cancel booking" in mail("rental_received").text and "Reschedule" not in mail("rental_received").text
	)


def test_a_declined_request_is_neutral_in_words_and_red_in_tone():
	built = mail("rental_declined")
	assert "declined" in built.subject.lower() and "fb-accent-danger" in built.html
	assert "Manage booking" not in built.text and "confirmed" not in built.text.lower().replace("nothing", "")


def test_an_ordinary_booking_summary_is_unchanged():
	plain = mail("confirmation")
	assert "Date and time:" in plain.text and "From:" not in plain.text and "Until:" not in plain.text


def test_the_calendar_file_of_a_multi_day_rental_ends_when_the_rental_ends_and_keeps_its_identity():
	from foss_booking.engine.ics import write_ics

	start = datetime(2027, 3, 1, 8, 0, tzinfo=timezone.utc)
	end = datetime(2027, 3, 4, 13, 0, tzinfo=timezone.utc)
	kwargs = {
		"uid": "abc123@site",
		"start": start,
		"end": end,
		"stamp": start,
		"summary": "Crane",
		"organizer": ("Acme", "hello@example.com"),
		"location": "",
		"description": "",
		"attendees": [],
	}
	first = write_ics(content.build_event("confirmation", sequence=0, **kwargs))
	moved = write_ics(
		content.build_event("rescheduled", sequence=1, **{**kwargs, "start": start, "end": end})
	)
	assert "DTSTART:20270301T080000Z" in first and "DTEND:20270304T130000Z" in first
	assert "UID:abc123@site" in first and "SEQUENCE:0" in first
	assert "UID:abc123@site" in moved and "SEQUENCE:1" in moved  # the same event, a newer version
	staff = write_ics(content.build_event("owner_rental_new", sequence=0, tentative=True, **kwargs))
	assert "STATUS:TENTATIVE" in staff and "DTEND:20270304T130000Z" in staff


def test_the_booking_core_marks_a_staff_cancel_of_a_waiting_request_as_declined():
	core = read("booking_core/service.py")
	cancel = core[core.index("def cancel_booking") : core.index("def mark_done")]
	assert (
		"waiting = logic.awaits_owner(doc.status, doc.hold_expires_at, doc.owner_pending_since)" in cancel
		and 'if waiting and by == "Staff":' in cancel
	)
	assert "notify.after_cancel(name, declined=bool(declined))" in cancel
	send = read("notify/send.py")
	assert 'notify(name, "declined" if declined else "cancelled")' in send
	assert "content.stage_kinds(stage, rental)" in send


def test_the_customer_cannot_move_a_rental_and_the_slip_and_reports_show_the_interval():
	page = read("pages/service.py")
	assert 'can_move = (\n\t\tevent.booking_mode != "Rental"' in page
	slip = read("reports/printing.py")
	assert "billed_hours" in slip and "the date too" in slip
	html = read("online_booking/print_format/booking_confirmation_slip/booking_confirmation_slip.json")
	assert "Billed hours" in html
	listing = read("online_booking/report/booking_list/booking_list.py")
	assert '"end": data.local_text(r.end_utc, zone)' in listing


def test_the_day_list_shows_the_date_of_the_end_of_a_long_rental():
	assert reports_logic.time_text("2027-03-01 10:00", "2027-03-01 12:00") == "10:00-12:00"
	assert reports_logic.time_text("2027-03-01 10:00", "2027-03-04 12:00") == "10:00 - 04.03 12:00"
	assert reports_logic.time_text("2027-03-01 22:00", "2027-03-02 02:00") == "22:00 - 02.03 02:00"
	assert reports_logic.time_text("2027-03-01 10:00", "2027-03-02 00:00") == "10:00-00:00"
	assert (
		reports_logic.time_text("2027-03-28 23:30", "2027-03-29 00:00") == "23:30-00:00"
	)  # as it always was


def test_the_desk_form_shows_the_billed_hours_of_a_rental_only():
	import json

	meta = json.loads(read("online_booking/doctype/booking/booking.json"))
	field = {f["fieldname"]: f for f in meta["fields"]}["billed_hours"]
	assert (
		field["is_virtual"] == 1
		and field["read_only"] == 1
		and field["depends_on"] == "eval:doc.billed_hours"
	)
	body = read("online_booking/doctype/booking/booking.py")
	assert 'if mode != "Rental":' in body and "billable_hours(self.duration_minutes, minimum or 1)" in body
	assert layout.BOOKING_KINDS >= {"rental_received", "rental_declined", "owner_rental_new"}


def test_the_reports_and_the_slip_see_a_rental_that_is_on_during_the_range():
	assert "overlap=True" in read("online_booking/report/load_by_resource/load_by_resource.py")
	assert "overlap=True" in read("online_booking/report/upcoming_day_list/upcoming_day_list.py")
	data = read("reports/data.py")
	assert (
		"b.end_utc > %(low)s" in data and "t.booking_mode = 'Rental'" in data
	)  # only a rental is on all its days
	assert "logic.runs_over_days(" in read("reports/printing.py")


def test_the_customer_calendar_description_offers_no_reschedule_for_a_rental():
	links = {"cancel_link": "https://x/c", "reschedule_link": "https://x/r"}
	rental = content.ics_description("Text", "en", links, can_move=False)
	assert "Cancel: https://x/c" in rental and "Reschedule" not in rental and "https://x/r" not in rental
	assert "Reschedule: https://x/r" in content.ics_description("Text", "en", links)
	assert "Перенести" not in content.ics_description("Текст", "uk", links, can_move=False)
	send = read("notify/send.py")
	assert "can_move=not rental" in send and "content.invite_is_tentative(doc.status, kind)" in send


def test_the_owner_invitation_of_a_waiting_request_is_tentative():
	for kind in ("owner_new", "owner_rental_new"):
		assert content.invite_is_tentative("Pending confirmation", kind)
		assert not content.invite_is_tentative("Confirmed", kind)
	assert not content.invite_is_tentative("Pending confirmation", "confirmation")


def test_only_a_range_past_the_midnight_shows_the_date_of_its_end():
	dt = datetime
	assert not reports_logic.runs_over_days(dt(2027, 3, 1, 23, 30), dt(2027, 3, 2, 0, 0))
	assert not reports_logic.runs_over_days(dt(2027, 3, 1, 10, 0), dt(2027, 3, 1, 12, 0))
	assert reports_logic.runs_over_days(
		dt(2027, 3, 1, 0, 0), dt(2027, 3, 2, 0, 0)
	)  # exactly 24 h: not "00:00-00:00"
	assert reports_logic.time_text("2027-03-01 00:00", "2027-03-02 00:00") == "00:00 - 02.03 00:00"
	assert reports_logic.runs_over_days(dt(2027, 3, 1, 8, 0), dt(2027, 3, 4, 13, 0))
	assert reports_logic.runs_over_days(dt(2027, 3, 1, 23, 30), dt(2027, 3, 2, 0, 30))
	assert 'if rental and kind == "owner_rental_new":' in read(
		"notify/send.py"
	)  # only the owner sees the total


def test_a_rental_names_its_unit_a_machine_everywhere_and_an_appointment_a_resource():
	for language, word, old in (
		("en", "Machine:", "Resource:"),
		("uk", "Техніка:", "Майстер або техніка:"),
		("ru", "Техника:", "Мастер или техника:"),
	):
		rental = mail("rental_received", language, rental=True)
		assert word in rental.text and old not in rental.text
	assert (
		"Resource:" in mail("confirmation", "en").text and "Machine:" not in mail("confirmation", "en").text
	)
	assert STRINGS["uk"]["label"]["machine"] == "Техніка" and STRINGS["ru"]["label"]["machine"] == "Техника"
	macros = read("templates/booking/_macros.html")
	assert '_("Machine") if view.rental else' in macros  # the result and manage pages
	slip = read("online_booking/print_format/booking_confirmation_slip/booking_confirmation_slip.json")
	assert '_(\\"Machine\\" if s.rental else \\"Resource\\", s.lang)' in slip
	assert '"rental": event.booking_mode == "Rental"' in read("reports/printing.py")
	assert 'frm.set_df_property("resource", "label", __("Machine"))' in read(
		"online_booking/doctype/booking/booking.js"
	)
