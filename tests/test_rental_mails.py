"""Mails and papers of a rental (no site): the stages and kinds, From and Until, the owner's notice with hours and
total, no promise to the customer, no reschedule button, the calendar file of a multi-day interval."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from mail_sample import TOTAL, mail
from strings import PACKAGE

from foss_booking.notify import content, templates
from foss_booking.notify.wording import STRINGS
from foss_booking.reports import logic as reports_logic
from foss_booking.rules import KINDS, LANGUAGES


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
		assert words["from"] in built.rows and words["until"] in built.rows
		assert words["when"] not in built.rows  # not a single date and time
		assert STRINGS[language]["days"].format(n=3) in built.rows[words["duration"]]  # the length in days
		assert words["billed"] not in built.rows  # no hours to the customer
		assert built.rows[words["total"]] == TOTAL  # the total, and the label says it is without VAT
		assert "VAT" in words["total"] or "ПДВ" in words["total"] or "НДС" in words["total"]


def test_the_owner_gets_the_hours_and_a_desk_button_and_the_customer_does_not():
	owner = mail("owner_rental_new")
	assert owner.rows["Billed hours"] == "77" and owner.rows["Total (without VAT)"] == TOTAL
	assert owner.buttons == {"Open in the Desk": "https://example.com/app/booking/SAMPLE"}
	assert "Until" in owner.rows and "From" in owner.rows
	assert "Desk" not in mail("rental_received").text


def test_a_rental_mail_offers_no_reschedule_and_says_nothing_about_a_policy():
	rental = mail("confirmation", rental=True)
	plain = mail("confirmation")
	assert "Reschedule booking" in plain.buttons and "You can cancel or reschedule" in plain.text
	assert "Reschedule booking" not in rental.buttons and "You can cancel or reschedule" not in rental.text
	assert set(rental.buttons) == {"Manage booking", "Cancel booking"}  # the customer can still cancel
	assert set(mail("rental_received").buttons) == {"Manage booking", "Cancel booking"}


def test_a_declined_request_is_neutral_in_words_and_red_in_tone():
	built = mail("rental_declined")
	assert "declined" in built.subject.lower() and templates.indicator("rental_declined") == "red"
	assert not built.buttons and "confirmed" not in built.text.lower().replace("nothing", "")


def test_an_ordinary_booking_summary_is_unchanged():
	plain = mail("confirmation")
	assert "Date and time" in plain.rows and "From" not in plain.rows and "Until" not in plain.rows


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
	assert not templates.DATA_KINDS & {
		"rental_received",
		"rental_declined",
		"owner_rental_new",
	}  # with a summary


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
	)  # only the owner sees the hours


def test_a_rental_names_its_unit_a_machine_everywhere_and_an_appointment_a_resource():
	for language, word, old in (
		("en", "Machine", "Resource"),
		("uk", "Техніка", "Ресурс"),
		("ru", "Техника", "Ресурс"),
	):
		rental = mail("rental_received", language, rental=True)
		assert word in rental.rows and old not in rental.rows
	assert "Resource" in mail("confirmation", "en").rows and "Machine" not in mail("confirmation", "en").rows
	assert STRINGS["uk"]["label"]["machine"] == "Техніка" and STRINGS["ru"]["label"]["machine"] == "Техника"
	macros = read("templates/booking/_macros.html")
	assert '_("Machine") if view.rental else' in macros  # the result and manage pages
	slip = read("online_booking/print_format/booking_confirmation_slip/booking_confirmation_slip.json")
	assert '_(\\"Machine\\" if s.rental else \\"Resource\\", s.lang)' in slip
	assert '"rental": event.booking_mode == "Rental"' in read("reports/printing.py")
	assert 'frm.set_df_property("resource", "label", __("Machine"))' in read(
		"online_booking/doctype/booking/booking.js"
	)


def test_the_declined_mail_shows_the_period_so_it_shows_the_amount_and_the_other_mails_do_not():
	assert content.AMOUNT_KINDS == {"rental_received", "confirmation", "rental_declined", "owner_rental_new"}
	for language in LANGUAGES:
		words = STRINGS[language]["label"]
		for kind in ("rental_received", "confirmation", "rental_declined"):
			rows = mail(kind, language, rental=True).rows
			assert words["from"] in rows and words["until"] in rows  # the period is there ...
			assert rows[words["total"]] == TOTAL  # ... so is the amount
		for kind in ("cancelled", "rental_expired", "reminder", "rescheduled", "manage_link"):
			assert words["total"] not in mail(kind, language, rental=True).rows
		assert words["total"] not in mail("confirmation", language).rows  # an appointment has no amount


class Fields:
	"""What `frappe.db.get_value(doctype, name, field)` returns in the tests below."""

	def __init__(self, frappe, monkeypatch):
		self.frappe = frappe
		monkeypatch.setattr(
			frappe,
			"utils",
			SimpleNamespace(
				flt=float,
				get_datetime=lambda value: value,
				# the symbol first (the Currency record's, else the code), the default number format of a site
				fmt_money=lambda amount, currency=None: (
					f"{ {'UAH': chr(0x20B4)}.get(currency, currency) } {amount:,.2f}"
				),
			),
			raising=False,
		)

	def put(self, doctype, name, **fields):
		for field, value in fields.items():
			self.frappe.values[(doctype, name, field)] = value


def booking(**links):
	"""A Booking as the sender reads it: its links to an order line by name."""
	return SimpleNamespace(get=lambda name: links.get(name))


def test_the_amount_of_a_rental_mail_is_the_net_amount_of_its_order_line(frappe, monkeypatch):
	"""The Quotation line (cart, request, decline) and, once there is a submitted one, the Sales Order line: the numbers
	the shop shows, pricing rules and tiers included, without the VAT of a tax row included in the rate (`net_amount`,
	not the gross `amount`); the Booking's own snapshot is never taken when a line exists."""
	from foss_booking.notify import send

	fields = Fields(frappe, monkeypatch)
	fields.put("Quotation Item", "QI-1", net_amount=1200.5, amount=1440.6)
	fields.put("Quotation", "QTN-1", currency="UAH", docstatus=0)
	fields.put("Sales Order Item", "SI-1", net_amount=1000, amount=1200)
	fields.put("Sales Order", "SO-1", currency="UAH", docstatus=1)
	event = SimpleNamespace()
	request = booking(quotation="QTN-1", quotation_item="QI-1")
	assert send._amount_text(request, event) == "\u20b4 1,200.50"
	approved = booking(quotation="QTN-1", quotation_item="QI-1", sales_order="SO-1", sales_order_item="SI-1")
	assert send._amount_text(approved, event) == "\u20b4 1,000.00"  # the order's line wins over the request's
	fields.put("Sales Order Item", "SI-1", net_amount=0)
	assert send._amount_text(approved, event) == ""  # nothing to pay: no row of zero


def test_a_sales_order_that_is_not_submitted_is_not_the_order_yet(frappe, monkeypatch):
	"""A draft Sales Order can still be edited (here: a rate), a cancelled one is no order: the Quotation line is the
	amount then, also for a Quotation that was Set as Lost (the decline mail)."""
	from foss_booking.notify import send

	fields = Fields(frappe, monkeypatch)
	fields.put("Quotation Item", "QI-1", net_amount=1200.5)
	fields.put("Quotation", "QTN-1", currency="UAH", docstatus=1, status="Lost")
	fields.put("Sales Order Item", "SI-1", net_amount=777)
	declined = booking(quotation="QTN-1", quotation_item="QI-1", sales_order="SO-1", sales_order_item="SI-1")
	for docstatus in (0, 2):
		fields.put("Sales Order", "SO-1", currency="UAH", docstatus=docstatus)
		assert send._amount_text(declined, SimpleNamespace()) == "\u20b4 1,200.50", docstatus
	fields.put("Sales Order", "SO-1", currency="UAH", docstatus=1)
	assert send._amount_text(declined, SimpleNamespace()) == "\u20b4 777.00"


def test_a_rental_without_an_order_line_shows_the_price_it_stored_at_the_request(frappe, monkeypatch):
	from foss_booking.notify import send
	from foss_booking.rental import rates

	Fields(frappe, monkeypatch)
	monkeypatch.setattr(
		rates,
		"stored_price",
		lambda booking, event: SimpleNamespace(quote=SimpleNamespace(net=450), currency="EUR"),
	)
	staff = booking()
	assert send._amount_text(staff, SimpleNamespace()) == "EUR 450.00"
	monkeypatch.setattr(rates, "stored_price", lambda booking, event: None)
	assert send._amount_text(staff, SimpleNamespace()) == ""


def summary_rows(frappe, monkeypatch, kind, language, mode="Rental", net_amount=1200.5):
	"""The rows (label -> value) of `send._summary` for a made-up Booking on a Quotation line, read through the fake."""
	from foss_booking.notify import send

	fields = Fields(frappe, monkeypatch)
	fields.put("Quotation Item", "QI-1", net_amount=net_amount)
	fields.put("Quotation", "QTN-1", currency="UAH", docstatus=0)
	docs = {
		("Booking Offer", "OFF-1"): SimpleNamespace(
			booking_mode=mode,
			location_type="",
			location_text="",
			rental_min_hours=1,
			get=lambda name, default=None: {"title": "Crane"}.get(name, default),
		),
		("Booking Resource", "RES-1"): SimpleNamespace(get=lambda name, default=None: "Machine 1"),
	}
	monkeypatch.setattr(frappe, "get_cached_doc", lambda doctype, name=None: docs[(doctype, name)])
	start = datetime(2027, 3, 1, 8, 0)
	values = {
		"offer": "OFF-1",
		"quotation": "QTN-1",
		"quotation_item": "QI-1",
		"location_snapshot": "",
		"start_utc": start,
		"end_utc": start + timedelta(hours=5),
		"duration_minutes": 300,
		"public_id": "x7k2m9qa4wzd",
		"rental_billable_hours": 5,
		"owner_pending_since": None,
		"hold_expires_at": None,
	}
	doc = SimpleNamespace(**values, get=lambda name: values.get(name))
	rows = send._summary(doc, kind, language, ["Machine 1"], ("Europe/Kyiv", "Europe/Kyiv"))
	return {label: value for label, value, _href in rows}


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_summary_of_a_rental_mail_has_the_total_row_with_the_amount_of_the_order_line(
	frappe, monkeypatch, language
):
	total = STRINGS[language]["label"]["total"]
	for kind in sorted(content.AMOUNT_KINDS):
		assert summary_rows(frappe, monkeypatch, kind, language)[total] == "\u20b4 1,200.50", kind
	for kind in ("cancelled", "rental_expired", "reminder", "rescheduled", "manage_link"):
		assert total not in summary_rows(frappe, monkeypatch, kind, language), kind
	assert total not in summary_rows(frappe, monkeypatch, "rental_received", language, net_amount=0)
	for kind in ("confirmation", "owner_new"):  # an appointment has no amount
		assert total not in summary_rows(frappe, monkeypatch, kind, language, mode="Appointment"), kind


def test_the_summary_shows_the_billed_hours_to_the_owner_only(frappe, monkeypatch):
	billed = STRINGS["en"]["label"]["billed"]
	assert summary_rows(frappe, monkeypatch, "owner_rental_new", "en")[billed] == "5"
	assert billed not in summary_rows(frappe, monkeypatch, "rental_received", "en")


def place_row(frappe, monkeypatch, snapshot, language, own="Our studio", location_type="In person"):
	"""The place row of the summary of a made-up Booking whose Offer has the place text `own`, translated to Ukrainian."""
	from foss_booking.notify import send
	from foss_booking.notify.wording import STRINGS

	Fields(frappe, monkeypatch)  # frappe.utils of the fake
	offer = SimpleNamespace(
		booking_mode="Appointment",
		location_type=location_type,
		location_text=own,
		get=lambda name, default=None: {
			"title": "Consultation",
			"translations": [SimpleNamespace(language="uk", field="location_text", text="Наша студія")],
			"location_text": own,
		}.get(name, default),
	)
	docs = {("Booking Offer", "OFF-1"): offer, ("Booking Resource", "RES-1"): SimpleNamespace()}
	monkeypatch.setattr(frappe, "get_cached_doc", lambda doctype, name=None: docs[(doctype, name)])
	start = datetime(2027, 3, 1, 8, 0)
	doc = SimpleNamespace(
		offer="OFF-1",
		location_snapshot=snapshot,
		start_utc=start,
		end_utc=start + timedelta(hours=1),
		duration_minutes=60,
		public_id="x7k2m9qa4wzd",
	)
	rows = send._summary(doc, "owner_new", language, ["Anna"], ("Europe/Kyiv", "Europe/Kyiv"))
	labels = STRINGS[language]["label"]
	return {label: value for label, value, _href in rows}.get(labels["place"])


def test_the_place_of_a_summary_is_the_translation_of_the_offers_place_text(frappe, monkeypatch):
	assert place_row(frappe, monkeypatch, "Our studio", "uk") == "Наша студія"  # a translation row
	assert place_row(frappe, monkeypatch, "Our studio", "en") == "Our studio"  # no row: the plain text
	changed = place_row(frappe, monkeypatch, "Old office", "uk")
	assert changed == "Old office"  # the owner changed the place after the booking
	assert place_row(frappe, monkeypatch, "https://meet.example/x", "uk", own="Our studio") == (
		"https://meet.example/x"
	)


def test_a_video_link_is_never_translated(frappe, monkeypatch):
	shown = place_row(frappe, monkeypatch, "Our studio", "uk", location_type="Video link")
	assert shown == "Our studio"  # the snapshot of a video room, even when it equals the place text
