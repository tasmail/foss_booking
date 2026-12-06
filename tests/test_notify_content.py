"""Unit tests of the pure part of the mails (`foss_booking/notify/content.py`): no Frappe, no site."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from mail_sample import sample_mail

from foss_booking.engine.ics import parse_ics, write_ics
from foss_booking.notify import content
from foss_booking.rules import KINDS, LANGUAGES

UTC = timezone.utc
START = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)
END = START + timedelta(minutes=30)
STAMP = datetime(2027, 1, 1, tzinfo=UTC)
NOTIFY = Path(__file__).resolve().parents[1] / "foss_booking" / "notify"


def values(**extra):
	return content.text_values(
		**{
			"booker_name": "Anna",
			"event_title": "Consultation",
			"start_local": "2027-03-01 11:00 (Europe/Kyiv)",
			"location": "Main street 1",
			"resource": "Boris",
			"business_name": "Acme",
			"manage_link": "https://x.test/book/manage?id=a",
			"confirm_link": "",
			**extra,
		}
	)


# --- the tables of kinds -------------------------------------------------------------------------------------------


def test_every_kind_has_an_audience_and_the_tables_name_only_known_kinds():
	assert set(content.AUDIENCES) == set(KINDS)
	assert set(content.ICS_METHODS) <= set(KINDS)
	for kinds in content.STAGES.values():
		assert set(kinds) <= set(KINDS)
	assert all(set(group) <= {content.BOOKER, content.STAFF} for group in content.AUDIENCES.values())


def test_the_stages_pick_the_kinds_the_plan_names():
	assert content.STAGES["hold"] == ("confirm_link",)  # the only mail an unverified address gets
	assert content.STAGES["confirmed"] == ("confirmation", "owner_new")
	assert content.STAGES["cancelled"] == ("cancelled", "owner_cancelled")
	assert content.STAGES["rescheduled"] == ("rescheduled",)
	assert content.STAGES["reminder"] == ("reminder",)
	assert content.STAGES["waiting"] == ("owner_new",)
	assert content.STAGES["approved"] == (
		"confirmation",
		"owner_update",
	)  # an update, not a second "new booking"
	assert "owner_new" not in content.STAGES["approved"]
	assert content.ICS_METHODS["owner_update"] == "REQUEST" and content.AUDIENCES["owner_update"] == (
		content.STAFF,
	)


def test_the_ics_method_follows_the_kind():
	for kind in ("confirmation", "rescheduled", "owner_new"):
		assert content.ICS_METHODS[kind] == "REQUEST"
	for kind in ("cancelled", "owner_cancelled"):
		assert content.ICS_METHODS[kind] == "CANCEL"
	for kind in ("reminder", "confirm_link", "manage_link"):
		assert kind not in content.ICS_METHODS  # no calendar file: a reminder or a link is not an invitation


def test_staff_kinds_never_go_to_the_booker_and_the_booker_kinds_not_to_staff_alone():
	assert content.AUDIENCES["owner_new"] == (content.STAFF,)
	assert content.AUDIENCES["owner_cancelled"] == (content.STAFF,)
	assert content.BOOKER in content.AUDIENCES["confirmation"]
	assert content.STAFF in content.AUDIENCES["rescheduled"]  # the staff calendars move with the new file


# --- language ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
	("booker", "offered", "default", "expected"),
	[
		("ru", ["uk", "ru", "en"], "uk", ["ru", "uk", "en"]),
		("en", [], "uk", ["en", "uk"]),
		("ru", ["uk", "en"], "uk", ["uk", "en"]),  # not offered: the default
		("de", ["uk", "ru", "en"], "uk", ["uk", "en"]),  # not ours
		(None, ["uk"], "uk", ["uk", "en"]),
		("", ["uk"], "ru", ["ru", "en"]),
		("uk", ["uk"], "xx", ["uk", "en"]),  # a broken default still ends in English
		(None, [], None, ["en"]),
	],
)
def test_language_fallback(booker, offered, default, expected):
	assert content.language_chain(booker, offered, default) == expected


# --- values, text, html --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
	("raw", "clean"),
	[
		("Anna\r\nBcc: evil@x.test", "Anna Bcc: evil@x.test"),
		("a\x00b\x1fc\x7fd\x85e f g", "a b c d e f g"),
		("  many   spaces\t\there ", "many spaces here"),
		(None, ""),
		(12, "12"),
	],
)
def test_clean_line_makes_one_plain_line(raw, clean):
	assert content.clean_line(raw) == clean


def test_clean_line_caps_the_length():
	assert content.clean_line("x" * 500) == "x" * content.MAX_LINE
	assert content.clean_line("ab " * 100, 10) == "ab ab ab a"


def test_text_values_clean_every_value():
	data = values(booker_name="A\r\nB", location="L1\nL2")
	assert data["booker_name"] == "A B" and data["location"] == "L1 L2"
	assert set(data) == {
		"booker_name",
		"event_title",
		"start_local",
		"location",
		"resource",
		"business_name",
		"manage_link",
		"confirm_link",
		"data_link",
	}


# --- links ---------------------------------------------------------------------------------------------------------


def test_links_with_a_token_are_the_manage_confirm_cancel_and_reschedule_addresses():
	links = content.build_links("https://shop.test/", "/book/", "pid1", "tok_en-1")
	assert links["manage_link"] == "https://shop.test/book/manage#id=pid1&t=tok_en-1"
	assert links["confirm_link"] == "https://shop.test/book/confirm#id=pid1&t=tok_en-1"
	assert links["cancel_link"] == links["manage_link"] + "&do=cancel"
	assert links["reschedule_link"] == links["manage_link"] + "&do=reschedule"


def test_links_without_a_token_hold_only_the_id_and_no_live_link():
	links = content.build_links("https://shop.test", "book", "pid1")
	assert links["manage_link"] == "https://shop.test/book/manage#id=pid1"
	assert links["confirm_link"] == links["cancel_link"] == links["reschedule_link"] == ""
	assert "t=" not in links["manage_link"]


def test_links_quote_what_could_break_an_address():
	links = content.build_links("https://s.test", "book", "a b&c", "t/k+")
	assert "a%20b%26c" in links["manage_link"] and "t%2Fk%2B" in links["manage_link"]
	assert " " not in links["manage_link"]


def test_the_ics_description_adds_the_labelled_addresses_only_for_a_live_link():
	live = content.build_links("https://s.test", "book", "p", "t")
	text = content.ics_description("Body", "uk", live)
	assert text.startswith("Body\n\n") and "Скасувати: " in text and live["reschedule_link"] in text
	assert (
		content.ics_description("Body", "de", live).count("Cancel: ") == 1
	)  # unknown language: English labels
	assert content.ics_description("Body", "uk", content.build_links("https://s.test", "book", "p")) == "Body"
	assert set(content.LINK_LABELS) == set(LANGUAGES)


# --- the invitation ------------------------------------------------------------------------------------------------


def event(kind="confirmation", sequence=0, **extra):
	args = {
		"uid": "pid@site",
		"sequence": sequence,
		"start": START,
		"end": END,
		"stamp": STAMP,
		"summary": "Consultation",
		"organizer": ("Acme", "biz@x.test"),
		"location": "Main street 1",
		"description": "Hello\nWorld",
		"attendees": content.attendee_list("Anna", "anna@x.test", [("Boris", "boris@x.test")]),
		**extra,
	}
	return content.build_event(kind, **args)


@pytest.mark.parametrize(
	("kind", "method", "status"),
	[
		("confirmation", "REQUEST", "STATUS:CONFIRMED"),
		("rescheduled", "REQUEST", "STATUS:CONFIRMED"),
		("owner_new", "REQUEST", "STATUS:CONFIRMED"),
		("cancelled", "CANCEL", "STATUS:CANCELLED"),
		("owner_cancelled", "CANCEL", "STATUS:CANCELLED"),
	],
)
def test_the_method_follows_the_kind_and_a_cancel_says_cancelled(kind, method, status):
	text = write_ics(event(kind))
	assert f"METHOD:{method}\r\n" in text and status in text


def test_a_reschedule_and_a_cancel_keep_the_uid_and_raise_the_sequence():
	first, moved, gone = event("confirmation", 0), event("rescheduled", 1), event("cancelled", 2)
	parsed = [parse_ics(write_ics(e)) for e in (first, moved, gone)]
	assert {p.uid for p in parsed} == {"pid@site"}
	assert [p.sequence for p in parsed] == [0, 1, 2]
	assert [p.method for p in parsed] == ["REQUEST", "REQUEST", "CANCEL"]


def test_one_attendee_per_participant_booker_needs_action_resource_accepted():
	people = parse_ics(write_ics(event())).attendees
	assert [(p.email, p.partstat, p.rsvp) for p in people] == [
		("anna@x.test", "NEEDS-ACTION", True),
		("boris@x.test", "ACCEPTED", False),
	]


def test_a_collective_booking_lists_every_resource_once():
	people = content.attendee_list(
		"A", "a@x.test", [("B", "b@x.test"), ("C", "c@x.test"), ("B2", "B@x.test"), ("D", None)]
	)
	assert [p.email for p in people] == ["a@x.test", "b@x.test", "c@x.test"]


def test_the_booker_address_is_not_listed_twice_when_a_resource_has_it():
	assert len(content.attendee_list("A", "a@x.test", [("A", "A@X.test")])) == 1


def test_times_are_utc_and_the_organizer_is_the_business():
	text = write_ics(event())
	assert "DTSTART:20270301T090000Z" in text and "DTEND:20270301T093000Z" in text
	assert "ORGANIZER;CN=Acme:mailto:biz@x.test" in text
	parsed = parse_ics(text)
	assert parsed.description == "Hello\nWorld" and parsed.location == "Main street 1"


def test_a_hostile_name_or_title_cannot_add_an_ics_property():
	bad = "Anna\r\nATTENDEE:mailto:evil@x.test\r\nX-EVIL:1"
	text = write_ics(
		event(
			summary=bad,
			location=bad,
			attendees=content.attendee_list(bad, "anna@x.test", []),
			organizer=(bad, "biz@x.test"),
		)
	)
	lines = text.replace("\r\n ", "").split("\r\n")
	assert not [line for line in lines if line.startswith(("X-EVIL", "ATTENDEE:mailto:evil"))]
	assert sum(line.startswith("ATTENDEE") for line in lines) == 1


def test_a_booking_that_waits_for_the_owner_is_tentative_in_the_file():
	text = write_ics(event("owner_new", tentative=True))
	assert "STATUS:TENTATIVE" in text and "STATUS:CONFIRMED" not in text
	assert "STATUS:CONFIRMED" in write_ics(event("owner_new"))
	assert "STATUS:CANCELLED" in write_ics(event("cancelled", tentative=True))  # a cancel stays a cancel


def test_an_address_with_a_line_end_is_refused_by_the_writer():
	with pytest.raises(ValueError, match="whitespace"):
		write_ics(event(attendees=(content.Attendee(email="a@x.test\r\nBcc: e@x.test"),)))


# --- time shown ----------------------------------------------------------------------------------------------------


def test_the_start_is_shown_in_the_booker_zone_with_its_name():
	assert (
		content.format_local(START, "Asia/Tokyo", "Europe/Kyiv")
		== "Monday, 1 March 2027, 18:00 (Tokyo, UTC+9)"
	)
	assert (
		content.format_local(START, "Europe/Kyiv", "UTC", "uk")
		== "понеділок, 1 березня 2027, 11:00 (Київ, UTC+2)"
	)


def test_an_unknown_zone_falls_back_to_the_business_zone():
	assert (
		content.format_local(START, "Mars/Base", "Europe/Kyiv") == "Monday, 1 March 2027, 11:00 (Kyiv, UTC+2)"
	)
	assert content.format_local(START, "", "UTC") == "Monday, 1 March 2027, 09:00 (UTC)"


# --- who may receive what ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
	("kind", "status", "hold", "allowed"),
	[
		("confirm_link", "Pending confirmation", datetime(2027, 1, 1), True),
		("confirmation", "Pending confirmation", datetime(2027, 1, 1), False),
		("reminder", "Pending confirmation", datetime(2027, 1, 1), False),
		("manage_link", "Pending confirmation", datetime(2027, 1, 1), False),
		("cancelled", "Pending confirmation", datetime(2027, 1, 1), False),
		("confirm_link", "Expired", None, True),
		("confirmation", "Expired", None, False),
		("confirmation", "Confirmed", None, True),
		("reminder", "Confirmed", None, True),
		("reminder", "Cancelled", None, False),
		("reminder", "Needs attention", None, False),
		("cancelled", "Cancelled", None, True),
		("manage_link", "Pending confirmation", None, True),  # confirmed address, waiting for the owner
	],
)
def test_an_unverified_address_gets_only_the_confirm_link(kind, status, hold, allowed):
	assert content.booker_may_receive(kind, status, hold) is allowed


@pytest.mark.parametrize(
	("count", "maximum", "over"),
	[
		(1, 6, False),
		(6, 6, False),
		(7, 6, True),
		(3, 0, False),
		(3, -1, False),
		(3, None, False),
		(3, 2, True),
	],
)
def test_the_rate_limit(count, maximum, over):
	assert content.limit_exceeded(count, maximum) is over


# --- reminders -----------------------------------------------------------------------------------------------------


def test_the_reminder_window_is_the_instants_between_the_moment_and_the_start():
	now = datetime(2027, 3, 1, 12, 0)
	low, high = content.reminder_range(now, 120)
	assert (low, high) == (now, now + timedelta(minutes=120))  # a 2 h reminder: grace 2 h, start still ahead
	low, high = content.reminder_range(now, 1440)
	assert high == now + timedelta(days=1) and low == high - timedelta(minutes=content.REMINDER_GRACE_MINUTES)


def due(start, now, offset):
	low, high = content.reminder_range(now, offset)
	return low < start <= high


def test_a_reminder_is_due_when_its_moment_has_come_and_not_before():
	start = datetime(2027, 3, 2, 10, 0)
	assert not due(start, start - timedelta(minutes=1441), 1440)  # one minute early
	assert due(start, start - timedelta(minutes=1440), 1440)  # exactly the moment
	assert due(start, start - timedelta(minutes=1400), 1440)
	assert due(start, start - timedelta(minutes=1321), 1440)  # still inside the grace
	assert not due(start, start - timedelta(minutes=1319), 1440)  # a missed run is not caught up for ever


def test_no_reminder_after_the_start():
	start = datetime(2027, 3, 2, 10, 0)
	assert not due(start, start, 120)
	assert not due(start, start + timedelta(minutes=1), 120)
	assert due(start, start - timedelta(minutes=1), 120)


def test_the_24_hour_reminder_on_a_day_with_a_clock_change_is_24_real_hours_before():
	kyiv = ZoneInfo("Europe/Kyiv")
	start = (
		datetime(2026, 3, 29, 9, 0, tzinfo=kyiv).astimezone(UTC).replace(tzinfo=None)
	)  # 06:00 UTC, after the change
	moment = start - timedelta(minutes=1440)
	assert moment == datetime(2026, 3, 28, 6, 0)  # 08:00 in Kyiv on the 28th: 24 real hours, not 09:00
	assert due(start, moment, 1440) and not due(start, moment - timedelta(minutes=1), 1440)
	autumn = datetime(2026, 10, 25, 9, 0, tzinfo=kyiv).astimezone(UTC).replace(tzinfo=None)  # 07:00 UTC
	moment = autumn - timedelta(minutes=1440)
	assert moment == datetime(2026, 10, 24, 7, 0) and due(autumn, moment, 1440)


def test_the_key_of_a_reminder_is_booking_offset_and_start():
	start = datetime(2027, 3, 1, 9, 0, 30, 123)
	key = content.reminder_key("BKG-1", 1440, start)
	assert key == ("BKG-1", 1440, datetime(2027, 3, 1, 9, 0))
	assert key == content.reminder_key(
		"BKG-1", 1440, datetime(2027, 3, 1, 9, 0)
	)  # the same reminder, the same key
	assert key != content.reminder_key("BKG-1", 120, start)  # another offset
	assert key != content.reminder_key("BKG-2", 1440, start)  # another booking
	assert key != content.reminder_key(
		"BKG-1", 1440, start + timedelta(hours=1)
	)  # a moved booking: a new reminder
	assert len({content.reminder_key("BKG-1", 1440, start) for _ in range(5)}) == 1


# --- purge ---------------------------------------------------------------------------------------------------------


def test_the_purge_cutoff_is_the_retention_before_now_and_zero_keeps():
	now = datetime(2027, 3, 31, 12, 0)
	assert content.purge_cutoff(now, 30) == datetime(2027, 3, 1, 12, 0)
	assert content.purge_cutoff(now, 1) == now - timedelta(days=1)
	for days in (0, -5, None):
		assert content.purge_cutoff(now, days) is None


def test_a_mail_that_is_being_sent_is_never_purged():
	assert "Sending" in content.PURGE_KEEP_STATUSES


# --- the code of the notify package --------------------------------------------------------------------------------


def test_only_the_sender_renders_jinja_and_only_through_the_escaping_renderer():
	for path in NOTIFY.glob("*.py"):
		code = path.read_text(encoding="utf-8")
		for banned in ("safe_exec", "get_email_from_template", "template="):
			assert banned not in code, (path.name, banned)
		if path.name != "send.py":
			assert "import frappe" not in code or path.name in ("send.py", "reminders.py", "purge.py"), (
				path.name
			)
			assert "import jinja" not in code, path.name
	send = (NOTIFY / "send.py").read_text(encoding="utf-8")
	assert send.count("frappe.render_template") == 1 and "templates.render_mail(" in send
	assert "header=[escape(subject)," in send  # the header title of the wrapper is not escaped by Frappe
	assert "get_email_template(" not in send and 'frappe.get_cached_doc("Email Template"' in send


def test_the_string_coverage_scan_reads_the_notify_package_and_the_new_labels():
	import strings

	scanned = {path.name for path in strings.python_files()}
	assert {"content.py", "send.py", "reminders.py", "purge.py"} <= scanned
	found = strings.all_strings()
	assert "E-mail not sent" in found  # the field of Booking that marks a mail that could not be queued
	assert "An e-mail of this booking could not be queued; the booking itself is valid." in found


def test_a_text_that_frappe_stored_with_entities_is_the_typed_text_and_cannot_make_a_line_end():
	assert content.clean_line("A &lt;b&gt; &amp; c") == "A <b> & c"
	assert content.clean_line("a&#13;&#10;Bcc: x&#x0d;&#x0a;b") == "a Bcc: x b"
	_subject, html = sample_mail(
		"confirmation", "en", booker=content.clean_line("&lt;script&gt;x&lt;/script&gt;")
	)
	assert "&lt;script&gt;x&lt;/script&gt;" in html and "&amp;lt;" not in html and "<script" not in html


def test_only_a_confirmation_to_the_booker_without_a_token_needs_a_new_one():
	for kind, audiences in content.AUDIENCES.items():
		for audience in (content.BOOKER, content.STAFF):
			wanted = kind == "confirmation" and audience == content.BOOKER
			assert content.needs_new_token(kind, audience, None) is wanted, (kind, audience, audiences)
			assert not content.needs_new_token(kind, audience, "held"), (kind, audience)
