"""The pure part of the reports (`foss_booking/reports/logic.py`) against numbers worked out by hand, including the
weeks of the two clock changes of Europe/Kyiv (2026-10-25 and 2027-03-28) and a collective booking."""

from datetime import date, datetime, time, timedelta, timezone

import pytest

from foss_booking.engine import Schedule
from foss_booking.reports import logic

UTC = timezone.utc
KYIV = "Europe/Kyiv"
WORKDAYS = tuple((day, time(9, 0), time(17, 0)) for day in range(5))


def utc(*args):
	return datetime(*args, tzinfo=UTC)


def naive(*args):
	return datetime(*args)


# --- days and periods ------------------------------------------------------------------------------------------------


def test_a_local_day_is_a_half_open_utc_range_of_23_24_or_25_hours():
	low, high = logic.day_bounds(KYIV, date(2027, 3, 28), date(2027, 3, 28))
	assert (low, high) == (naive(2027, 3, 27, 22), naive(2027, 3, 28, 21))  # spring forward: 23 hours
	assert high - low == timedelta(hours=23)
	low, high = logic.day_bounds(KYIV, date(2026, 10, 25), date(2026, 10, 25))
	assert (low, high) == (naive(2026, 10, 24, 21), naive(2026, 10, 25, 22))  # fall back: 25 hours
	low, high = logic.day_bounds(KYIV, date(2027, 1, 10), date(2027, 1, 11))
	assert high - low == timedelta(hours=48)


def test_a_booking_after_local_midnight_belongs_to_the_local_day_not_the_utc_day():
	rows = [
		(naive(2027, 3, 27, 21, 59), "Confirmed"),  # 23:59 local (+02) on the 27th
		(naive(2027, 3, 27, 22, 0), "Confirmed"),  # 00:00 local on the 28th, the day of the clock change
		(naive(2027, 3, 28, 20, 59), "Completed"),  # 23:59 local (+03) on the 28th
		(naive(2027, 3, 28, 21, 0), "Cancelled"),  # 00:00 local on the 29th
	]
	days = logic.count_by_period(rows, KYIV, date(2027, 3, 27), date(2027, 3, 29), "Day")
	assert [(d["label"], d["total"]) for d in days] == [
		("2027-03-27", 1),
		("2027-03-28", 2),
		("2027-03-29", 1),
	]
	assert days[1]["Confirmed"] == 1 and days[1]["Completed"] == 1 and days[2]["Cancelled"] == 1


def test_the_dst_week_has_one_count_per_booking_and_weeks_start_on_monday():
	rows = [
		(naive(2027, 3, 21, 22, 0), "Confirmed"),  # Monday 22nd 00:00 local: first moment of the week
		(naive(2027, 3, 24, 8, 0), "Confirmed"),
		(naive(2027, 3, 28, 20, 30), "No-show"),  # Sunday 28th 23:30 local: still the same week
		(naive(2027, 3, 28, 21, 0), "Confirmed"),  # Monday 29th 00:00 local: the next week
	]
	weeks = logic.count_by_period(rows, KYIV, date(2027, 3, 22), date(2027, 3, 31), "Week")
	assert [(w["label"], w["total"]) for w in weeks] == [("2027-W12", 3), ("2027-W13", 1)]
	assert weeks[0]["No-show"] == 1


def test_the_fall_back_day_counts_both_passes_of_the_repeated_hour_once_each():
	rows = [
		(naive(2026, 10, 25, 0, 30), "Confirmed"),
		(naive(2026, 10, 25, 1, 30), "Confirmed"),
	]  # 03:30 twice
	days = logic.count_by_period(rows, KYIV, date(2026, 10, 25), date(2026, 10, 25), "Day")
	assert days[0]["total"] == 2


def test_months_and_empty_periods():
	rows = [(naive(2027, 3, 31, 21, 30), "Confirmed")]  # 00:30 local on 1 April
	months = logic.count_by_period(rows, KYIV, date(2027, 2, 10), date(2027, 4, 5), "Month")
	assert [(m["label"], m["total"]) for m in months] == [("2027-02", 0), ("2027-03", 0), ("2027-04", 1)]
	assert logic.periods(date(2027, 3, 1), date(2027, 3, 3), "Day") == [date(2027, 3, d) for d in (1, 2, 3)]
	assert logic.periods(date(2027, 12, 20), date(2028, 1, 2), "Month") == [
		date(2027, 12, 1),
		date(2028, 1, 1),
	]
	with pytest.raises(ValueError):
		logic.periods(date(2027, 1, 1), date(2027, 1, 2), "Year")


def test_holds_and_expired_bookings_are_not_counted_and_the_iso_week_label_crosses_the_year():
	rows = [
		(naive(2027, 1, 4, 10), "Pending confirmation"),
		(naive(2027, 1, 4, 10), "Expired"),
		(naive(2027, 1, 4, 10), "Confirmed"),
	]
	week = logic.count_by_period(rows, KYIV, date(2027, 1, 1), date(2027, 1, 4), "Week")
	assert [(w["label"], w["total"]) for w in week] == [("2026-W53", 0), ("2027-W01", 1)]


def test_count_by_key_sorts_by_count_then_name():
	assert logic.count_by_key(["b", "a", "b", "c", "a", "b"]) == [("b", 3), ("a", 2), ("c", 1)]
	assert logic.count_by_key([]) == []


def test_the_range_is_swapped_and_dates_are_parsed():
	assert logic.clip_range(date(2027, 2, 1), date(2027, 1, 1)) == (date(2027, 1, 1), date(2027, 2, 1))
	assert logic.parse_day("2027-03-01 10:00:00") == date(2027, 3, 1) and logic.parse_day(
		date(2027, 1, 1)
	) == date(2027, 1, 1)


# --- rates and lead time ---------------------------------------------------------------------------------------------


def test_the_no_show_rate_is_a_share_of_the_visits_that_were_marked():
	assert (
		logic.no_show_rate(8, 2) == 20.0
		and logic.no_show_rate(0, 0) == 0.0
		and logic.no_show_rate(2, 1) == 33.3
	)


def test_lead_time_is_days_between_creation_and_start_and_never_negative():
	assert logic.lead_days(naive(2027, 3, 1, 0), naive(2027, 3, 3, 12)) == 2.5
	assert logic.lead_days(naive(2027, 3, 1, 12), naive(2027, 3, 1, 12)) == 0.0
	assert (
		logic.lead_days(naive(2027, 3, 2), naive(2027, 3, 1)) == 0.0
	)  # entered after the visit by the staff
	assert logic.lead_days(None, naive(2027, 3, 1)) is None


def test_lead_summary_and_buckets():
	assert logic.lead_summary([1.0, 2.0, 6.0, None]) == {"count": 3, "average": 3.0, "median": 2.0}
	assert logic.lead_summary([]) == {"count": 0, "average": 0.0, "median": 0.0}
	assert [logic.lead_bucket(d) for d in (0, 0.9, 1, 2.9, 3, 7.9, 8, 30.9, 31, 400)] == [
		0,
		0,
		1,
		1,
		2,
		2,
		3,
		3,
		4,
		4,
	]


# --- load ---------------------------------------------------------------------------------------------------------------


def week_schedule(**extra):
	return Schedule(zone=KYIV, weekly=WORKDAYS, **extra)


def test_a_plain_week_has_five_working_days_of_eight_hours():
	low, high = logic.day_bounds(KYIV, date(2027, 3, 15), date(2027, 3, 21))
	assert logic.available_minutes(week_schedule(), [], logic.aware(low), logic.aware(high)) == 5 * 480


def test_the_week_of_the_spring_clock_change_keeps_its_working_days_and_an_override_in_the_gap_is_shorter():
	low, high = logic.day_bounds(KYIV, date(2027, 3, 22), date(2027, 3, 28))
	night = date(2027, 3, 28)  # the Sunday: 03:00-04:00 does not exist
	schedule = week_schedule(overrides={night: ((time(2, 0), time(6, 0)),)})
	assert logic.available_minutes(schedule, [], logic.aware(low), logic.aware(high)) == 5 * 480 + 180


def test_the_week_of_the_autumn_clock_change_counts_the_repeated_hour_twice():
	low, high = logic.day_bounds(KYIV, date(2026, 10, 19), date(2026, 10, 25))
	night = date(2026, 10, 25)  # 03:00-04:00 happens twice
	schedule = week_schedule(overrides={night: ((time(2, 0), time(6, 0)),)})
	assert logic.available_minutes(schedule, [], logic.aware(low), logic.aware(high)) == 5 * 480 + 300


def test_time_off_and_closed_days_are_taken_out():
	low, high = logic.day_bounds(KYIV, date(2027, 3, 15), date(2027, 3, 21))
	wednesday_off = [(utc(2027, 3, 17, 0, 0), utc(2027, 3, 17, 22, 0))]  # all of Wednesday 17th local
	assert (
		logic.available_minutes(week_schedule(), wednesday_off, logic.aware(low), logic.aware(high))
		== 4 * 480
	)
	two_hours = [(utc(2027, 3, 16, 7, 0), utc(2027, 3, 16, 9, 0))]  # 09:00-11:00 local on Tuesday
	assert (
		logic.available_minutes(week_schedule(), two_hours, logic.aware(low), logic.aware(high))
		== 5 * 480 - 120
	)
	closed = week_schedule(closed_days=frozenset({date(2027, 3, 18)}))
	assert logic.available_minutes(closed, [], logic.aware(low), logic.aware(high)) == 4 * 480


def test_the_range_cuts_a_window_and_the_seats_multiply_the_minutes():
	start, end = utc(2027, 3, 15, 7, 0), utc(2027, 3, 15, 9, 0)  # 09:00-11:00 local on Monday
	assert logic.available_minutes(week_schedule(), [], start, end) == 120
	assert logic.available_minutes(week_schedule(), [], start, end, capacity=3) == 360
	assert logic.available_minutes(week_schedule(), [], start, end, capacity=0) == 120


def test_overlapping_time_off_is_not_taken_out_twice():
	low, high = logic.day_bounds(KYIV, date(2027, 3, 15), date(2027, 3, 15))
	off = [
		(utc(2027, 3, 15, 7, 0), utc(2027, 3, 15, 9, 0)),
		(utc(2027, 3, 15, 8, 0), utc(2027, 3, 15, 10, 0)),
	]
	assert logic.available_minutes(week_schedule(), off, logic.aware(low), logic.aware(high)) == 480 - 180


def test_subtract_intervals():
	window = [(utc(2027, 1, 1, 8), utc(2027, 1, 1, 12))]
	cuts = [
		(utc(2027, 1, 1, 9), utc(2027, 1, 1, 10)),
		(utc(2027, 1, 1, 11), utc(2027, 1, 1, 13)),
		(utc(2027, 1, 1, 6), utc(2027, 1, 1, 7)),
	]
	assert logic.subtract_intervals(window, cuts) == [
		(utc(2027, 1, 1, 8), utc(2027, 1, 1, 9)),
		(utc(2027, 1, 1, 10), utc(2027, 1, 1, 11)),
	]
	assert logic.subtract_intervals(window, [(utc(2027, 1, 1, 7), utc(2027, 1, 1, 13))]) == []


def test_booked_minutes_clip_to_the_range_and_a_booking_counts_for_each_person_who_has_it():
	low, high = utc(2027, 3, 15, 7, 0), utc(2027, 3, 15, 15, 0)
	inside = (utc(2027, 3, 15, 8, 0), utc(2027, 3, 15, 8, 30))
	edge = (utc(2027, 3, 15, 14, 30), utc(2027, 3, 15, 15, 30))  # one half hour is out of the range
	assert logic.booked_minutes([inside, edge], low, high) == 30 + 30
	assert logic.overlap_minutes(*inside, utc(2027, 3, 16), utc(2027, 3, 17)) == 0
	# a collective booking of two specialists: each of them is busy for its 30 minutes
	assert [logic.booked_minutes([inside], low, high) for _person in ("anna", "boris")] == [30, 30]


def test_load_percent():
	assert logic.load_percent(240, 480) == 50.0 and logic.load_percent(1, 3) == 33.3
	assert logic.load_percent(0, 0) is None and logic.load_percent(60, 0) is None


def test_to_local_and_aware():
	assert logic.to_local(naive(2027, 3, 28, 1, 0), KYIV) == naive(2027, 3, 28, 4, 0)  # after the change
	assert logic.to_local(naive(2027, 3, 27, 23, 0), KYIV) == naive(2027, 3, 28, 1, 0)  # before the change
	assert logic.aware(naive(2027, 1, 1)).tzinfo == UTC


@pytest.mark.parametrize(
	"text", ["=1+1", "@SUM(A1)", "\tcmd", "\rcmd", "+cmd|' /C calc'!A0", "-2+3+cmd", '=HYPERLINK("x")']
)
def test_a_text_that_a_spreadsheet_could_run_gets_an_apostrophe(text):
	assert logic.csv_safe(text) == "'" + text


@pytest.mark.parametrize(
	"text", ["Anna", "+380 (44) 123-45-67", "-5", "+380501234567", "", None, "a=b", "O'Neil"]
)
def test_a_name_a_phone_number_or_a_figure_is_left_as_it_is(text):
	assert logic.csv_safe(text) == ("" if text is None else text)
