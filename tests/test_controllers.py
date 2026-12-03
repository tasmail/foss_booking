import importlib
from datetime import datetime, timedelta

import pytest
from helpers import Row

from foss_booking import permissions, utils


def controller(folder, cls):
	return getattr(importlib.import_module(f"foss_booking.online_booking.doctype.{folder}.{folder}"), cls)


def rows(*items):
	return [Row(item) for item in items]


def make(folder, cls, **values):
	return controller(folder, cls)(**values)


def refused(frappe, doc, expect=None):
	with pytest.raises(frappe.ValidationError) as caught:
		doc.validate()
	assert expect is None or expect in str(caught.value)
	return str(caught.value)


# --- utils -------------------------------------------------------------------------------------------------------


def test_a_rule_error_is_translated_then_formatted(frappe):
	from foss_booking.rules import MSG_CELL, RuleError

	frappe.translated["{field} must be a multiple of {cell} minutes."] = "{field} кратне {cell}."
	with pytest.raises(frappe.ValidationError) as caught, utils.rule_errors():
		raise RuleError(MSG_CELL, field="Крок", cell=5)
	assert str(caught.value) == "Крок кратне 5."


def test_the_slug_is_made_from_the_title_before_naming(frappe):
	doc = make("booking_specialist", "BookingSpecialist", title="Консультація")
	doc.before_naming()
	assert doc.slug == "konsultatsiia"
	doc = make("booking_specialist", "BookingSpecialist", title="???")
	with pytest.raises(frappe.ValidationError):
		doc.before_naming()
	doc = make("booking_specialist", "BookingSpecialist", title="Anna", slug="Bad Slug")
	with pytest.raises(frappe.ValidationError):
		doc.before_naming()
	assert utils.label(doc, "capacity") == "Capacity"


# --- settings ----------------------------------------------------------------------------------------------------


def settings(**extra):
	values = {
		"enabled": 0,
		"business_time_zone": "Europe/Kyiv",
		"public_route": "book",
		"languages_offered": rows({"language": "uk"}, {"language": "ru"}, {"language": "en"}),
		"default_language": "uk",
		"slot_step_minutes": 30,
		"buffer_before": 0,
		"buffer_after": 5,
		"reminder_offsets": rows({"minutes_before": 1440}, {"minutes_before": 120}),
		"email_texts": rows({"kind": "reminder", "language": "uk"}),
		"embed_allowed_origins": rows({"origin": "https://example.com"}),
	}
	return make("booking_settings", "BookingSettings", **{**values, **extra})


def test_valid_settings_pass(frappe):
	settings().validate()
	settings(business_time_zone=None).validate()  # a closed site may still lack the zone


@pytest.mark.parametrize(
	"change",
	[
		{"enabled": 1, "business_time_zone": None},
		{"business_time_zone": "Mars/Olympus"},
		{"languages_offered": []},
		{"languages_offered": rows({"language": "de"})},
		{"default_language": "en", "languages_offered": rows({"language": "uk"})},
		{"slot_step_minutes": 7},
		{"slot_step_minutes": 0},
		{"buffer_after": 3},
		{"min_notice_minutes": -1},
		{"retention_months": -1},
		{"reminder_offsets": rows({"minutes_before": 120}, {"minutes_before": 120})},
		{"email_texts": rows({"kind": "x", "language": "uk"})},
		{"embed_allowed_origins": rows({"origin": "https://a.example/path"})},
	],
)
def test_invalid_settings_are_refused(frappe, change):
	refused(frappe, settings(**change))


# --- schedule ----------------------------------------------------------------------------------------------------


def schedule(weekly=(), **extra):
	return make(
		"booking_availability_schedule",
		"BookingAvailabilitySchedule",
		time_zone="Europe/Kyiv",
		weekly=rows(*[{"weekday": d, "from_time": a, "to_time": b} for d, a, b in weekly]),
		**extra,
	)


def test_a_weekday_schedule_passes_and_closed_day_times_are_cleared(frappe):
	closed = Row({"date": "2027-01-04", "unavailable": 1, "from_time": "11:52:53", "to_time": "11:52:53"})
	doc = schedule(
		[("Monday", "09:00:00", "17:00:00")],
		overrides=[closed, Row({"date": "2027-01-05", "from_time": "10:00:00", "to_time": "12:00:00"})],
	)
	doc.validate()
	assert closed.from_time is None and closed.to_time is None


def test_schedule_errors_are_refused_with_the_weekday_translated(frappe):
	frappe.translated["Monday"] = "Понеділок"
	overlap = [("Monday", "09:00:00", "12:00:00"), ("Monday", "11:00:00", "13:00:00")]
	assert "Понеділок" in refused(frappe, schedule(overlap))
	refused(frappe, schedule([("Monday", "22:00:00", "02:00:00")]))
	refused(frappe, schedule([("Monday", "09:00:00", "09:00:00")]))
	refused(frappe, make("booking_availability_schedule", "BookingAvailabilitySchedule", time_zone="Nowhere"))
	conflict = [
		Row({"date": "2027-01-04", "unavailable": 1}),
		Row({"date": "2027-01-04", "from_time": "09:00:00", "to_time": "10:00:00"}),
	]
	refused(frappe, schedule(overrides=conflict))


# --- specialist --------------------------------------------------------------------------------------------------


def specialist(**extra):
	values = {"title": "Anna", "slug": "anna", "schedule": "Weekdays", "capacity": 1}
	return make("booking_specialist", "BookingSpecialist", **{**values, **extra})


def test_a_specialist_needs_one_schedule_a_seat_and_sane_time_off(frappe):
	specialist().validate()
	specialist(
		time_off=rows({"from_datetime": datetime(2027, 1, 5, 9), "to_datetime": "2027-01-05 10:00:00"})
	).validate()
	refused(frappe, specialist(schedule=None))
	refused(frappe, specialist(capacity=0))
	refused(
		frappe,
		specialist(
			time_off=rows({"from_datetime": "2027-01-05 10:00:00", "to_datetime": "2027-01-05 09:00:00"})
		),
	)


# --- event type --------------------------------------------------------------------------------------------------


def event_type(frappe, **extra):
	frappe.values[("Booking Specialist", "anna", "capacity")] = 1
	frappe.values[("Booking Specialist", "boris", "capacity")] = 1
	frappe.values[("Booking Specialist", "room", "capacity")] = 3
	values = {
		"title": "Consultation",
		"slug": "consultation",
		"duration_minutes": 30,
		"slot_step_minutes": 30,
		"buffer_before": 0,
		"buffer_after": 10,
		"assignment": "Customer chooses",
		"specialists": rows({"specialist": "anna"}),
	}
	return make("booking_event_type", "BookingEventType", **{**values, **extra})


def test_a_valid_service_gets_its_route(frappe):
	doc = event_type(frappe)
	doc.validate()
	assert doc.route == "book/consultation"
	event_type(
		frappe, assignment="Round robin", specialists=rows({"specialist": "anna"}, {"specialist": "room"})
	).validate()
	event_type(
		frappe, assignment="Collective", specialists=rows({"specialist": "anna"}, {"specialist": "boris"})
	).validate()


def test_a_new_service_inherits_the_settings_defaults_for_empty_rule_fields(frappe):
	for field, value in (("min_notice_minutes", 60), ("horizon_days", 60), ("slot_step_minutes", 30)):
		frappe.values[("Booking Settings", "Booking Settings", field)] = value
	doc = event_type(frappe, _new=True, slot_step_minutes=None, min_notice_minutes=None, horizon_days=0)
	doc.validate()
	assert doc.slot_step_minutes == 30 and doc.min_notice_minutes == 60 and doc.horizon_days == 0
	old = event_type(frappe, min_notice_minutes=None)
	old.validate()
	assert old.min_notice_minutes is None  # an existing service is never changed behind the owner's back


@pytest.mark.parametrize(
	"change",
	[
		{"duration_minutes": 33},
		{"duration_minutes": 0},
		{"slot_step_minutes": 7},
		{"buffer_before": 3},
		{"buffer_after": 7},
		{"specialists": rows({"specialist": "anna", "buffer_after": 3})},
		{"assignment": "Collective", "specialists": rows({"specialist": "anna"})},
		{"assignment": "Collective", "specialists": rows({"specialist": "anna"}, {"specialist": "room"})},
		{"assignment": "Round robin", "specialists": rows({"specialist": "anna"}, {"specialist": "anna"})},
		{"is_published": 1, "specialists": []},
	],
)
def test_invalid_services_are_refused(frappe, change):
	refused(frappe, event_type(frappe, **change))


def test_the_event_type_slug_is_prepared_before_naming(frappe):
	doc = make("booking_event_type", "BookingEventType", title="Deep tissue")
	doc.before_naming()
	assert doc.slug == "deep-tissue"


# --- booking -----------------------------------------------------------------------------------------------------


def test_a_booking_is_named_from_a_random_public_id(frappe):
	doc = make("booking", "Booking")
	doc.before_naming()
	doc.autoname()
	assert len(doc.public_id) == 12 and doc.name == f"BKG-{doc.public_id}"
	again = make("booking", "Booking", public_id="abcdefghijkl")
	again.before_naming()
	again.autoname()
	assert again.name == "BKG-abcdefghijkl"


def test_a_booking_is_checked_for_its_times(frappe):
	start = datetime(2027, 1, 4, 8)
	make("booking", "Booking", start_utc=start, end_utc=start + timedelta(minutes=30), seat=1).validate()
	make("booking", "Booking").validate()
	refused(frappe, make("booking", "Booking", start_utc=start, end_utc=start))
	refused(
		frappe,
		make("booking", "Booking", start_utc=str(start), end_utc=str(start + timedelta(minutes=30)), seat=0),
	)


# --- permissions -------------------------------------------------------------------------------------------------


def test_managers_see_everything_and_have_no_extra_condition(frappe):
	for role in ("Booking Manager", "System Manager"):
		frappe.roles[:] = [role]
		assert permissions.booking_query_conditions("u") == ""
		assert permissions.specialist_query_conditions("u") == ""
		assert permissions.schedule_query_conditions("u") == ""
		assert permissions.has_booking_permission(Row()) is None
		assert permissions.has_specialist_permission(Row()) is None
		assert permissions.has_schedule_permission(Row()) is None


def test_a_specialist_is_limited_to_the_records_of_the_specialists_of_their_user(frappe):
	frappe.roles[:] = ["Booking Specialist"]
	frappe.session.user = "anna@example.test"
	frappe.rows["Booking Specialist"] = [
		{"name": "anna", "schedule": "Weekdays"},
		{"name": "anna2", "schedule": None},
	]
	condition = permissions.booking_query_conditions()
	assert "`tabBooking`.`specialist` in ('anna', 'anna2')" in condition
	assert "tabBooking Specialist Row" in condition and "r.`specialist` in ('anna', 'anna2')" in condition
	assert permissions.specialist_query_conditions() == "`tabBooking Specialist`.`user` = 'anna@example.test'"
	assert (
		permissions.schedule_query_conditions() == "`tabBooking Availability Schedule`.`name` in ('Weekdays')"
	)
	mine = Row({"specialist": "anna", "specialist_rows": []})
	other = Row({"specialist": "boris", "specialist_rows": []})
	shared = Row({"specialist": "boris", "specialist_rows": rows({"specialist": "anna"})})
	assert (
		permissions.has_booking_permission(mine) is None
		and permissions.has_booking_permission(shared) is None
	)
	assert permissions.has_booking_permission(other) is False
	assert permissions.has_specialist_permission(Row({"user": "anna@example.test"})) is None
	assert permissions.has_specialist_permission(Row({"user": "boris@example.test"})) is False
	assert permissions.has_schedule_permission(Row({"name": "Weekdays"})) is None
	assert permissions.has_schedule_permission(Row({"name": "Late"})) is False


def test_a_user_without_a_specialist_sees_nothing(frappe):
	frappe.roles[:] = ["Booking Specialist"]
	assert permissions.booking_query_conditions("nobody") == "1=0"
	assert permissions.schedule_query_conditions("nobody") == "1=0"
	assert permissions.has_booking_permission(Row({"specialist": "anna"}), user="nobody") is False
	assert permissions.booking_condition([], str) == "1=0"


# --- review fixes ------------------------------------------------------------------------------------------------


def test_the_slug_of_a_saved_record_cannot_be_edited(frappe):
	for folder, cls in (
		("booking_specialist", "BookingSpecialist"),
		("booking_event_type", "BookingEventType"),
	):
		doc = make(
			folder, cls, title="Anna", slug="boris", name="anna", schedule="Weekdays", duration_minutes=30
		)
		with pytest.raises(frappe.ValidationError):
			utils.prepare_slug(doc)
		same = make(folder, cls, title="Anna", slug="anna", name="anna")
		utils.prepare_slug(same)
	bad = make("booking_specialist", "BookingSpecialist", title="Anna", slug="Bad Slug!", name="anna")
	with pytest.raises(frappe.ValidationError):
		utils.prepare_slug(bad)
	refused(frappe, specialist(slug="boris", name="anna"))
	refused(frappe, event_type(frappe, slug="boris", name="consultation"))


@pytest.mark.parametrize(
	"body",
	[
		"{{ frappe.db.sql('select 1') }}",
		"{% if 1 %}x{% endif %}",
		"{{ booker_name|upper }}",
		"{# x #}",
		"{{ unknown }}",
	],
)
def test_an_email_text_with_jinja_is_refused_by_the_settings(frappe, body):
	row = {"kind": "reminder", "language": "uk", "subject": "S", "body": body}
	refused(frappe, settings(email_texts=rows(row)))
	refused(frappe, settings(email_texts=rows({**row, "subject": body, "body": "ok {{ booker_name }}"})))
	settings(email_texts=rows({**row, "body": "Hi {{ booker_name }}"})).validate()


@pytest.mark.parametrize(
	"change",
	[
		{"public_route": "desk"},
		{"public_route": "Bad Route"},
		{"public_route": ""},
		{"terms_url": "javascript:alert(1)"},
		{"privacy_url": "ftp://x.org"},
		{"horizon_days": 10**12},
		{"min_notice_minutes": 10**9},
		{"cancel_cutoff_hours": -1},
		{"reminder_offsets": rows({"minutes_before": 10**9})},
		{"retention_months": 10**9},
		{"embed_allowed_origins": rows({"origin": "https://a.com\n"})},
	],
)
def test_more_invalid_settings_are_refused(frappe, change):
	refused(frappe, settings(**change))


def test_the_error_field_names_are_translated(frappe):
	frappe.translated["Minutes before the start"] = "Хвилин до початку"
	message = refused(frappe, settings(reminder_offsets=rows({"minutes_before": 10**9})))
	assert "Хвилин до початку" in message


@pytest.mark.parametrize(
	"change",
	[
		{"min_notice_minutes": -5},
		{"horizon_days": -1},
		{"daily_limit": -1},
		{"cancel_cutoff_hours": -1},
		{"reschedule_cutoff_hours": -1},
		{"horizon_days": 10**12},
		{"price": -1},
		{"price": 10, "deposit_amount": 11},
		{"video_link": "javascript:alert(1)"},
		{"specialists": rows({"specialist": "anna", "min_notice_minutes": -5})},
		{"specialists": rows({"specialist": "anna", "horizon_days": 10**12})},
		{"specialists": rows({"specialist": "anna", "daily_limit": -1})},
	],
)
def test_service_numbers_prices_and_links_are_checked(frappe, change):
	refused(frappe, event_type(frappe, **change))


def test_a_service_route_uses_the_public_route_of_the_settings(frappe):
	frappe.values[("Booking Settings", "Booking Settings", "public_route")] = "appointments"
	doc = event_type(frappe, price=10, deposit_amount=10, video_link="https://meet.example.com/x")
	doc.validate()
	assert doc.route == "appointments/consultation"


def test_a_specialist_cannot_get_seats_while_in_a_collective_service(frappe):
	refused(frappe, specialist(capacity=99999))
	frappe.rows["Booking Event Type Specialist"] = [Row({"parent": "team"})]
	frappe.rows["Booking Event Type"] = [Row({"name": "team"})]
	refused(frappe, specialist(name="anna", capacity=2))
	specialist(name="anna", capacity=1).validate()
	frappe.rows["Booking Event Type"] = []
	specialist(name="anna", capacity=2).validate()  # in no collective service
	frappe.rows["Booking Event Type Specialist"] = []
	specialist(name="anna", capacity=2).validate()
	specialist(_new=True, name="anna", capacity=2).validate()  # a new specialist is in no service yet


def test_blank_window_rows_are_refused_before_frappe_fills_the_current_time(frappe):
	blank = {"weekday": "Monday", "from_time": None, "to_time": None}
	filled = {"weekday": "Monday", "from_time": "11:52:53.315425", "to_time": "11:52:53.315452"}
	doc = make("booking_availability_schedule", "BookingAvailabilitySchedule", time_zone="Europe/Kyiv")
	doc.__init__(time_zone="Europe/Kyiv", weekly=rows(blank))
	doc.weekly[0].update(filled)  # what `_set_defaults` does before validate
	refused(frappe, doc, "start and the end time")
	override = make(
		"booking_availability_schedule",
		"BookingAvailabilitySchedule",
		time_zone="Europe/Kyiv",
		overrides=rows({"date": "2027-01-04", "unavailable": 0, "from_time": "", "to_time": None}),
	)
	override.overrides[0].update({"from_time": "11:52:53.315425", "to_time": "11:52:53.315452"})
	refused(frappe, override, "start and the end time")


def test_a_time_with_seconds_in_a_schedule_is_refused(frappe):
	refused(frappe, schedule([("Monday", "09:00:30", "17:00:00")]))


def test_a_booking_with_a_timed_status_needs_times_and_a_sane_duration(frappe):
	refused(frappe, make("booking", "Booking", status="Confirmed"))
	start = datetime(2027, 1, 4, 8)
	refused(
		frappe,
		make("booking", "Booking", start_utc=start, end_utc=start + timedelta(hours=1), duration_minutes=-1),
	)


# --- a booking changes only through the core ---------------------------------------------------------------------


def booking(frappe, before=None, **values):
	doc = make("booking", "Booking", **{"status": "Confirmed", "seat": 1, **values})
	doc.__dict__["_before"] = Row(before) if before is not None else None
	return doc


def test_editing_status_time_specialist_or_seat_is_refused_outside_the_core(frappe):
	start = datetime(2027, 3, 1, 9)
	end = start + timedelta(minutes=30)
	base = {"status": "Confirmed", "start_utc": start, "end_utc": end, "specialist": "a", "seat": 1}
	for change in (
		{"status": "Cancelled"},
		{"start_utc": start + timedelta(hours=1), "end_utc": end + timedelta(hours=1)},
		{"specialist": "b"},
		{"seat": 2},
	):
		doc = booking(frappe, base, **{**base, **change})
		refused(frappe, doc, "cannot be edited")


def test_the_core_and_harmless_edits_pass(frappe):
	start = datetime(2027, 3, 1, 9)
	base = {"status": "Confirmed", "start_utc": start, "end_utc": start + timedelta(minutes=30), "seat": 1}
	core = booking(frappe, base, **{**base, "status": "Cancelled"})
	core.flags.via_core = True
	core.validate()
	notes = booking(frappe, base, **{**base, "notes": "called"})
	notes.validate()
	new = booking(frappe, base, **{**base, "status": "Cancelled"})
	new.__dict__["_new"] = True
	new.validate()
	nothing = booking(frappe, None, **{**base, "status": "Cancelled"})
	nothing.validate()
