from pathlib import Path

import pytest
from conftest import utc

from foss_booking.engine import Attendee, IcsEvent, parse_ics, write_ics
from foss_booking.engine.ics import escape_text, fold_line, unescape_text

GOLDEN = Path(__file__).parent / "golden"


def make(**kw):
	base = {
		"uid": "ABC123456789@example.com",
		"sequence": 0,
		"method": "REQUEST",
		"start": utc(2026, 3, 30, 9, 0),
		"end": utc(2026, 3, 30, 9, 30),
		"stamp": utc(2026, 3, 1, 8, 0),
		"summary": "Consultation",
		"organizer_email": "info@example.com",
		"organizer_name": "Example, Ltd",
		"location": "Main street 1",
		"description": "Manage: https://example.com/b?x=1",
		"attendees": (
			Attendee("guest@example.org", "Guest", "NEEDS-ACTION", True),
			Attendee("anna@example.com", "Anna", "ACCEPTED", False),
		),
	}
	base.update(kw)
	return IcsEvent(**base)


@pytest.mark.parametrize(
	"name,event",
	[
		("request", make()),
		("cancel", make(method="CANCEL", sequence=1)),
	],
)
def test_golden_files(name, event):
	assert write_ics(event) == (GOLDEN / f"{name}.ics").read_bytes().decode()


def test_text_is_crlf_utc_and_ends_with_crlf():
	text = write_ics(make())
	assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
	assert "DTSTART:20260330T090000Z" in text and "DTEND:20260330T093000Z" in text
	assert text.count("ATTENDEE;") == 2 and "METHOD:REQUEST" in text and "STATUS:CONFIRMED" in text


def test_cancel_keeps_uid_and_marks_status():
	text = write_ics(make(method="CANCEL", sequence=2))
	assert "STATUS:CANCELLED" in text and "SEQUENCE:2" in text and "UID:ABC123456789@example.com" in text


@pytest.mark.parametrize(
	"event",
	[
		make(),
		make(method="CANCEL", sequence=3),
		make(summary="Line1\nLine2; with, special \\ chars", description="Київ, Україна \U0001f600 " * 20),
		make(location="", description="", organizer_name="", attendees=()),
		make(attendees=(Attendee("x@y.z", "", "ACCEPTED", False),)),
		make(uid="a;b,c"),
	],
)
def test_round_trip(event):
	assert parse_ics(write_ics(event)) == event


def test_lines_are_folded_at_75_octets_without_splitting_characters():
	text = write_ics(make(description="Привіт, світе! " * 30))
	for line in text.split("\r\n"):
		assert len(line.encode("utf-8")) <= 75
	assert "\r\n " in text
	assert parse_ics(text).description == "Привіт, світе! " * 30


def test_fold_short_line_unchanged_and_exact_boundary():
	assert fold_line("a" * 75) == "a" * 75
	folded = fold_line("a" * 76)
	assert folded == "a" * 75 + "\r\n a"


@pytest.mark.parametrize("raw", ["a;b", "a,b", "a\\b", "a\nb", "a\r\nb", "plain", ""])
def test_escape_round_trip(raw):
	assert unescape_text(escape_text(raw)) == raw.replace("\r\n", "\n")
	assert "\n" not in escape_text(raw) and ";" not in escape_text(raw).replace("\\;", "")


def test_unescape_keeps_trailing_backslash_and_capital_n():
	assert unescape_text("a\\") == "a\\" and unescape_text("a\\Nb") == "a\nb"


def test_invalid_method_and_naive_time():
	with pytest.raises(ValueError):
		write_ics(make(method="PUBLISH"))
	with pytest.raises(ValueError):
		write_ics(make(start=make().start.replace(tzinfo=None)))


def test_non_utc_input_is_written_in_utc():
	from zoneinfo import ZoneInfo

	local_start = make().start.astimezone(ZoneInfo("Asia/Tokyo"))
	assert "DTSTART:20260330T090000Z" in write_ics(make(start=local_start))


def test_parser_tolerates_lf_tab_folds_and_missing_optional_fields():
	text = write_ics(make(location="", description="")).replace("\r\n", "\n")
	text = text.replace("SUMMARY:Consultation", "SUMMARY:Consul\n\ttation")
	event = parse_ics(text)
	assert event.summary == "Consultation" and event.location == ""
