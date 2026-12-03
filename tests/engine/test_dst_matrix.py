"""The DST matrix of plan section 8, M1: Europe/Kyiv 2026 transitions, several booker zones, edge dates."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import EARLY, needs_tzdata, rules, spec, starts, utc, week

from foss_booking.engine import Schedule, expand_windows, get_slots
from foss_booking.engine.tz import first_instant

pytestmark = needs_tzdata

KYIV = ZoneInfo("Europe/Kyiv")
ALL_DAYS = range(7)
BOOKERS = ["America/New_York", "Asia/Tokyo", "Pacific/Auckland", "Asia/Kolkata", "Europe/Kyiv"]


def run(schedule, start, end, now=EARLY, **kw):
	return get_slots(rules(**kw), [spec(schedule=schedule)], "single", now, start, end, "Europe/Kyiv")


def oracle(zone, days, hours_):
	"""Independent expectation: wall-clock hours that exist and are unambiguous, converted by the zone."""
	out = []
	for day in days:
		for h in hours_:
			wall = datetime(day.year, day.month, day.day, h, tzinfo=ZoneInfo(zone))
			out.append(wall.astimezone(ZoneInfo("UTC")))
	return sorted(out)


@pytest.mark.parametrize("zone", BOOKERS)
@pytest.mark.parametrize(
	"first,last", [(date(2026, 3, 27), date(2026, 3, 31)), (date(2026, 10, 23), date(2026, 10, 27))]
)
def test_working_hours_around_a_change_for_every_booker_zone(zone, first, last):
	"""Kyiv 09:00-17:00 on every day; the booker asks for his own local days first..last (a local-day range)."""
	booker = ZoneInfo(zone)
	start = first_instant(booker, datetime.combine(first, time(0)))
	end = first_instant(booker, datetime.combine(last + timedelta(days=1), time(0)))
	got = starts(run(week("Europe/Kyiv", days=ALL_DAYS), start, end))
	kyiv_days = [first - timedelta(days=1) + timedelta(days=i) for i in range(8)]
	expected = [t for t in oracle("Europe/Kyiv", kyiv_days, range(9, 17)) if start <= t < end]
	assert got == expected and got
	assert len(set(got)) == len(got)
	# every slot is a Kyiv wall-clock hour between 09 and 16 whatever the booker's zone is
	assert all(9 <= t.astimezone(KYIV).hour <= 16 for t in got)


@pytest.mark.parametrize(
	"label,sched,expected",
	[
		# spring, 29 March 2026: 03:00 EET -> 04:00 EEST, change at 01:00 UTC
		(
			"before the change",
			("Europe/Kyiv", "00:00", "02:00", date(2026, 3, 29)),
			[utc(2026, 3, 28, 22), utc(2026, 3, 28, 23)],
		),
		(
			"across the change (shortened)",
			("Europe/Kyiv", "02:00", "05:00", date(2026, 3, 29)),
			[utc(2026, 3, 29, 0), utc(2026, 3, 29, 1)],
		),
		(
			"after the change",
			("Europe/Kyiv", "04:00", "06:00", date(2026, 3, 29)),
			[utc(2026, 3, 29, 1), utc(2026, 3, 29, 2)],
		),
		("inside the gap only", ("Europe/Kyiv", "03:00", "04:00", date(2026, 3, 29)), []),
		# autumn, 25 October 2026: 04:00 EEST -> 03:00 EET, change at 01:00 UTC
		(
			"before, autumn",
			("Europe/Kyiv", "01:00", "03:00", date(2026, 10, 25)),
			[utc(2026, 10, 24, 22), utc(2026, 10, 24, 23)],
		),
		(
			"across, autumn (lengthened)",
			("Europe/Kyiv", "02:00", "05:00", date(2026, 10, 25)),
			[utc(2026, 10, 24, 23), utc(2026, 10, 25, 0), utc(2026, 10, 25, 1), utc(2026, 10, 25, 2)],
		),
		(
			"after, autumn",
			("Europe/Kyiv", "04:00", "06:00", date(2026, 10, 25)),
			[utc(2026, 10, 25, 2), utc(2026, 10, 25, 3)],
		),
		(
			"the repeated hour alone",
			("Europe/Kyiv", "03:00", "04:00", date(2026, 10, 25)),
			[utc(2026, 10, 25, 0), utc(2026, 10, 25, 1)],
		),
	],
)
def test_dst_table(label, sched, expected):
	zone, start, end, day = sched
	sch = Schedule(zone, overrides={day: ((time.fromisoformat(start), time.fromisoformat(end)),)})
	got = starts(run(sch, utc(2026, 3, 1), utc(2026, 11, 1)))
	assert got == expected, label
	assert len(set(got)) == len(got)


def test_spring_gap_never_offers_a_nonexistent_local_time():
	sch = Schedule("Europe/Kyiv", weekly=tuple((d, time(0), time(0)) for d in ALL_DAYS))  # the whole day
	full = run(sch, utc(2026, 3, 28, 22), utc(2026, 3, 29, 21), step=30, duration=30)  # the local day
	for slot in full:
		local = slot.start.astimezone(KYIV).replace(tzinfo=None)
		assert not (datetime(2026, 3, 29, 3) <= local < datetime(2026, 3, 29, 4))
	assert len(full) == 2 * 23  # a 23-hour day, 30-minute slots


def test_autumn_day_has_25_hours_and_no_duplicate_instants():
	sch = Schedule("Europe/Kyiv", weekly=tuple((d, time(0), time(0)) for d in ALL_DAYS))
	rng = (utc(2026, 10, 24, 21), utc(2026, 10, 25, 22))
	got = starts(run(sch, *rng))
	assert len(got) == 25 and len(set(got)) == 25
	locals_ = [t.astimezone(KYIV).strftime("%H:%M") for t in got]
	assert locals_.count("03:00") == 2  # both passes of the repeated hour are different instants
	assert got == sorted(got)


def test_fall_back_window_inside_the_repeated_hour_offers_no_instant_outside_it():
	"""Sunday 25 October 2026, window 03:30-04:30 in Kyiv, 30-minute slots."""
	sch = Schedule("Europe/Kyiv", overrides={date(2026, 10, 25): ((time(3, 30), time(4, 30)),)})
	got = starts(run(sch, utc(2026, 10, 24), utc(2026, 10, 26), duration=30, step=30))
	# 03:30 at +03:00, 03:30 at +02:00 and 04:00 at +02:00; never 03:00 at +02:00 (before the window opens)
	assert got == [utc(2026, 10, 25, 0, 30), utc(2026, 10, 25, 1, 30), utc(2026, 10, 25, 2, 0)]
	wall = [t.astimezone(KYIV).strftime("%H:%M") for t in got]
	assert wall == ["03:30", "03:30", "04:00"]


def test_fall_back_window_ending_inside_the_repeated_hour_keeps_the_second_pass_start():
	sch = Schedule("Europe/Kyiv", overrides={date(2026, 10, 25): ((time(0), time(3, 30)),)})
	got = starts(run(sch, utc(2026, 10, 24), utc(2026, 10, 26), duration=30, step=30))
	assert [t.astimezone(KYIV).strftime("%H:%M") for t in got] == [
		"00:00", "00:30", "01:00", "01:30", "02:00", "02:30", "03:00", "03:00",
	]  # fmt: skip
	assert got[-2:] == [utc(2026, 10, 25, 0, 0), utc(2026, 10, 25, 1, 0)]  # both passes of 03:00; no 03:30
	assert len(set(got)) == len(got)


def test_a_window_covering_the_whole_fold_is_one_interval():
	sch = Schedule("Europe/Kyiv", overrides={date(2026, 10, 25): ((time(2), time(5)),)})
	assert expand_windows(sch, utc(2026, 10, 24), utc(2026, 10, 26)) == [
		(utc(2026, 10, 24, 23), utc(2026, 10, 25, 3))
	]


def test_booking_made_the_day_before_a_change_for_the_day_after():
	now = utc(2026, 3, 28, 7, 0)  # Saturday 09:00 Kyiv (+02:00), the day before the change
	sch = week("Europe/Kyiv", days=ALL_DAYS)
	rng = (utc(2026, 3, 29), utc(2026, 3, 30, 22))
	got = starts(run(sch, *rng, now=now, min_notice=24 * 60))
	# notice is real time: now + 24 h = 07:00 UTC = 10:00 EEST on 29 March
	assert got[0] == utc(2026, 3, 29, 7)
	assert utc(2026, 3, 29, 6) not in got
	# the next day (after the change) is on the new offset: 09:00 EEST = 06:00 UTC
	assert utc(2026, 3, 30, 6) in got and utc(2026, 3, 30, 7) in got


def test_day_before_autumn_change():
	now = utc(2026, 10, 24, 6, 0)  # Saturday 09:00 EEST
	got = starts(
		run(
			week("Europe/Kyiv", days=ALL_DAYS), utc(2026, 10, 25), utc(2026, 10, 26), now=now, min_notice=1440
		)
	)
	assert got[0] == utc(2026, 10, 25, 7)  # 24 h later = 07:00 UTC = 09:00 EET, the window on the new offset
	assert got[-1] == utc(2026, 10, 25, 14)


def test_horizon_across_the_change_uses_business_midnight():
	now = utc(2026, 3, 28, 10)
	sch = Schedule("Europe/Kyiv", weekly=tuple((d, time(22), time(0)) for d in ALL_DAYS))
	got = starts(run(sch, utc(2026, 3, 28), utc(2026, 4, 2), now=now, horizon_days=1))
	# 28 March 22:00 EET (20:00 UTC), 29 March 22:00 EEST (19:00 UTC) and 23:00; 30 March is beyond the horizon
	assert got == [utc(2026, 3, 28, 20), utc(2026, 3, 28, 21), utc(2026, 3, 29, 19), utc(2026, 3, 29, 20)]


def test_window_zone_different_from_the_booker_zone():
	sch = week("Asia/Tokyo", days=ALL_DAYS)  # 09:00-17:00 JST = 00:00-08:00 UTC
	ny = ZoneInfo("America/New_York")
	got = starts(
		run(sch, utc(2026, 3, 1, 5), utc(2026, 3, 2, 5))
	)  # the New York day of 1 March (EST, -05:00)
	assert got == [utc(2026, 3, 1, h) for h in (5, 6, 7)] + [utc(2026, 3, 2, h) for h in (0, 1, 2, 3, 4)]
	assert got[0].astimezone(ny).hour == 0 and got[-1].astimezone(ny).hour == 23


def test_schedule_zone_with_half_hour_offset():
	got = starts(
		run(week("Asia/Kolkata", days=ALL_DAYS), utc(2026, 6, 1), utc(2026, 6, 2), step=30, duration=30)
	)
	assert got[0] == utc(2026, 6, 1, 3, 30) and got[-1] == utc(2026, 6, 1, 11, 0)


def test_southern_hemisphere_schedule_changes_in_april():
	"""Auckland leaves daylight time at 03:00 on 5 April 2026: 09:00 is 20:00 UTC before and 21:00 UTC after (no slot at 09:00 is lost or doubled)."""
	got = starts(run(week("Pacific/Auckland", days=ALL_DAYS), utc(2026, 4, 3), utc(2026, 4, 7)))
	nine = [t for t in got if t.astimezone(ZoneInfo("Pacific/Auckland")).hour == 9]
	assert nine == [utc(2026, 4, 3, 20), utc(2026, 4, 4, 21), utc(2026, 4, 5, 21), utc(2026, 4, 6, 21)]


def test_leap_day_2028():
	sch = Schedule("Europe/Kyiv", weekly=((1, time(9), time(12)),))  # Tuesday; 29 Feb 2028 is a Tuesday
	got = starts(run(sch, utc(2028, 2, 28), utc(2028, 3, 2)))
	assert got == [utc(2028, 2, 29, 7), utc(2028, 2, 29, 8), utc(2028, 2, 29, 9)]
	# the 2026 February has no 29th: a closed-days entry for it never matters, the week still works
	feb = starts(run(sch, utc(2026, 2, 27), utc(2026, 3, 4)))
	assert len(feb) == 3 and feb[0] == utc(2026, 3, 3, 7)
	# daily limit across the leap day
	from foss_booking.engine import Booked

	b = Booked(utc(2028, 2, 29, 7), utc(2028, 2, 29, 8))
	limited = get_slots(
		rules(daily_limit=1),
		[spec(schedule=sch, bookings=(b,))],
		"single",
		EARLY,
		utc(2028, 2, 28),
		utc(2028, 3, 8),
		"UTC",
	)
	assert utc(2028, 2, 29, 8) not in starts(limited) and utc(2028, 3, 7, 7) in starts(limited)


def test_year_end_and_overrides_on_new_year():
	sch = Schedule(
		"Europe/Kyiv",
		weekly=tuple((d, time(22), time(0)) for d in ALL_DAYS),
		overrides={date(2027, 1, 1): ((time(0), time(2)),)},
	)
	got = starts(run(sch, utc(2026, 12, 31, 12), utc(2027, 1, 1, 12)))
	# 22:00 and 23:00 Kyiv on 31 December, then 00:00 and 01:00 on 1 January (the override)
	assert got == [utc(2026, 12, 31, h) for h in (20, 21, 22, 23)]
	ny = ZoneInfo("America/New_York")
	assert got[0].astimezone(ny).year == 2026 and got[-1].astimezone(ny).year == 2026
