"""The days of a rental calendar (`engine/rental_days.py`): the starts and the ends a visitor can pick, and the proof that
they are the ones the booking itself gives (`rental.check_interval` and `rental.free_units`), on fixed scenarios and on
random ones, over the clock changes of Europe/Kyiv and over month boundaries."""

import random
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import needs_tzdata, utc

from foss_booking.engine import Booked, Resource, Rules, Schedule, rental
from foss_booking.engine.rental import RentalError
from foss_booking.engine.rental_days import Days

pytestmark = needs_tzdata
KYIV = ZoneInfo("Europe/Kyiv")
ZONE = "Europe/Kyiv"
NOW = utc(2026, 12, 1, 6, 0)  # 08:00 in Kyiv
WEEK = Schedule(ZONE, weekly=tuple((d, time(8), time(20)) for d in range(5)))


def unit(name="a", schedule=None, **kwargs):
	return Resource(name, schedule or rental.always(ZONE), **kwargs)


def days(units, rules=None, min_hours=1, max_hours=None, step=60, now=NOW, low=None, high=None):
	rules = rules or Rules(duration=60, step=60)
	return Days(
		rules,
		units,
		now,
		ZONE,
		min_hours,
		max_hours,
		step,
		low or utc(2026, 11, 20),
		high or utc(2027, 1, 20),
	)


def hours(found, day):
	"""The local `HH:MM` of the instants of a day."""
	return [instant.astimezone(KYIV).strftime("%H:%M") for instant in found.get(day, [])]


# --- starts -------------------------------------------------------------------------------------------------------


def test_a_unit_without_a_schedule_offers_every_step_of_every_future_day():
	found = days([unit()], step=30).starts(2026, 12)
	assert hours(found, "2026-12-05") == [f"{h:02d}:{m}" for h in range(24) for m in ("00", "30")]
	assert "2026-11-30" not in found
	# today: nothing before now (08:00 local); the grid itself starts at midnight
	assert hours(found, "2026-12-01")[0] == "08:00"
	assert list(found)[-1] == "2026-12-31" and len(found) == 31


def test_closed_nights_and_weekends_leave_no_start_and_the_end_of_the_day_needs_an_end_after_it():
	found = days([unit(schedule=WEEK)], min_hours=1).starts(2026, 12)
	# a Friday: working 08:00-20:00, every hour from 08:00 to 19:00 can start (the last minute of the end must be inside)
	assert hours(found, "2026-12-04") == [f"{h:02d}:00" for h in range(8, 20)]
	assert "2026-12-05" not in found and "2026-12-06" not in found  # Saturday and Sunday
	assert hours(found, "2026-12-07") == [f"{h:02d}:00" for h in range(8, 20)]


def test_a_minimum_longer_than_the_day_still_offers_the_late_starts_when_the_end_can_come_the_next_morning():
	# 8 h minimum: a start at 18:00 ends at 02:00, outside the hours, so the first valid end is 09:00 the next day
	found = days([unit(schedule=WEEK)], min_hours=8).starts(2026, 12)
	assert hours(found, "2026-12-02")[-1] == "19:00"  # Wednesday: ends Thursday 09:00 and later
	# Friday 19:00: the next valid end is Monday 09:00, still inside the default maximum
	assert hours(found, "2026-12-04")[-1] == "19:00"


def test_a_maximum_shorter_than_the_wait_for_the_next_opening_removes_the_start():
	found = days([unit(schedule=WEEK)], min_hours=8, max_hours=12).starts(2026, 12)
	# Wednesday 19:00 + 8 h = 03:00; the first end in hours is 08:01 on Thursday = 13 h: too long
	assert hours(found, "2026-12-02") == [f"{h:02d}:00" for h in range(8, 13)]


def test_an_existing_booking_removes_the_starts_that_cannot_reach_their_minimum():
	booking = Booked(utc(2026, 12, 8, 6), utc(2026, 12, 8, 10))  # 08:00-12:00 local
	found = days([unit(bookings=(booking,))], min_hours=3).starts(2026, 12)
	day = hours(found, "2026-12-08")
	assert "07:00" not in day and "05:00" in day  # 05:00-08:00 ends as the booking starts
	assert "08:00" not in day and "11:00" not in day and "12:00" in day
	assert "06:00" not in day and "07:00" not in day  # 06:00-09:00 and 07:00-10:00 hit it


def test_two_units_offer_a_start_when_either_is_free():
	booking = Booked(utc(2026, 12, 8, 6), utc(2026, 12, 8, 10))
	one = days([unit("a", bookings=(booking,))]).starts(2026, 12)
	two = days([unit("a", bookings=(booking,)), unit("b")]).starts(2026, 12)
	assert "08:00" not in hours(one, "2026-12-08") and "08:00" in hours(two, "2026-12-08")


def test_a_unit_with_room_for_two_at_once_still_offers_the_time_of_one_booking():
	booking = Booked(utc(2026, 12, 8, 6), utc(2026, 12, 8, 10))
	assert "08:00" in hours(days([unit(capacity=2, bookings=(booking,))]).starts(2026, 12), "2026-12-08")
	both = (booking, Booked(utc(2026, 12, 8, 6), utc(2026, 12, 8, 10)))
	assert "08:00" not in hours(days([unit(capacity=2, bookings=both)]).starts(2026, 12), "2026-12-08")


def test_time_off_the_notice_and_the_horizon_limit_the_starts():
	off = unit(time_off=((utc(2026, 12, 8, 0), utc(2026, 12, 9, 0)),))
	found = days([off]).starts(2026, 12)  # time off from 02:00 on the 8th to 02:00 on the 9th, local
	assert hours(found, "2026-12-08") == ["00:00", "01:00"] and hours(found, "2026-12-09")[0] == "02:00"
	notice = Rules(duration=60, step=60, min_notice=180)
	assert hours(days([unit()], rules=notice).starts(2026, 12), "2026-12-01")[0] == "11:00"
	horizon = Rules(duration=60, step=60, horizon_days=2)  # today, tomorrow and the day after
	found = days([unit()], rules=horizon).starts(2026, 12)
	assert list(found) == ["2026-12-01", "2026-12-02", "2026-12-03"]


def test_the_closed_day_and_the_override_of_a_schedule_are_followed():
	from datetime import date

	schedule = Schedule(
		ZONE,
		weekly=tuple((d, time(8), time(20)) for d in range(7)),
		closed_days=frozenset({date(2026, 12, 9)}),
		overrides={date(2026, 12, 10): ((time(10), time(12)),)},
	)
	found = days([unit(schedule=schedule)]).starts(2026, 12)
	assert "2026-12-09" not in found
	assert hours(found, "2026-12-10") == ["10:00", "11:00"]


def test_a_month_has_only_its_own_days_and_the_edges_belong_to_the_neighbours():
	found = days([unit()], step=60).starts(2027, 2)
	assert next(iter(found)) == "2027-02-01" and list(found)[-1] == "2027-02-28"
	found = days([unit()]).starts(2026, 12)
	assert hours(found, "2026-12-31")[-1] == "23:00" and "2027-01-01" not in found


# --- clock changes ------------------------------------------------------------------------------------------------


def test_the_spring_gap_has_no_start_and_the_autumn_hour_is_offered_once():
	now = utc(2027, 3, 1)
	found = Days(
		Rules(duration=60, step=60), [unit()], now, ZONE, 1, None, 60, utc(2027, 3, 1), utc(2027, 4, 1)
	)
	assert hours(found.starts(2027, 3), "2027-03-28") == [f"{h:02d}:00" for h in range(24) if h != 3]
	now = utc(2027, 10, 1)
	found = Days(
		Rules(duration=60, step=60), [unit()], now, ZONE, 1, None, 60, utc(2027, 10, 1), utc(2027, 11, 1)
	)
	day = found.starts(2027, 10)["2027-10-31"]
	assert [i.astimezone(KYIV).strftime("%H:%M") for i in day].count("03:00") == 1
	assert len(day) == 24 and len(set(day)) == 24


def test_a_start_just_before_the_gap_may_end_after_it_and_the_ends_skip_the_missing_hour():
	now = utc(2027, 3, 1)
	found = Days(
		Rules(duration=60, step=60), [unit()], now, ZONE, 1, 12, 60, utc(2027, 3, 1), utc(2027, 4, 1)
	)
	start = utc(2027, 3, 27, 22)  # 00:00 on the 28th local
	ends = found.ends(start, 2027, 3)
	assert hours(ends, "2027-03-28")[:4] == ["01:00", "02:00", "04:00", "05:00"]  # no 03:00
	assert all(KYIV.utcoffset(datetime(2027, 3, 28, 12)) for _ in [0])


def test_the_ends_over_the_autumn_change_are_the_first_pass_of_the_repeated_hour_as_the_form_takes_it():
	now = utc(2027, 10, 1)
	found = Days(
		Rules(duration=60, step=60), [unit()], now, ZONE, 1, 12, 60, utc(2027, 10, 1), utc(2027, 11, 1)
	)
	ends = found.ends(utc(2027, 10, 30, 19), 2027, 10)["2027-10-31"]  # from 22:00 on the 30th, local
	assert (
		utc(2027, 10, 31, 0) in ends and utc(2027, 10, 31, 1) not in ends
	)  # 03:00 the first time, never the second
	assert [i.astimezone(KYIV).strftime("%H:%M") for i in ends[:5]] == [
		"00:00",
		"01:00",
		"02:00",
		"03:00",
		"04:00",
	]
	assert ends[3:5] == [
		utc(2027, 10, 31, 0),
		utc(2027, 10, 31, 2),
	]  # 04:00 is two hours after the first 03:00 pass


def test_an_end_on_the_first_day_of_the_next_month_is_listed_under_that_month_only():
	found = days([unit()], max_hours=48)
	start = utc(2026, 12, 30, 22)  # 00:00 on the 31st local
	december = found.ends(start, 2026, 12)
	january = found.ends(start, 2027, 1)
	assert hours(december, "2026-12-31")[0] == "01:00" and "2027-01-01" not in december
	assert hours(january, "2027-01-01")[0] == "00:00" and hours(january, "2027-01-02")[-1] == "00:00"


# --- ends ---------------------------------------------------------------------------------------------------------


def test_the_ends_run_from_the_minimum_to_the_maximum_on_the_step():
	found = days([unit()], min_hours=2, max_hours=5, step=60).ends(utc(2026, 12, 8, 6), 2026, 12)
	assert hours(found, "2026-12-08") == ["10:00", "11:00", "12:00", "13:00"]
	assert list(found) == ["2026-12-08"]


def test_the_ends_stop_where_a_booking_starts():
	booking = Booked(utc(2026, 12, 8, 12), utc(2026, 12, 8, 14))
	found = days([unit(bookings=(booking,))], min_hours=1, max_hours=24).ends(utc(2026, 12, 8, 6), 2026, 12)
	assert hours(found, "2026-12-08") == ["09:00", "10:00", "11:00", "12:00", "13:00", "14:00"]
	assert list(found) == ["2026-12-08"]  # 12:00 UTC is 14:00 local: ends up to 14:00 local


def test_the_ends_of_a_working_week_are_inside_the_hours_and_jump_over_the_nights():
	found = days([unit(schedule=WEEK)], min_hours=1, max_hours=72).ends(
		utc(2026, 12, 4, 6), 2026, 12
	)  # Friday 08:00
	assert hours(found, "2026-12-04") == [f"{h:02d}:00" for h in range(9, 21)]
	assert "2026-12-05" not in found and "2026-12-06" not in found
	assert "2026-12-07" not in found  # Monday 08:00 is 72 h on, but its last minute is before the opening


def test_a_start_that_is_not_possible_has_no_ends():
	assert days([unit(schedule=WEEK)]).ends(utc(2026, 12, 5, 8), 2026, 12) == {}  # a Saturday
	assert days([unit()]).ends(utc(2026, 11, 30, 8), 2026, 12) == {}  # the past


def test_settings_and_instants_are_checked():
	with pytest.raises(RentalError):
		days([unit()], min_hours=0)
	with pytest.raises(ValueError):
		days([unit()]).ends(datetime(2026, 12, 8, 6), 2026, 12)


# --- against the booking itself -----------------------------------------------------------------------------------


def random_unit(rng, name):
	schedule = None
	if rng.random() < 0.6:
		rows = []
		for weekday in range(7):
			if rng.random() < 0.7:
				begin = rng.choice([0, 6, 8, 9])
				rows.append((weekday, time(begin), time(rng.choice([12, 18, 20]) % 24)))
		schedule = Schedule(ZONE, weekly=tuple(rows))
	base = utc(2027, 3, 24)
	bookings = []
	for _ in range(rng.randint(0, 4)):
		begin = base + timedelta(hours=rng.randint(0, 24 * 12))
		bookings.append(Booked(begin, begin + timedelta(hours=rng.randint(1, 30))))
	spans = []
	for _ in range(rng.randint(0, 1)):
		begin = base + timedelta(hours=rng.randint(0, 24 * 12))
		spans.append((begin, begin + timedelta(hours=rng.randint(1, 60))))
	rules = Rules(
		duration=60, step=60, buffer_before=rng.choice([0, 0, 60]), min_notice=rng.choice([0, 0, 120])
	)
	return unit(
		name,
		schedule,
		sort_order=rng.randint(0, 3),
		capacity=rng.choice([1, 1, 2]),
		bookings=tuple(bookings),
		time_off=tuple(spans),
		rules=rules if rng.random() < 0.3 else None,
	)


def reference_ends(rules, units, now, start, step, min_hours, max_hours):
	"""Every end on the grid that `check_interval` accepts and `free_units` gives a unit, found one by one."""
	found = set()
	local = start.astimezone(KYIV).replace(tzinfo=None)
	for k in range(
		1, (min(max_hours or 744, 744) * 60 + 180) // step + 1
	):  # the wall clock may be an hour longer
		end = local + timedelta(minutes=step * k)
		try:
			interval = rental.check_interval(KYIV, local, end, min_hours, max_hours, step)
		except RentalError:
			continue
		if interval.start == start and rental.free_units(rules, units, now, start, interval.end, ZONE):
			found.add(interval.end)
	return found


@pytest.mark.parametrize("seed", range(6))
def test_the_starts_and_the_ends_are_the_ones_the_booking_gives(seed):
	rng = random.Random(seed)
	units = [random_unit(rng, name) for name in ("a", "b", "c")[: rng.randint(1, 3)]]
	rules = Rules(
		duration=60, step=60, buffer_after=rng.choice([0, 30]), horizon_days=rng.choice([None, None, 9])
	)
	now = utc(2027, 3, 23, 6)
	step, min_hours, max_hours = rng.choice([60, 120]), rng.choice([1, 3, 8]), rng.choice([12, 30, 48])
	calendar = Days(rules, units, now, ZONE, min_hours, max_hours, step, utc(2027, 3, 1), utc(2027, 4, 5))
	starts = calendar.starts(2027, 3)
	# the same answer from the reference, day by day, over the spring change of the 28th
	for day in (24, 25, 27, 28, 29, 30):
		wanted = []
		for minute in range(0, 1440, step):
			naive = datetime(2027, 3, day, minute // 60, minute % 60)
			instants = rental.wall_instants(KYIV, naive)
			if instants and reference_ends(rules, units, now, instants[0], step, min_hours, max_hours):
				wanted.append(instants[0])
		assert starts.get(f"2027-03-{day:02d}", []) == wanted, (seed, day)
	for day in (25, 28, 29):
		for start in starts.get(f"2027-03-{day:02d}", [])[:2]:
			got = {end for ends in calendar.ends(start, 2027, 3).values() for end in ends}
			expected = {
				end
				for end in reference_ends(rules, units, now, start, step, min_hours, max_hours)
				if end.astimezone(KYIV).month == 3
			}
			assert got == expected, (seed, start)


def test_one_unit_takes_exactly_what_free_units_gives():
	rng = random.Random(99)
	for _ in range(150):
		spec = random_unit(rng, "x")
		rules = Rules(duration=60, step=60)
		now = utc(2027, 3, 23, 6)
		calendar = Days(rules, [spec], now, ZONE, 1, None, 60, utc(2027, 3, 1), utc(2027, 4, 5))
		start = utc(2027, 3, 24) + timedelta(hours=rng.randint(0, 24 * 8))
		end = start + timedelta(hours=rng.randint(1, 60))
		assert calendar.units[0].takes(start, end) == bool(
			rental.free_units(rules, [spec], now, start, end, ZONE)
		)
