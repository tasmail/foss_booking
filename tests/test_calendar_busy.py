from datetime import datetime, timedelta, timezone

import pytest

from foss_booking.calendars import busy
from foss_booking.calendars.busy import parse_busy
from foss_booking.calendars.netguard import FeedError
from foss_booking.engine.tz import load_zone

UTC = timezone.utc
KYIV = load_zone("Europe/Kyiv")
LOW, HIGH = datetime(2027, 3, 1, tzinfo=UTC), datetime(2027, 5, 1, tzinfo=UTC)


def utc(*args):
	return datetime(*args, tzinfo=UTC)


def cal(*events):
	return (
		"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
		+ "".join(f"BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n" for e in events)
		+ "END:VCALENDAR\r\n"
	)


def read(*events, low=LOW, high=HIGH, zone=KYIV, tentative=True):
	return parse_busy(cal(*events), low, high, zone, tentative)


def spans(result):
	return [(a.strftime("%m-%d %H:%M"), b.strftime("%m-%d %H:%M")) for a, b in result.intervals]


def test_a_utc_event():
	result = read("DTSTART:20270310T100000Z\r\nDTEND:20270310T113000Z")
	assert spans(result) == [("03-10 10:00", "03-10 11:30")] and not result.skipped and result.events == 1


def test_a_tzid_event_is_converted_with_the_rules_of_its_zone():
	assert spans(
		read("DTSTART;TZID=Europe/Kyiv:20270310T120000\r\nDTEND;TZID=Europe/Kyiv:20270310T130000")
	) == [
		("03-10 10:00", "03-10 11:00")  # +02:00 before the change of the clock
	]
	assert spans(
		read("DTSTART;TZID=Europe/Kyiv:20270401T120000\r\nDTEND;TZID=Europe/Kyiv:20270401T130000")
	) == [
		("04-01 09:00", "04-01 10:00")  # +03:00 after it
	]
	assert spans(read('DTSTART;TZID="America/New_York":20270310T120000\r\nDURATION:PT1H')) == [
		("03-10 17:00", "03-10 18:00")
	]


def test_a_windows_zone_name_is_mapped_and_an_unknown_zone_is_skipped_and_counted():
	assert spans(
		read("DTSTART;TZID=FLE Standard Time:20270310T120000\r\nDTEND;TZID=FLE Standard Time:20270310T130000")
	) == [("03-10 10:00", "03-10 11:00")]
	result = read("DTSTART;TZID=Mars/Olympus:20270310T120000\r\nDTEND;TZID=Mars/Olympus:20270310T130000")
	assert result.intervals == [] and result.skipped == {"unknown_zone": 1}


def test_a_floating_time_is_read_in_the_zone_of_the_schedule():
	assert spans(read("DTSTART:20270310T120000\r\nDTEND:20270310T130000")) == [("03-10 10:00", "03-10 11:00")]
	assert spans(read("DTSTART:20270310T120000\r\nDTEND:20270310T130000", zone=load_zone("UTC"))) == [
		("03-10 12:00", "03-10 13:00")
	]


def test_an_all_day_event_covers_the_whole_local_days():
	assert spans(read("DTSTART;VALUE=DATE:20270310\r\nDTEND;VALUE=DATE:20270312")) == [
		("03-09 22:00", "03-11 22:00")
	]
	assert spans(read("DTSTART;VALUE=DATE:20270310")) == [
		("03-09 22:00", "03-10 22:00")
	]  # one day without DTEND


def test_an_all_day_event_on_the_day_the_clock_goes_forward_is_23_hours_long():
	((start, end),) = read("DTSTART;VALUE=DATE:20270328\r\nDTEND;VALUE=DATE:20270329").intervals
	assert (end - start) == timedelta(hours=23) and start == utc(2027, 3, 27, 22)


def test_free_and_cancelled_events_do_not_block():
	base = "DTSTART:20270310T100000Z\r\nDTEND:20270310T110000Z"
	assert read(base + "\r\nTRANSP:TRANSPARENT").intervals == []
	assert read(base + "\r\nSTATUS:CANCELLED").intervals == []
	assert spans(read(base + "\r\nTRANSP:OPAQUE\r\nSTATUS:CONFIRMED")) == [("03-10 10:00", "03-10 11:00")]


def test_a_tentative_event_follows_the_setting():
	event = "DTSTART:20270310T100000Z\r\nDTEND:20270310T110000Z\r\nSTATUS:TENTATIVE"
	assert spans(read(event, tentative=True)) == [("03-10 10:00", "03-10 11:00")]
	assert read(event, tentative=False).intervals == []


def test_duration_instead_of_dtend():
	assert spans(read("DTSTART:20270310T100000Z\r\nDURATION:PT1H30M")) == [("03-10 10:00", "03-10 11:30")]
	assert spans(read("DTSTART:20270310T100000Z\r\nDURATION:P1D")) == [("03-10 10:00", "03-11 10:00")]
	assert read("DTSTART:20270310T100000Z\r\nDURATION:garbage").skipped == {"invalid": 1}
	assert read("DTSTART:20270310T100000Z").intervals == []  # an instant blocks nothing


def test_what_is_outside_the_range_or_broken_does_not_count():
	assert read("DTSTART:20260310T100000Z\r\nDTEND:20260310T110000Z").intervals == []
	assert read("DTSTART:20270610T100000Z\r\nDTEND:20270610T110000Z").intervals == []
	assert read("DTEND:20270310T110000Z").skipped == {"invalid": 1}
	assert read("DTSTART:garbage").skipped == {"invalid": 1}
	assert read("DTSTART:20270310T110000Z\r\nDTEND:20270310T100000Z").skipped == {"invalid": 1}
	assert read("DTSTART:20270310T100000Z\r\nDTEND;VALUE=DATE:20270311").skipped == {"invalid": 1}
	assert spans(read("DTSTART:20270228T230000Z\r\nDTEND:20270301T010000Z")) == [
		("03-01 00:00", "03-01 01:00")
	]  # clipped


def test_overlapping_and_touching_events_are_merged():
	result = read(
		"DTSTART:20270310T100000Z\r\nDTEND:20270310T110000Z",
		"DTSTART:20270310T110000Z\r\nDTEND:20270310T120000Z",
		"DTSTART:20270310T103000Z\r\nDTEND:20270310T104500Z",
		"DTSTART:20270310T140000Z\r\nDTEND:20270310T150000Z",
	)
	assert spans(result) == [("03-10 10:00", "03-10 12:00"), ("03-10 14:00", "03-10 15:00")]


def test_an_alarm_and_a_time_zone_definition_are_not_read_as_events():
	text = (
		"BEGIN:VCALENDAR\r\nBEGIN:VTIMEZONE\r\nTZID:X\r\nBEGIN:STANDARD\r\nDTSTART:20270101T000000\r\nRRULE:FREQ=YEARLY\r\n"
		"END:STANDARD\r\nEND:VTIMEZONE\r\nBEGIN:VEVENT\r\nDTSTART:20270310T100000Z\r\nDTEND:20270310T110000Z\r\n"
		"BEGIN:VALARM\r\nTRIGGER:-PT15M\r\nDTSTART:20270101T000000Z\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
	)
	result = parse_busy(text, LOW, HIGH, KYIV)
	assert spans(result) == [("03-10 10:00", "03-10 11:00")] and result.events == 1


def test_titles_and_attendees_are_never_kept():
	result = read(
		"DTSTART:20270310T100000Z\r\nDTEND:20270310T110000Z\r\nSUMMARY:Secret surgery\r\nATTENDEE:mailto:a@b.c"
	)
	assert "Secret" not in repr(result) and "a@b.c" not in repr(result)


def test_a_folded_line_is_unfolded():
	assert spans(read("DTSTART:2027031\r\n 0T100000Z\r\nDTEND:20270310T110000Z")) == [
		("03-10 10:00", "03-10 11:00")
	]


def test_a_text_that_is_not_a_calendar_is_refused():
	for text in ("<html>hello</html>", "", "BEGIN:VEVENT\r\nEND:VEVENT"):
		with pytest.raises(FeedError) as error:
			parse_busy(text, LOW, HIGH, KYIV)
		assert error.value.code == "not_calendar"


# --- recurrence --------------------------------------------------------------------------------------------------


def starts(result):
	return [a.strftime("%m-%d %H:%M") for a, _ in result.intervals]


def rr(rule, start="DTSTART;TZID=Europe/Kyiv:20270301T090000", length="DURATION:PT30M", extra=""):
	return read(f"{start}\r\n{length}\r\nRRULE:{rule}" + (f"\r\n{extra}" if extra else ""))


RECURRENCE_TABLE = [
	# rule, expected UTC starts (Kyiv: +02:00 until 28 March 03:00, then +03:00)
	("FREQ=DAILY;COUNT=3", ["03-01 07:00", "03-02 07:00", "03-03 07:00"]),
	("FREQ=DAILY;INTERVAL=2;COUNT=3", ["03-01 07:00", "03-03 07:00", "03-05 07:00"]),
	("FREQ=DAILY;UNTIL=20270303T235959Z", ["03-01 07:00", "03-02 07:00", "03-03 07:00"]),
	("FREQ=DAILY;UNTIL=20270302", ["03-01 07:00", "03-02 07:00"]),
	("FREQ=DAILY;BYDAY=MO,WE;COUNT=3", ["03-01 07:00", "03-03 07:00", "03-08 07:00"]),
	("FREQ=WEEKLY;COUNT=3", ["03-01 07:00", "03-08 07:00", "03-15 07:00"]),
	("FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=4", ["03-01 07:00", "03-03 07:00", "03-05 07:00", "03-08 07:00"]),
	(
		"FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;COUNT=4",
		["03-02 07:00", "03-04 07:00", "03-16 07:00", "03-18 07:00"],
	),
	("FREQ=MONTHLY;COUNT=3", ["03-01 07:00", "04-01 06:00"]),  # the third is on 1 May: outside the range
	("FREQ=MONTHLY;BYMONTHDAY=15,-1;COUNT=4", ["03-15 07:00", "03-31 06:00", "04-15 06:00", "04-30 06:00"]),
	("FREQ=MONTHLY;BYDAY=2TU;COUNT=2", ["03-09 07:00", "04-13 06:00"]),
	("FREQ=MONTHLY;BYDAY=-1FR;COUNT=2", ["03-26 07:00", "04-30 06:00"]),
	(
		"FREQ=MONTHLY;BYDAY=MO;COUNT=6",
		["03-01 07:00", "03-08 07:00", "03-15 07:00", "03-22 07:00", "03-29 06:00", "04-05 06:00"],
	),
	("FREQ=YEARLY;COUNT=2", ["03-01 07:00"]),
]


@pytest.mark.parametrize(("rule", "expected"), RECURRENCE_TABLE)
def test_recurrence_table(rule, expected):
	assert starts(rr(rule)) == expected


def test_a_daily_event_keeps_its_local_time_across_the_change_of_the_clock():
	"""Kyiv moves its clock at 03:00 local on 28 March 2027: 09:00 local is 07:00 UTC before and 06:00 UTC after."""
	result = rr("FREQ=DAILY;COUNT=6", start="DTSTART;TZID=Europe/Kyiv:20270325T090000")
	assert starts(result) == [
		"03-25 07:00",
		"03-26 07:00",
		"03-27 07:00",
		"03-28 06:00",
		"03-29 06:00",
		"03-30 06:00",
	]


def test_an_occurrence_in_the_hour_that_does_not_exist_takes_the_instant_of_the_change():
	# 03:30 local on 28 March does not exist in Kyiv (03:00 -> 04:00): the first instant at or after it is 04:00 local = 01:00 UTC
	result = rr("FREQ=DAILY;COUNT=2", start="DTSTART;TZID=Europe/Kyiv:20270327T033000")
	assert starts(result) == ["03-27 01:30", "03-28 01:00"]


def test_an_occurrence_in_the_repeated_hour_takes_its_first_pass():
	# Kyiv falls back on 31 October 2027 at 04:00 local (to 03:00); 03:30 happens twice, the first is +03:00 = 00:30 UTC
	result = parse_busy(
		cal("DTSTART;TZID=Europe/Kyiv:20271030T033000\r\nDURATION:PT30M\r\nRRULE:FREQ=DAILY;COUNT=2"),
		utc(2027, 10, 1),
		utc(2027, 12, 1),
		KYIV,
	)
	assert starts(result) == ["10-30 00:30", "10-31 00:30"]


def test_a_utc_recurrence_does_not_follow_the_clock():
	result = rr("FREQ=DAILY;COUNT=6", start="DTSTART:20270325T090000Z")
	assert starts(result) == [
		"03-25 09:00",
		"03-26 09:00",
		"03-27 09:00",
		"03-28 09:00",
		"03-29 09:00",
		"03-30 09:00",
	]


def test_exdate_removes_one_occurrence():
	for extra in (
		"EXDATE;TZID=Europe/Kyiv:20270302T090000",
		"EXDATE:20270302T070000Z",
		"EXDATE;TZID=Europe/Kyiv:20270302T090000,20270303T090000",
	):
		result = rr("FREQ=DAILY;COUNT=4", extra=extra)
		assert (
			"03-02 07:00" not in starts(result)
			and "03-01 07:00" in starts(result)
			and "03-04 07:00" in starts(result)
		)
	assert starts(
		rr("FREQ=DAILY;COUNT=4", extra="EXDATE;TZID=Europe/Kyiv:20270302T090000,20270303T090000")
	) == [
		"03-01 07:00",
		"03-04 07:00",
	]


def test_exdate_still_counts_toward_count():
	assert starts(rr("FREQ=DAILY;COUNT=3", extra="EXDATE;TZID=Europe/Kyiv:20270302T090000")) == [
		"03-01 07:00",
		"03-03 07:00",
	]


def test_exdate_of_an_all_day_occurrence():
	result = read(
		"DTSTART;VALUE=DATE:20270301\r\nDTEND;VALUE=DATE:20270302\r\nRRULE:FREQ=DAILY;COUNT=3\r\nEXDATE;VALUE=DATE:20270302"
	)
	assert len(result.intervals) == 2 and utc(2027, 3, 1, 22) not in [
		a for a, _ in result.intervals
	]  # 2 March is out
	assert starts(result) == ["03-01 00:00", "03-02 22:00"]  # the first is cut at the start of the range


def test_an_all_day_recurrence_in_local_days():
	result = read("DTSTART;VALUE=DATE:20270301\r\nDTEND;VALUE=DATE:20270302\r\nRRULE:FREQ=WEEKLY;COUNT=2")
	assert [(a.strftime("%m-%d %H:%M"), b.strftime("%m-%d %H:%M")) for a, b in result.intervals] == [
		("03-01 00:00", "03-01 22:00"),  # cut at the start of the range
		("03-07 22:00", "03-08 22:00"),
	]


def test_a_rule_from_years_ago_jumps_to_the_range_and_a_huge_count_hits_the_limit():
	old = "DTSTART;TZID=Europe/Kyiv:20100301T090000"
	assert starts(rr("FREQ=DAILY;UNTIL=20270303T000000Z", start=old)) == ["03-01 07:00", "03-02 07:00"]
	assert starts(rr("FREQ=WEEKLY;BYDAY=MO", start=old))[0] == "03-01 07:00"
	assert starts(rr("FREQ=MONTHLY;BYMONTHDAY=1", start=old)) == ["03-01 07:00", "04-01 06:00"]
	huge = rr("FREQ=DAILY;COUNT=1000000", start="DTSTART;TZID=Europe/Kyiv:19900301T090000")
	assert huge.intervals == [] and huge.skipped == {"recurrence_limit": 1}


def test_a_month_without_the_day_is_skipped_not_moved():
	result = rr("FREQ=MONTHLY;COUNT=3", start="DTSTART:20270131T100000Z")
	assert starts(result) == ["03-31 10:00"]  # no 31 February; the next is 31 March; 30 April has none


def test_29_february_yearly_skips_years_without_it():
	result = parse_busy(
		cal("DTSTART:20240229T100000Z\r\nDURATION:PT1H\r\nRRULE:FREQ=YEARLY"),
		utc(2027, 1, 1),
		utc(2029, 1, 1),
		KYIV,
	)
	assert starts(result) == ["02-29 10:00"] and result.intervals[0][0].year == 2028


@pytest.mark.parametrize(
	"rule",
	[
		"FREQ=HOURLY;COUNT=3",
		"FREQ=MINUTELY",
		"FREQ=DAILY;BYHOUR=9",
		"FREQ=MONTHLY;BYSETPOS=1;BYDAY=MO",
		"FREQ=YEARLY;BYMONTH=3",
		"FREQ=YEARLY;BYDAY=MO",
		"FREQ=WEEKLY;BYDAY=2MO",
		"FREQ=DAILY;COUNT=3;UNTIL=20270320T000000Z",
		"FREQ=DAILY;INTERVAL=0",
		"FREQ=DAILY;COUNT=0",
		"FREQ=DAILY;BYMONTHDAY=3",
		"FREQ=MONTHLY;BYMONTHDAY=0",
		"FREQ=MONTHLY;BYDAY=MO;BYMONTHDAY=3",
		"FREQ=WEEKLY;INTERVAL=2;BYDAY=SU;WKST=SU",
		"INTERVAL=2",
		"FREQ=DAILY;FREQ=DAILY",
		"FREQ=DAILY;X-WHATEVER=1",
		"FREQ=MONTHLY;BYDAY=XX",
	],
)
def test_an_unsupported_rule_is_skipped_and_counted_never_guessed(rule):
	result = rr(rule)
	assert result.intervals == [] and result.skipped == {"unsupported_rule": 1}


def test_rdate_and_a_future_range_are_unsupported():
	assert read("DTSTART:20270310T100000Z\r\nDURATION:PT1H\r\nRDATE:20270311T100000Z").skipped == {
		"unsupported_rule": 1
	}
	result = read(
		"UID:x\r\nRECURRENCE-ID;RANGE=THISANDFUTURE:20270310T100000Z\r\nDTSTART:20270310T120000Z\r\nDURATION:PT1H"
	)
	assert result.skipped == {"unsupported_rule": 1}


def test_one_bad_event_does_not_hide_the_good_ones():
	result = read(
		"DTSTART:20270310T100000Z\r\nDTEND:20270310T110000Z",
		"DTSTART:20270312T100000Z\r\nDURATION:PT1H\r\nRRULE:FREQ=HOURLY",
	)
	assert spans(result) == [("03-10 10:00", "03-10 11:00")] and result.skipped == {"unsupported_rule": 1}


def test_an_override_replaces_one_occurrence_and_a_cancelled_one_removes_it():
	master = "UID:m1\r\nDTSTART:20270301T090000Z\r\nDURATION:PT1H\r\nRRULE:FREQ=DAILY;COUNT=3"
	moved = "UID:m1\r\nRECURRENCE-ID:20270302T090000Z\r\nDTSTART:20270302T150000Z\r\nDURATION:PT1H"
	assert starts(read(master, moved)) == ["03-01 09:00", "03-02 15:00", "03-03 09:00"]
	cancelled = "UID:m1\r\nRECURRENCE-ID:20270302T090000Z\r\nDTSTART:20270302T090000Z\r\nDURATION:PT1H\r\nSTATUS:CANCELLED"
	assert starts(read(master, cancelled)) == ["03-01 09:00", "03-03 09:00"]
	free = moved + "\r\nTRANSP:TRANSPARENT"
	assert starts(read(master, free)) == ["03-01 09:00", "03-03 09:00"]
	assert (
		starts(
			read(
				master,
				"UID:other\r\nRECURRENCE-ID:20270302T090000Z\r\nDTSTART:20270302T150000Z\r\nDURATION:PT1H",
			)
		)[1]
		== "03-02 09:00"
	)


def test_limits_refuse_a_calendar_that_cannot_be_read_whole(monkeypatch):
	events = [f"DTSTART:20270310T{h:02d}0000Z\r\nDURATION:PT10M" for h in range(10)]
	monkeypatch.setattr(busy, "MAX_EVENTS", 5)
	with pytest.raises(FeedError) as error:
		read(*events)
	assert error.value.code == "too_big"
	monkeypatch.setattr(busy, "MAX_EVENTS", 100)
	monkeypatch.setattr(busy, "MAX_INTERVALS", 3)
	with pytest.raises(FeedError):
		read("DTSTART:20270301T090000Z\r\nDURATION:PT1H\r\nRRULE:FREQ=DAILY;COUNT=10")


def test_old_events_do_not_count_toward_the_event_limit(monkeypatch):
	monkeypatch.setattr(busy, "MAX_EVENTS", 2)
	old = [f"DTSTART:2020{m:02d}10T100000Z\r\nDURATION:PT1H" for m in range(1, 10)]
	assert read(*old, "DTSTART:20270310T100000Z\r\nDURATION:PT1H").events == 1


def test_a_many_event_feed_is_read_fast():
	import time

	events = [
		f"DTSTART:20270{3 + i % 2}{10 + i % 15}T{i % 24:02d}0000Z\r\nDURATION:PT10M" for i in range(4000)
	]
	started = time.monotonic()
	result = read(*events)
	assert time.monotonic() - started < 3 and result.events == 4000


def test_a_fold_bomb_is_refused_or_read_fast_and_a_long_line_is_cut():
	import time

	bomb = (
		"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20270310T100000Z\r\nSUMMARY:x\r\n"
		+ " y\r\n" * 450_000
		+ "END:VEVENT\r\nEND:VCALENDAR\r\n"
	)
	assert len(bomb) > 1_800_000
	started = time.monotonic()
	with pytest.raises(FeedError) as error:
		parse_busy(bomb, LOW, HIGH, KYIV)
	assert error.value.code == "too_big" and time.monotonic() - started < 2
	few = (
		"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20270310T100000Z\r\nDURATION:PT1H\r\nSUMMARY:x\r\n"
		+ " y" * 900_000
		+ "\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
	)
	started = time.monotonic()
	result = parse_busy(few, LOW, HIGH, KYIV)
	assert spans(result) == [("03-10 10:00", "03-10 11:00")] and time.monotonic() - started < 2


def test_one_huge_line_does_not_take_long():
	import time

	text = (
		"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDESCRIPTION:"
		+ "x" * 1_900_000
		+ "\r\nDTSTART:20270310T100000Z\r\nDURATION:PT1H\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
	)
	started = time.monotonic()
	assert len(parse_busy(text, LOW, HIGH, KYIV).intervals) == 1 and time.monotonic() - started < 1
