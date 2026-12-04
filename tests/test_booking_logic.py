"""Unit tests of the pure part of the booking core (no Frappe, no database)."""

from datetime import datetime, timedelta, timezone

import pytest

from foss_booking.booking_core import logic
from foss_booking.booking_core.errors import (
	MSG_CUTOFF,
	MSG_EMAIL,
	MSG_EMAIL_DAY_LIMIT,
	MSG_EMAIL_OPEN_LIMIT,
	MSG_NAME,
	MSG_TRANSITION,
	BookingError,
	Busy,
	HoldEnded,
	NotAllowed,
	SlotTaken,
)
from foss_booking.booking_core.payload import FIELDS, webhook_payload
from foss_booking.engine import hash_token, issue_token

UTC = timezone.utc
D = datetime(2027, 3, 1, 9, 0)  # naive UTC, on the cell grid


# --- statuses ----------------------------------------------------------------------------------------------------

ALLOWED = {  # the transition table written out independently of `logic.TRANSITIONS`
	("Pending confirmation", "Confirmed"),
	("Pending confirmation", "Cancelled"),
	("Pending confirmation", "Expired"),
	("Pending confirmation", "Needs attention"),
	("Pending payment", "Confirmed"),
	("Pending payment", "Cancelled"),
	("Pending payment", "Expired"),
	("Pending payment", "Needs attention"),
	("Confirmed", "Cancelled"),
	("Confirmed", "Completed"),
	("Confirmed", "No-show"),
	("Confirmed", "Needs attention"),
	("Needs attention", "Confirmed"),
	("Needs attention", "Cancelled"),
	("Needs attention", "Completed"),
	("Needs attention", "No-show"),
	("Expired", "Confirmed"),
	("Expired", "Needs attention"),
	("Cancelled", "Needs attention"),
	("Completed", "No-show"),
	("No-show", "Completed"),
}


@pytest.mark.parametrize("current", logic.STATUSES)
@pytest.mark.parametrize("target", logic.STATUSES)
def test_the_transition_table_is_exactly_the_documented_one(current, target):
	assert logic.can_transition(current, target) == ((current, target) in ALLOWED)


def test_a_forbidden_transition_is_a_booking_error_with_a_translatable_template():
	logic.check_transition("Confirmed", "Cancelled")
	with pytest.raises(BookingError) as caught:
		logic.check_transition("Cancelled", "Confirmed")
	assert caught.value.template == MSG_TRANSITION
	assert str(caught.value) == "A booking that is Cancelled cannot become Confirmed."
	assert not logic.can_transition("Nowhere", "Confirmed")


def test_which_statuses_hold_cells():
	for status in ("Pending confirmation", "Pending payment", "Confirmed"):
		assert logic.holds_cells(status)
	for status in ("Cancelled", "Expired", "Completed", "No-show"):
		assert not logic.holds_cells(status)
	assert logic.holds_cells("Needs attention", "tz_rules")  # the old time stays blocked
	assert not logic.holds_cells("Needs attention", "late_payment")
	assert not logic.holds_cells("Needs attention")


def test_the_initial_state_of_a_booking():
	now = D
	assert logic.initial_state("Desk", True, True, now, 15) == ("Confirmed", None)  # staff: at once
	assert logic.initial_state("Public", True, False, now, 15) == (
		"Pending confirmation",
		now + timedelta(minutes=15),
	)
	assert logic.initial_state("Public", True, True, now, 20) == (
		"Pending confirmation",
		now + timedelta(minutes=20),
	)
	assert logic.initial_state("Public", False, True, now, 15) == (
		"Pending confirmation",
		None,
	)  # owner decides
	assert logic.initial_state("Public", False, False, now, 15) == ("Confirmed", None)


# --- cells -------------------------------------------------------------------------------------------------------


def test_a_half_hour_is_six_cells_and_the_end_is_exclusive():
	starts = logic.cell_starts(D, D + timedelta(minutes=30))
	assert starts[0] == D and starts[-1] == D + timedelta(minutes=25) and len(starts) == 6
	assert logic.cell_starts(D, D + timedelta(minutes=5)) == [D]
	assert logic.cell_starts(D, D + timedelta(minutes=35))[-1] == D + timedelta(minutes=30)


def test_two_back_to_back_bookings_share_no_cell():
	first = logic.cell_starts(D, D + timedelta(minutes=30))
	second = logic.cell_starts(D + timedelta(minutes=30), D + timedelta(minutes=60))
	assert not set(first) & set(second)


def test_a_range_off_the_grid_blocks_the_whole_cells_it_touches():
	starts = logic.cell_starts(D + timedelta(minutes=3), D + timedelta(minutes=33))
	assert starts[0] == D and starts[-1] == D + timedelta(minutes=30) and len(starts) == 7
	assert logic.cell_starts(D + timedelta(minutes=3, seconds=30), D + timedelta(minutes=4))[0] == D


def test_an_empty_or_huge_range_is_refused():
	with pytest.raises(ValueError):
		logic.cell_starts(D, D)
	with pytest.raises(ValueError):
		logic.cell_starts(D, D + timedelta(days=34))
	assert len(logic.cell_starts(D, D + timedelta(days=1))) == 288
	assert len(logic.cell_starts(D, D + timedelta(hours=744))) == 8928  # the longest rental
	assert len(logic.cell_starts(D, D + timedelta(days=33))) == 9504


def test_cells_of_all_participants_are_in_one_fixed_order():
	rows = logic.cell_rows([("zed", 1), ("anna", 1)], D, D + timedelta(minutes=10))
	assert rows == [
		(D, "anna", 1),
		(D, "zed", 1),
		(D + timedelta(minutes=5), "anna", 1),
		(D + timedelta(minutes=5), "zed", 1),
	]
	assert logic.cell_rows([("zed", 1), ("anna", 1)], D, D + timedelta(minutes=10)) == rows


def test_a_booking_that_would_not_fit_in_one_statement_is_refused(monkeypatch):
	monkeypatch.setattr(logic, "MAX_ROWS", 10)
	with pytest.raises(ValueError):
		logic.cell_rows([("a", 1), ("b", 1)], D, D + timedelta(minutes=30))


def test_the_cell_name_is_a_hash_of_the_key():
	name = logic.cell_name("anna", D, 1)
	assert len(name) == 64 and name == logic.cell_name("anna", D, 1)
	assert len({name, logic.cell_name("anna", D, 2), logic.cell_name("boris", D, 1)}) == 3
	assert name != logic.cell_name("anna", D + timedelta(minutes=5), 1)


def test_the_blocked_range_holds_the_buffers():
	start, end = D, D + timedelta(minutes=30)
	assert logic.blocked_range(start, end, 10, 15) == (D - timedelta(minutes=10), end + timedelta(minutes=15))
	assert logic.window(start, 30, 5, 10) == (
		start,
		end,
		D - timedelta(minutes=5),
		end + timedelta(minutes=10),
	)


# --- who is tried ------------------------------------------------------------------------------------------------


def test_round_robin_tries_the_least_recently_booked_first():
	aware = D.replace(tzinfo=UTC)
	last = {"anna": aware + timedelta(days=3), "boris": aware + timedelta(days=1), "clara": None}
	assert logic.rank_candidates(["anna", "boris", "clara"], last) == ["clara", "boris", "anna"]
	assert logic.rank_candidates(["anna", "boris"], {}) == ["anna", "boris"]  # all never booked: by id
	assert logic.rank_candidates(["anna", "boris"], {}, {"anna": 2, "boris": 1}) == [
		"boris",
		"anna",
	]  # sort order
	assert logic.rank_candidates([], {}) == []


def test_the_first_ranked_is_what_the_engine_picks():
	from foss_booking.engine import pick_specialist

	utc = lambda day: datetime(2027, 3, day, tzinfo=UTC)
	last = {"a": utc(5), "b": utc(2), "c": utc(9)}
	assert logic.rank_candidates(["a", "b", "c"], last)[0] == pick_specialist(["a", "b", "c"], last)


def test_the_attempts_of_step_b():
	capacity = {"anna": 2, "boris": 1}
	assert logic.attempt_plans("single", ["anna"], capacity) == [[("anna", 1)], [("anna", 2)]]
	assert logic.attempt_plans("round_robin", ["boris", "anna"], capacity) == [
		[("boris", 1)],
		[("anna", 1)],
		[("anna", 2)],
	]
	assert logic.attempt_plans("collective", ["anna", "boris"], capacity) == [[("anna", 1), ("boris", 1)]]
	assert logic.attempt_plans("single", ["x"], {}) == [[("x", 1)]]


# --- database errors ---------------------------------------------------------------------------------------------


class IntegrityError(Exception):
	pass


class OperationalError(Exception):
	pass


class QueryDeadlockError(Exception):
	pass


class QueryTimeoutError(Exception):
	pass


def test_a_duplicate_key_is_classified_by_its_errno_and_class():
	assert logic.classify_db_error(
		IntegrityError(1062, "Duplicate entry 'x' for key 'unique_booking_cell'")
	) == (logic.DUPLICATE)
	assert logic.classify_db_error(IntegrityError(1452, "foreign key fails")) is None
	assert logic.classify_db_error(OperationalError(1062, "not an integrity error")) is None


def test_the_wrappers_of_frappe_are_a_deadlock_and_a_timeout():
	assert logic.classify_db_error(QueryDeadlockError(OperationalError(1213, "Deadlock"))) == logic.DEADLOCK
	assert (
		logic.classify_db_error(QueryTimeoutError(OperationalError(1205, "Lock wait timeout")))
		== logic.TIMEOUT
	)


def test_a_raw_deadlock_or_lock_wait_timeout_is_recognised_too():
	assert logic.classify_db_error(OperationalError(1213, "Deadlock found")) == logic.DEADLOCK
	assert logic.classify_db_error(OperationalError(1205, "Lock wait timeout exceeded")) == logic.TIMEOUT


@pytest.mark.parametrize(
	"error",
	[ValueError("x"), OperationalError(2006, "gone away"), Exception(), KeyError("k"), IntegrityError()],
)
def test_any_other_error_is_not_classified(error):
	assert logic.classify_db_error(error) is None


def test_the_error_classes_carry_the_http_answer():
	assert SlotTaken().http_status == 409 and HoldEnded().http_status == 409
	assert Busy().http_status == 503 and NotAllowed("x").http_status == 403
	assert isinstance(HoldEnded(), SlotTaken)
	assert str(SlotTaken()) == "This time is no longer available. Please choose another time."


# --- booker data -------------------------------------------------------------------------------------------------


def test_the_address_is_trimmed_and_lower_cased():
	assert logic.normalise_email("  Anna@Example.COM ") == "anna@example.com"
	for bad in ("", None, "anna", "anna@", "a b@c.de", "a@b", "a@b.c,d@e.fg", "x" * 140 + "@a.bc"):
		with pytest.raises(BookingError) as caught:
			logic.normalise_email(bad)
		assert caught.value.template == MSG_EMAIL


def test_the_hash_of_an_address_ignores_case_and_depends_on_the_salt():
	one = logic.email_hash("Anna@Example.com", "salt")
	assert one == logic.email_hash(" anna@example.COM", "salt") and len(one) == 64
	assert one != logic.email_hash("anna@example.com", "other salt")
	assert one != logic.email_hash("boris@example.com", "salt")
	assert "anna" not in one


def test_the_booker_is_cleaned():
	booker = logic.check_booker({"name": " Anna ", "email": "A@B.CO", "phone": " 123 ", "language": "uk"})
	assert booker == {
		"name": "Anna",
		"email": "a@b.co",
		"phone": "123",
		"time_zone": "",
		"language": "uk",
		"notes": "",
		"consent": False,
	}
	with pytest.raises(BookingError) as caught:
		logic.check_booker({"name": " ", "email": "a@b.co"})
	assert caught.value.template == MSG_NAME


def test_the_limits_per_address():
	logic.check_email_limits(4, 2, 5, 3)
	logic.check_email_limits(100, 100, 0, 0)  # 0 = no limit
	with pytest.raises(BookingError) as caught:
		logic.check_email_limits(5, 0, 5, 3)
	assert caught.value.template == MSG_EMAIL_DAY_LIMIT
	with pytest.raises(BookingError) as caught:
		logic.check_email_limits(0, 3, 5, 3)
	assert caught.value.template == MSG_EMAIL_OPEN_LIMIT


def test_the_cutoff_before_the_start():
	start = D
	assert not logic.too_late_to_change(start, start - timedelta(hours=25), 24)
	assert logic.too_late_to_change(start, start - timedelta(hours=24), 24)
	assert logic.too_late_to_change(start, start + timedelta(minutes=1), 0)  # after the start, always
	assert not logic.too_late_to_change(start, start - timedelta(minutes=1), None)
	logic.check_cutoff(start, start - timedelta(days=2), 24)
	with pytest.raises(BookingError) as caught:
		logic.check_cutoff(start, start - timedelta(hours=1), 24)
	assert caught.value.template == MSG_CUTOFF


def test_the_intent_of_a_time_carries_the_fold_of_the_autumn_hour():
	first = datetime(2026, 10, 24, 0, 30, tzinfo=UTC)  # 03:30 at +03:00, the first pass
	second = datetime(2026, 10, 24, 1, 30, tzinfo=UTC)  # 03:30 at +02:00 after the clock went back
	first, second = first + timedelta(days=1), second + timedelta(days=1)
	assert logic.local_intent("Europe/Kyiv", first) == (datetime(2026, 10, 25, 3, 30), 180)
	assert logic.local_intent("Europe/Kyiv", second) == (datetime(2026, 10, 25, 3, 30), 120)
	assert logic.local_intent("Asia/Kolkata", first)[1] == 330


def test_db_times_are_naive_utc():
	aware = datetime(2027, 3, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
	assert logic.to_db(aware) == datetime(2027, 3, 1, 10, 0)
	assert logic.from_db(datetime(2027, 3, 1, 10, 0)) == datetime(2027, 3, 1, 10, 0, tzinfo=UTC)


# --- the booking row, the token, the webhook ---------------------------------------------------------------------

EVENT = {"name": "consultation", "location": "Main street 1", "mode": "single"}
BOOKER = {
	"name": "Anna",
	"email": "anna@example.com",
	"email_hash": "h" * 64,
	"phone": "",
	"time_zone": "America/New_York",
	"language": "uk",
	"notes": "",
}


def values(**extra):
	issued = issue_token()
	args = {
		"event": EVENT,
		"participants": [("anna", 2)],
		"start": D,
		"end": D + timedelta(minutes=30),
		"blocked": (D - timedelta(minutes=10), D + timedelta(minutes=40)),
		"zone": "Europe/Kyiv",
		"state": ("Pending confirmation", D + timedelta(minutes=15)),
		"public_id": "abcdefghijkl",
		"token_hash": issued.token_hash,
		"booker": BOOKER,
		"host": "site.example",
		"source": "Page",
		"through": "Public",
	}
	return issued, logic.booking_values(**{**args, **extra})


def test_the_booking_stores_the_hash_of_the_token_never_the_token():
	issued, row = values()
	assert row["token_hash"] == issued.token_hash == hash_token(issued.token)
	assert issued.token not in str(row) and issued.token != row["token_hash"]


def test_the_consent_moment_is_on_the_row_only_when_the_booker_agreed():
	stamp = D + timedelta(minutes=1)
	assert values(consent_at=stamp)[1].get("consent_at") is None  # no consent given: nothing is stored
	agreed = {**BOOKER, "consent": True}
	assert values(booker=agreed, consent_at=stamp)[1]["consent_at"] == stamp
	assert "consent_at" not in values(booker=agreed)[1]


def test_the_booking_row_carries_the_instant_and_the_intent():
	_, row = values()
	assert row["status"] == "Pending confirmation" and row["hold_expires_at"] == D + timedelta(minutes=15)
	assert (row["start_utc"], row["end_utc"], row["duration_minutes"]) == (D, D + timedelta(minutes=30), 30)
	assert (row["blocked_start_utc"], row["blocked_end_utc"]) == (
		D - timedelta(minutes=10),
		D + timedelta(minutes=40),
	)
	assert row["start_local"] == datetime(2027, 3, 1, 11, 0) and row["start_utc_offset_minutes"] == 120
	assert row["schedule_zone"] == "Europe/Kyiv" and row["ics_uid"] == "abcdefghijkl@site.example"
	assert row["ics_sequence"] == 0 and (row["specialist"], row["seat"]) == ("anna", 2)
	assert row["booker_email_hash"] == "h" * 64 and "specialist_rows" not in row


def test_a_collective_booking_lists_every_participant():
	_, row = values(event={**EVENT, "mode": "collective"}, participants=[("anna", 1), ("boris", 1)])
	assert row["specialist"] == "anna"
	assert row["specialist_rows"] == [{"specialist": "anna", "seat": 1}, {"specialist": "boris", "seat": 1}]


def test_the_webhook_payload_is_a_fixed_set_of_fields():
	_, row = values(answers=[{"question": "q", "label": "L", "value": "secret answer"}])
	row["start_utc"], row["end_utc"] = D, D + timedelta(minutes=30)
	payload = webhook_payload(row, "Consultation", ["Anna", "Boris"])
	assert tuple(payload) == FIELDS
	assert payload == {
		"public_id": "abcdefghijkl",
		"status": "Pending confirmation",
		"start_utc": "2027-03-01T09:00:00Z",
		"end_utc": "2027-03-01T09:30:00Z",
		"event_type": "Consultation",
		"specialists": ["Anna", "Boris"],
	}
	text = str(payload)
	for secret in (row["token_hash"], "secret answer", "anna@example.com", "Anna@", "America/New_York"):
		assert secret not in text


def test_the_webhook_payload_reads_database_strings_and_empty_times():
	payload = webhook_payload(
		{"public_id": "x", "status": "Confirmed", "start_utc": "2027-03-01 09:00:00.000000", "end_utc": None},
		"S",
		[],
	)
	assert payload["start_utc"] == "2027-03-01T09:00:00Z" and payload["end_utc"] is None
	assert payload["specialists"] == []


def test_the_string_coverage_scan_reads_the_booking_core():
	import strings

	scanned = {path.name for path in strings.python_files()}
	assert {"service.py", "cells.py", "erp.py", "actions.py", "errors.py", "logic.py"} <= scanned
	found = strings.all_strings()
	assert "This time is no longer available. Please choose another time." in found
	assert "Only a Booking Manager can do this." in found  # a `_()` call of actions.py
	assert "New booking" in found and "Cancel booking" in found  # the Desk buttons (JavaScript)
	assert "ERPNext link failed" in found  # a field label of Booking


# --- hostile input -----------------------------------------------------------------------------------------------


def booker(**extra):
	return {"name": "Anna", "email": "a@b.co", **extra}


@pytest.mark.parametrize("value", [None, 5, [], "", "   ", b"x"])
def test_a_name_that_is_not_text_is_a_booking_error(value):
	with pytest.raises(BookingError):
		logic.check_booker(booker(name=value))


@pytest.mark.parametrize("value", [None, 5, ["a@b.co"], {"a": 1}])
def test_an_email_that_is_not_text_is_a_booking_error(value):
	with pytest.raises(BookingError):
		logic.check_booker(booker(email=value))


@pytest.mark.parametrize("bad", [None, "x", ["name"], 7])
def test_a_booker_that_is_not_a_mapping_is_a_booking_error(bad):
	with pytest.raises(BookingError):
		logic.check_booker(bad)


def test_the_phone_is_checked_like_the_frappe_phone_field():
	from foss_booking.booking_core.errors import MSG_PHONE

	assert logic.check_booker(booker(phone=" +380 (44) 123-45-67 "))["phone"] == "+380 (44) 123-45-67"
	assert logic.check_booker(booker(phone=None))["phone"] == ""
	for bad in ("ext 5", "1" * 21, "<script>", 12345):
		if bad == 12345:
			assert logic.check_booker(booker(phone=bad))["phone"] == ""  # not text: dropped
			continue
		with pytest.raises(BookingError) as caught:
			logic.check_booker(booker(phone=bad))
		assert caught.value.template == MSG_PHONE


def test_long_text_is_cut_and_the_zone_and_language_are_validated():
	cleaned = logic.check_booker(
		booker(name="n" * 500, notes="x" * 5_000_000, time_zone="Europe/Kyiv", language="ru")
	)
	assert len(cleaned["name"]) == logic.MAX_NAME and len(cleaned["notes"]) == logic.MAX_NOTES
	assert cleaned["time_zone"] == "Europe/Kyiv" and cleaned["language"] == "ru"
	for zone in ("../../x", "z" * 500, "Mars/Base", None, 7, ""):
		assert logic.check_booker(booker(time_zone=zone))["time_zone"] == ""
	assert logic.check_booker(booker(language="xx"))["language"] == ""
	assert logic.check_booker(booker(language=["uk"]))["language"] == ""


@pytest.mark.parametrize(
	"value",
	[
		"garbage",
		"",
		"2027-03-01T09:00:00",  # naive
		datetime(2027, 3, 1, 9),  # naive
		None,
		12345,
		"9999-12-31T23:59:59+00:00",
		"0001-01-01T00:00:00+00:00",
		"2027-13-45T00:00:00Z",
		datetime(1999, 12, 31, 23, 59, tzinfo=UTC),
		datetime(2101, 1, 1, tzinfo=UTC),
		datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=14))),
	],
)
def test_a_bad_instant_is_a_booking_error(value):
	from foss_booking.booking_core.errors import MSG_TIME

	with pytest.raises(BookingError) as caught:
		logic.parse_instant(value)
	assert caught.value.template == MSG_TIME


def test_a_good_instant_is_converted_to_utc():
	assert logic.parse_instant("2027-03-01T11:00:00+02:00") == datetime(2027, 3, 1, 9, tzinfo=UTC)
	assert logic.parse_instant(" 2027-03-01T09:00:00Z ") == datetime(2027, 3, 1, 9, tzinfo=UTC)
	assert logic.parse_instant(datetime(2027, 3, 1, 9, tzinfo=UTC)).tzinfo == UTC


@pytest.mark.parametrize(
	"given",
	[
		"answer",
		"[1]",
		[1],
		[None],
		[{"question": 5, "value": "x"}],
		[{"question": "q", "value": 5}],
		{"q": "x"},
	],
)
def test_answers_of_the_wrong_shape_are_a_booking_error(given):
	from foss_booking.booking_core.errors import MSG_ANSWERS

	with pytest.raises(BookingError) as caught:
		logic.clean_answers(given)
	assert caught.value.template == MSG_ANSWERS


def test_good_answers_are_collected_and_cut():
	assert logic.clean_answers(None) == {} and logic.clean_answers([]) == {}
	got = logic.clean_answers(
		[{"question": "q1", "value": " yes "}, {"question": "q2"}, {"question": "q3", "value": "v" * 9000}]
	)
	assert got["q1"] == "yes" and got["q2"] == "" and len(got["q3"]) == logic.MAX_ANSWER


def test_the_local_day_of_the_daily_limit_follows_the_zone_and_dst():
	low, high = logic.local_day_range("Europe/Kyiv", datetime(2027, 3, 1, 9, tzinfo=UTC))
	assert (low, high) == (datetime(2027, 2, 28, 22), datetime(2027, 3, 1, 22))
	low, high = logic.local_day_range(
		"Europe/Kyiv", datetime(2027, 3, 28, 12, tzinfo=UTC)
	)  # spring forward: 23 h
	assert high - low == timedelta(hours=23)
	low, high = logic.local_day_range(
		"Europe/Kyiv", datetime(2026, 10, 25, 12, tzinfo=UTC)
	)  # fall back: 25 h
	assert high - low == timedelta(hours=25)
	late = logic.local_day_range(
		"Asia/Tokyo", datetime(2027, 3, 1, 16, tzinfo=UTC)
	)  # already the next day there
	assert late == (datetime(2027, 3, 1, 15), datetime(2027, 3, 2, 15))


def test_only_the_protected_fields_count_as_a_change_of_a_booking():
	before = {"status": "Confirmed", "start_utc": D, "specialist": "a", "seat": 1, "specialist_rows": []}
	assert logic.protected_changes(before, dict(before)) == []
	assert logic.protected_changes(before, {**before, "start_utc": str(D)}) == []  # the same time as text
	assert logic.protected_changes(before, {**before, "seat": None, "notes": "x"}) == ["seat"]
	assert logic.protected_changes(
		before, {**before, "status": "Cancelled", "start_utc": D + timedelta(hours=1)}
	) == [
		"status",
		"start_utc",
	]
	assert logic.protected_changes(before, {**before, "specialist_rows": [("a", 1)]}) == ["specialist_rows"]
	assert logic.protected_changes({"end_utc": None}, {"end_utc": ""}) == []


# --- the hold protocol (H3) with a fake database -----------------------------------------------------------------


@pytest.fixture
def db(frappe):
	import types

	calls = []
	frappe.db.sql = lambda query, values=None: calls.append((" ".join(query.split()), values))
	frappe.utils = types.SimpleNamespace(now=lambda: "stamp")
	return calls


def test_expire_locked_expires_only_a_hold_that_is_still_over(db):
	from foss_booking.booking_core import cells

	now = D
	locked = {
		"over": ("Pending confirmation", now - timedelta(minutes=1)),
		"over2": ("Pending payment", now - timedelta(days=1)),
		"live": ("Pending confirmation", now + timedelta(minutes=1)),  # no longer over: must stay
		"just": ("Pending confirmation", now),  # over only after the instant
		"approval": ("Pending confirmation", None),
		"done": ("Confirmed", now - timedelta(days=1)),
		"own": ("Pending confirmation", now - timedelta(days=1)),
	}
	assert cells.expire_locked(locked, now, skip="own") == ["over", "over2"]
	assert [c[0].split()[0] for c in db] == ["delete", "update"]
	assert db[0][1] == {"names": ("over", "over2")} and db[1][1]["names"] == ("over", "over2")


def test_expire_locked_with_nothing_over_writes_nothing(db):
	from foss_booking.booking_core import cells

	assert cells.expire_locked({"a": ("Pending confirmation", D + timedelta(minutes=5))}, D) == []
	assert cells.expire_locked({}, D) == [] and db == []


@pytest.mark.parametrize(
	("zone", "local", "utc"),
	[
		("Europe/Kyiv", datetime(2027, 1, 10, 12, 0), datetime(2027, 1, 10, 10, 0)),
		("Europe/Kyiv", datetime(2027, 7, 10, 12, 0), datetime(2027, 7, 10, 9, 0)),
		("America/New_York", datetime(2027, 1, 10, 12, 0), datetime(2027, 1, 10, 17, 0)),
		("America/New_York", datetime(2027, 7, 10, 12, 0), datetime(2027, 7, 10, 16, 0)),
		("UTC", datetime(2027, 7, 10, 12, 0), datetime(2027, 7, 10, 12, 0)),
		("Europe/Kyiv", datetime(2027, 3, 28, 3, 30), datetime(2027, 3, 28, 1, 0)),  # inside the spring gap
	],
)
def test_creation_of_the_system_zone_becomes_utc_for_the_backfill(zone, local, utc):
	assert logic.creation_to_utc(local, zone) == utc
	assert logic.creation_to_utc(local, zone).tzinfo is None


def test_a_row_without_creation_gives_no_backfill_value():
	assert logic.creation_to_utc(None, "Europe/Kyiv") is None
