"""The decision deadline of a rental request (no site): the arithmetic, who waits for the owner, who gets which mail."""

from datetime import datetime, timedelta

from strings import PACKAGE

from foss_booking.booking_core import logic
from foss_booking.notify import content


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


def test_the_deadline_is_a_length_of_time_after_the_confirmation():
	now = datetime(
		2027, 3, 27, 12, 0
	)  # two days later the clocks of Kyiv change: the deadline is still 48 hours
	assert logic.owner_deadline(now, 48) == datetime(2027, 3, 29, 12, 0)
	assert logic.owner_deadline(now, 1) == now + timedelta(hours=1)
	assert logic.owner_deadline(now, 0) is None and logic.owner_deadline(now, None) is None
	assert logic.owner_deadline(now, -5) is None


def test_who_waits_for_the_owner_and_who_still_waits_for_the_e_mail():
	now, since = datetime(2027, 3, 1, 9), datetime(2027, 3, 1, 8)
	pending, confirmed = logic.PENDING_CONFIRMATION, logic.CONFIRMED
	assert logic.awaits_owner(pending, None, None)  # no deadline, or no e-mail step: the old state
	assert logic.awaits_owner(pending, now, since)  # e-mail confirmed, a deadline
	assert not logic.awaits_owner(pending, now, None)  # a hold without the marker: waits for the e-mail
	assert not logic.awaits_owner(confirmed, None, None) and not logic.awaits_owner("Expired", None, since)


def test_the_booker_of_an_expired_request_is_told_and_a_waiting_one_gets_his_mails():
	pending, hold = "Pending confirmation", datetime(2027, 3, 3)
	assert content.booker_may_receive("confirm_link", pending, hold) is True
	assert content.booker_may_receive("rental_received", pending, hold) is False  # waiting for the e-mail
	assert content.booker_may_receive("rental_received", pending, hold, owner_pending=True) is True
	assert (
		content.booker_may_receive("rental_expired", "Expired", None) is True
	)  # sent only by the expiry job
	assert content.booker_may_receive("owner_new", "Expired", None) is False
	assert content.booker_may_receive("confirm_link", "Expired", None) is True
	assert content.stage_kinds("expired_request", True) == ("rental_expired",)
	assert content.AUDIENCES["rental_expired"] == (content.BOOKER,)


def test_only_a_rental_gets_a_deadline_and_the_decision_is_taken_from_the_marker():
	core = read("booking_core/service.py")
	activate = core[core.index("def _activate_locked") : core.index("def _attention")]
	assert 'if mode == "Rental" and deadline:' in activate  # an appointment with approval keeps hold None
	assert "doc.hold_expires_at = None" in activate
	approve = core[core.index("def approve_booking") : core.index("# --- cancel, mark, reschedule")]
	assert (
		"raise BookingError(MSG_DECISION_EXPIRED)" in approve
		and "logic.awaits_owner(status, hold, since)" in approve
	)
	assert "doc.status, doc.hold_expires_at, doc.owner_pending_since = logic.CONFIRMED, None, None" in approve
	book = core[core.index("def _book_once") : core.index("def _write")]
	assert "logic.owner_state(" in book and "ctx.owner_pending_since" in book


def test_the_expiry_mail_makes_no_promise_and_the_request_received_mail_names_no_time():
	from foss_booking.default_texts import TEXTS

	for language in ("uk", "ru", "en"):
		expired = " ".join(TEXTS[language]["rental_expired"])
		received = " ".join(TEXTS[language]["rental_received"])
		assert "VAT" not in expired and "{{ business_name }}" in expired
		assert not any(ch.isdigit() for ch in received)  # no hours, no day: nothing promised
	assert "within" not in " ".join(TEXTS["en"]["rental_received"]).lower()


def test_the_expiry_job_announces_once_and_the_settings_say_what_the_deadline_is():
	import json

	jobs = read("booking_core/jobs.py")
	assert (
		"def _announce" in jobs
		and "set owner_pending_since = null where name = %s and owner_pending_since is not null" in jobs
	)
	assert "def _requeue_if_full" in jobs and jobs.count("_requeue_if_full(") >= 3
	fields = {
		f["fieldname"]: f
		for f in json.loads(read("online_booking/doctype/booking_settings/booking_settings.json"))["fields"]
	}
	assert (
		fields["owner_decision_hours"]["default"] == "48"
		and "0 means no deadline" in fields["owner_decision_hours"]["description"]
	)


def test_the_stage_after_a_request_is_chosen_by_the_marker_for_every_combination():
	"""confirm_by_email 0/1 x rental/appointment with approval/automatic appointment x owner_decision_hours 0/48."""
	now = datetime(2027, 3, 1, 9)
	cases = []
	for email in (False, True):
		for kind in ("rental", "approval", "automatic"):
			for hours in (0, 48):
				state = logic.initial_state("Public", email, kind != "automatic", now, 15)
				state, since = logic.owner_state(state, kind == "rental", now, hours)
				cases.append(
					(email, kind, hours, content.book_stage(state[0], state[1], since), since is not None)
				)
	by = {(e, k, h): (stage, marked) for e, k, h, stage, marked in cases}
	for hours in (0, 48):
		assert by[(True, "rental", hours)] == ("hold", False)  # waits for the e-mail first
		assert by[(True, "approval", hours)] == ("hold", False)
		assert by[(True, "automatic", hours)] == ("hold", False)
		assert by[(False, "approval", hours)] == ("waiting", False)  # the owner is told at once, no deadline
		assert by[(False, "automatic", hours)] == ("confirmed", False)
	assert by[(False, "rental", 48)] == (
		"waiting",
		True,
	)  # the deadline starts at the request: still `waiting`
	assert by[(False, "rental", 0)] == ("waiting", False)
	assert content.book_stage("Pending confirmation", None, None) == "waiting"
	assert content.stage_kinds("waiting", True) == ("rental_received", "owner_rental_new")
	assert "content.book_stage(" in read("notify/send.py")
