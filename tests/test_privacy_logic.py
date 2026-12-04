import json
from datetime import datetime, timedelta

import pytest

from foss_booking.engine.tokens import hash_token
from foss_booking.notify import content
from foss_booking.privacy import logic

NOW = datetime(2027, 3, 31, 12, 0)


def test_a_link_token_is_random_long_and_only_its_hash_is_kept():
	one, two = logic.new_link_token(), logic.new_link_token()
	assert one[0] != two[0] and len(one[0]) >= 40 and one[1] == hash_token(one[0]) and one[1] != one[0]
	assert logic.presented_hash(one[0]) == one[1]
	for bad in (None, "", 5, b"x"):
		assert logic.presented_hash(bad) == ""


def test_a_link_works_once_for_one_day():
	expires = logic.link_expiry(NOW)
	assert expires == NOW + timedelta(hours=24)
	assert logic.link_usable("Mailed", expires, NOW)
	assert logic.link_usable("Mailed", expires, expires - timedelta(seconds=1))
	assert not logic.link_usable("Mailed", expires, expires)  # expired at the moment
	assert not logic.link_usable("Mailed", expires, expires + timedelta(days=1))
	for status in ("Pending", "Used", "Running", "Done", "Failed", "Expired"):
		assert not logic.link_usable(status, expires, NOW)  # a second use is refused like an expired link
	assert not logic.link_usable("Mailed", None, NOW)


def test_hashes_are_compared_in_constant_time_and_empty_never_matches():
	digest = hash_token("t")
	assert logic.token_matches(digest, digest) and not logic.token_matches(digest, hash_token("u"))
	assert (
		not logic.token_matches("", "")
		and not logic.token_matches(None, digest)
		and not logic.token_matches(digest, "")
	)


def test_the_limit_counts_every_request_and_is_per_kind_and_identity():
	assert logic.limit_key("Export", "abc") != logic.limit_key("Erase", "abc")
	assert logic.limit_key("Export", "abc") != logic.limit_key("Export", "abd")
	assert [logic.over_limit(n, 2) for n in (1, 2, 3, 9)] == [False, False, True, True]
	assert not logic.over_limit(999, 0) and not logic.over_limit(999, None) and not logic.over_limit(999, -1)


@pytest.mark.parametrize(
	("moment", "months", "expected"),
	[
		(datetime(2027, 3, 31, 12), 1, datetime(2027, 2, 28, 12)),
		(datetime(2028, 3, 31, 12), 1, datetime(2028, 2, 29, 12)),
		(datetime(2027, 3, 15, 8, 30), 3, datetime(2026, 12, 15, 8, 30)),
		(datetime(2027, 1, 31), 12, datetime(2026, 1, 31)),
		(datetime(2027, 1, 31), 13, datetime(2025, 12, 31)),
		(datetime(2027, 5, 31), 6, datetime(2026, 11, 30)),
		(datetime(2027, 12, 1), 11, datetime(2027, 1, 1)),
		(datetime(2027, 12, 1), 0, datetime(2027, 12, 1)),
	],
)
def test_subtract_months_cuts_the_day_to_the_month(moment, months, expected):
	assert logic.subtract_months(moment, months) == expected


def test_the_retention_cutoff_is_exact_to_the_day():
	cutoff = logic.retention_cutoff(datetime(2027, 6, 15, 3, 0), 6)
	assert cutoff == datetime(2026, 12, 15, 3, 0)
	ended_before = datetime(2026, 12, 15, 2, 59)  # erased
	ended_at = datetime(2026, 12, 15, 3, 0)  # kept: the cutoff itself is not older than the cutoff
	ended_after = datetime(2026, 12, 16, 3, 0)
	assert ended_before < cutoff and not ended_at < cutoff and not ended_after < cutoff
	assert (
		logic.retention_cutoff(NOW, 0) is None
		and logic.retention_cutoff(NOW, -3) is None
		and logic.retention_cutoff(NOW, None) is None
	)


def test_a_request_row_is_deleted_seven_days_after_its_link_expired():
	assert logic.request_cutoff(NOW) == NOW - timedelta(days=7)


def test_paid_and_the_owners_rule():
	assert logic.is_paid({"payment_status": "Paid"}) and logic.is_paid({"payment_status": "Refunded"})
	assert logic.is_paid({"sales_invoice": "SINV-1"}) and not logic.is_paid(
		{"sales_order": "SO-1"}
	)  # a draft order is no payment
	assert (
		not logic.is_paid({"payment_status": "None"})
		and not logic.is_paid({"payment_status": "Pending"})
		and not logic.is_paid({})
	)
	keep = "Do not erase paid bookings at all"
	assert not logic.may_erase({"payment_status": "Paid"}, keep)
	assert logic.may_erase({"payment_status": "Paid"}, "Keep accounting documents, redact the booking")
	assert logic.may_erase({"payment_status": "None"}, keep)


def test_the_redaction_clears_the_booker_and_never_the_money_or_the_times():
	values = logic.redaction(True, True)
	for key in (
		"booker_email",
		"booker_phone",
		"notes",
		"staff_notes",
		"token_hash",
		"booker_email_hash",
		"booker_time_zone",
		"cancel_reason",
	):
		assert values[key] == ""
	assert values["booker_name"] == logic.ERASED and values["erasure_status"] == "Erased"
	assert values["contact"] is None and values["lead"] is None and values["customer"] is None
	for kept in logic.KEPT_FIELDS:
		assert kept not in values
	assert "payment_reference" not in values  # the owner states that law requires keeping it
	assert logic.redaction(False, True)["payment_reference"] == ""
	assert logic.redaction(True, False)["payment_reference"] == ""


def booking(**extra):
	return {
		"public_id": "abcdefgh1234",
		"status": "Confirmed",
		"event_type": "Consultation",
		"specialists": ["Anna"],
		"start_utc": datetime(2027, 3, 10, 10),
		"end_utc": datetime(2027, 3, 10, 10, 30),
		"booker_name": "Ira",
		"booker_email": "ira@example.com",
		"booker_phone": "+380501234567",
		"booker_time_zone": "Europe/Kyiv",
		"booker_language": "uk",
		"notes": "note",
		"staff_notes": "internal remark",
		"answers": [{"label": "Why?", "value": "because"}],
		"consent_at": datetime(2027, 3, 1, 9),
		"price_snapshot": 100,
		"currency": "UAH",
		"payment_status": "Paid",
		"cancelled_by": None,
		"created_utc": datetime(2027, 3, 1, 9),
		**extra,
	}


def test_the_export_holds_only_the_requesters_own_fields_in_json():
	document = logic.export_document(NOW, [booking()])
	text = json.dumps(document)
	assert json.loads(text) == document
	entry = document["bookings"][0]
	assert (
		entry["id"] == "abcdefgh1234"
		and entry["start_utc"] == "2027-03-10T10:00:00Z"
		and entry["specialists"] == ["Anna"]
	)
	assert (
		entry["answers"] == [{"question": "Why?", "answer": "because"}]
		and entry["email"] == "ira@example.com"
	)
	for forbidden in (
		"token",
		"hash",
		"erasure",
		"contact",
		"lead",
		"customer",
		"cancel_reason",
		"sales",
		"event",
		"ics",
		"internal",
	):
		assert not any(forbidden in key for key in entry), forbidden
	assert document["format"] == "foss_booking.my_data" and document["generated_at"] == "2027-03-31T12:00:00Z"
	assert logic.export_document(NOW, [])["bookings"] == []


def test_the_export_ignores_fields_that_are_not_listed():
	entry = logic.export_document(
		NOW, [booking(token_hash="SECRET", staff_note="hidden", sales_invoice="SINV-1")]
	)["bookings"][0]
	assert (
		"SECRET" not in json.dumps(entry)
		and "internal remark" not in json.dumps(entry)
		and "hidden" not in json.dumps(entry)
		and "SINV" not in json.dumps(entry)
	)


def test_the_language_of_an_answer():
	assert (
		logic.pick_language("ru") == "ru"
		and logic.pick_language("de") == "en"
		and logic.pick_language(None, "uk") == "uk"
	)
	assert logic.pick_language("../../etc") == "en"


def test_the_mail_link_is_a_page_not_an_action():
	link = content.build_data_link("https://shop.example/", "book/", "export_link", "tok-en_1")
	assert link == "https://shop.example/book/my-data/download/tok-en_1"
	assert (
		content.build_data_link("https://shop.example", "book", "erase_link", "t")
		== "https://shop.example/book/my-data/erase/t"
	)
	assert "/" not in content.build_data_link("https://x.y", "book", "erase_link", "a/b").rsplit("/", 1)[1]


def test_the_neutral_texts_do_not_depend_on_the_address():
	for text in (logic.MSG_REQUEST_SENT, logic.MSG_LINK_INVALID, logic.MSG_ERASURE_ACCEPTED):
		assert "{" not in text
	assert "If this address has bookings" in logic.MSG_REQUEST_SENT


def test_the_erasure_never_changes_an_accounting_document():
	"""Sales Invoice, Payment Request, Payment Entry and the ledgers are legal records of the owner (plan 5, F2): the
	erasure module has no statement that could touch them; it only LOOKS for them (`_other_documents`) to see whether
	a Customer is still used. Of the Sales Orders it deletes only the DRAFT (docstatus 0) of a rental the booking made."""
	from pathlib import Path

	source = (Path(__file__).resolve().parent.parent / "foss_booking" / "privacy" / "erasure.py").read_text()
	source = source.replace(
		source[source.index("def _other_documents") : source.index("def _erase_customers")], ""
	)
	assert '{"name": order, "docstatus": 0}' in source  # the only Sales Order statement: a draft
	code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith(("#", '"""')))
	for doctype in (
		"Sales Invoice",
		"Payment Request",
		"Payment Entry",
		"Journal Entry",
		"GL Entry",
	):
		assert f'"{doctype}"' not in code and f"`tab{doctype}`" not in code
