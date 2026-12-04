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
	assert content.booker_may_receive("rental_expired", "Expired", None, owner_pending=True) is True
	assert content.booker_may_receive("confirm_link", "Expired", None, owner_pending=True) is False
	assert content.booker_may_receive("rental_expired", "Expired", None) is False  # an unconfirmed address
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
	assert (
		"if is_rental and waits_at_once:" in book
		and "_decision_hours(settings)" in book
		and "ctx.owner_pending_since" in book
	)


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
	assert "def _announce_expired" in jobs and '"owner_pending_since", None' in jobs
	fields = {
		f["fieldname"]: f
		for f in json.loads(read("online_booking/doctype/booking_settings/booking_settings.json"))["fields"]
	}
	assert (
		fields["owner_decision_hours"]["default"] == "48"
		and "0 means no deadline" in fields["owner_decision_hours"]["description"]
	)
