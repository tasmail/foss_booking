from datetime import date, datetime, time, timedelta

import pytest
from conftest import EARLY, local, rules, spec, starts, utc, week

from foss_booking.engine import Booked, Rules, Schedule, expand_windows, get_slots

MON = utc(2026, 6, 1)  # a Monday
DAY = (MON, MON + timedelta(days=1))


def slots(r, sp, now=EARLY, rng=DAY, mode="single", bz="UTC"):
	return get_slots(r, sp if isinstance(sp, list) else [sp], mode, now, rng[0], rng[1], bz)


def hours(result):
	return [s.start.hour + s.start.minute / 60 for s in result]


def test_basic_window_duration_and_step():
	assert hours(slots(rules(duration=60, step=60), spec())) == [9, 10, 11, 12, 13, 14, 15, 16]
	assert hours(slots(rules(duration=30, step=30), spec(schedule=week("UTC", "09:00", "10:30")))) == [
		9,
		9.5,
		10,
	]
	# step shorter than duration: starts every 15 minutes while the service fits
	assert hours(slots(rules(duration=60, step=15), spec(schedule=week("UTC", "09:00", "10:00")))) == [9]
	assert hours(slots(rules(duration=30, step=45), spec(schedule=week("UTC", "09:00", "11:00")))) == [
		9,
		9.75,
		10.5,
	]
	assert slots(rules(duration=120), spec(schedule=week("UTC", "09:00", "10:00"))) == []


def test_range_is_half_open_and_grid_is_anchored_to_the_window():
	r = rules(duration=60, step=60)
	rng = (utc(2026, 6, 1, 10, 30), utc(2026, 6, 1, 13))
	assert hours(slots(r, spec(), rng=rng)) == [11, 12]
	rng = (utc(2026, 6, 1, 11), utc(2026, 6, 1, 12))
	assert hours(slots(r, spec(), rng=rng)) == [11]


def test_weekly_days_overrides_and_closed_days():
	sch = Schedule(
		"UTC",
		weekly=((0, time(9), time(11)), (0, time(10), time(12)), (1, time(9), time(10))),
		overrides={date(2026, 6, 2): ((time(14), time(15)),), date(2026, 6, 3): ()},
		closed_days=frozenset({date(2026, 6, 8)}),
	)
	week_rng = (MON, MON + timedelta(days=9))
	got = starts(slots(rules(), spec(schedule=sch), rng=week_rng))
	assert [(g.day, g.hour) for g in got] == [(1, 9), (1, 10), (1, 11), (2, 14), (9, 9)]
	# merged Monday rows; the override replaces Tuesday; Wednesday off; Monday 8 June closed


def test_expand_windows_merges_touching_rows():
	sch = Schedule("UTC", weekly=((0, time(9), time(12)), (0, time(12), time(13))))
	assert expand_windows(sch, MON, MON + timedelta(days=1)) == [(utc(2026, 6, 1, 9), utc(2026, 6, 1, 13))]


@pytest.mark.parametrize(
	"kw,expected",
	[
		({}, [9, 10, 11]),
		({"buffer_before": 15}, [9, 10, 11]),
		({"buffer_after": 15}, [9, 10]),
		({"buffer_after": 15, "buffer_before": 15}, [9, 10]),
	],
)
def test_buffers_against_a_booking(kw, expected):
	booking = Booked(utc(2026, 6, 1, 12), utc(2026, 6, 1, 13))
	sp = spec(schedule=week("UTC", "09:00", "13:00"), bookings=(booking,))
	assert hours(slots(rules(**kw), sp)) == expected


def test_buffer_after_may_extend_outside_window_but_not_into_a_booking():
	sch = week("UTC", "09:00", "10:00")
	assert hours(slots(rules(buffer_after=15, buffer_before=15), spec(schedule=sch))) == [9]
	nxt = Booked(utc(2026, 6, 1, 10, 10), utc(2026, 6, 1, 11))
	assert slots(rules(buffer_after=15), spec(schedule=sch, bookings=(nxt,))) == []
	assert hours(slots(rules(buffer_after=10), spec(schedule=sch, bookings=(nxt,)))) == [9]


def test_existing_booking_blocked_range_includes_its_own_buffers():
	booking = Booked(
		utc(2026, 6, 1, 11), utc(2026, 6, 1, 12), utc(2026, 6, 1, 10, 45), utc(2026, 6, 1, 12, 15)
	)
	sp = spec(schedule=week("UTC", "09:00", "14:00"), bookings=(booking,))
	assert hours(slots(rules(duration=30, step=30), sp)) == [9, 9.5, 10, 12.5, 13, 13.5]


def test_busy_interval_blocks_with_candidate_buffers():
	sp = spec(busy=((utc(2026, 6, 1, 12), utc(2026, 6, 1, 13)),))
	assert 12 not in hours(slots(rules(), sp)) and 11 in hours(slots(rules(), sp))
	assert 11 not in hours(slots(rules(buffer_after=5), sp))
	assert 13 not in hours(slots(rules(buffer_before=5), sp))


def test_time_off_blocks_buffers_unless_allowed():
	sp = spec(time_off=((utc(2026, 6, 1, 12), utc(2026, 6, 1, 13)),))
	assert 11 not in hours(slots(rules(buffer_after=15), sp))
	assert 11 in hours(slots(rules(buffer_after=15, buffers_may_overlap_time_off=True), sp))
	assert 12 not in hours(slots(rules(buffers_may_overlap_time_off=True), sp))
	assert 11 in hours(slots(rules(), sp))


def test_min_notice_is_real_time_and_inclusive():
	now = utc(2026, 6, 1, 8)
	assert hours(slots(rules(min_notice=120), spec(), now=now))[0] == 10
	assert hours(slots(rules(min_notice=121), spec(), now=now))[0] == 11
	assert hours(slots(rules(min_notice=0), spec(), now=utc(2026, 6, 1, 9)))[0] == 9


def test_horizon_is_the_end_of_the_business_zone_date():
	now = utc(2026, 6, 1, 10)
	rng = (MON, MON + timedelta(days=5))
	got = starts(slots(rules(horizon_days=1), spec(), now=now, rng=rng))
	assert {g.day for g in got} == {1, 2}
	assert {g.day for g in starts(slots(rules(horizon_days=0), spec(), now=now, rng=rng))} == {1}
	assert {g.day for g in starts(slots(rules(horizon_days=None), spec(), now=now, rng=rng))} == {
		1,
		2,
		3,
		4,
		5,
	}
	# the business date of `now`, not UTC: 22:30 UTC on 1 June is already 2 June in Tokyo
	late = utc(2026, 6, 1, 22, 30)
	got = starts(slots(rules(horizon_days=0), spec(), now=late, rng=rng, bz="Asia/Tokyo"))
	assert {g.day for g in got} == {2}


def test_daily_limit_counts_per_schedule_zone_date():
	rng = (MON, MON + timedelta(days=3))
	bookings = (Booked(utc(2026, 6, 1, 9), utc(2026, 6, 1, 10)),)
	assert {g.day for g in starts(slots(rules(daily_limit=1), spec(bookings=bookings), rng=rng))} == {2, 3}
	assert 1 in {g.day for g in starts(slots(rules(daily_limit=2), spec(bookings=bookings), rng=rng))}
	assert 1 in {g.day for g in starts(slots(rules(daily_limit=0), spec(bookings=bookings), rng=rng))}


def test_daily_limit_uses_the_zone_of_the_schedule_not_utc():
	# Tokyo is UTC+9: a booking at 22:00 UTC on 1 June is 07:00 on 2 June in Tokyo
	sch = week("Asia/Tokyo", "09:00", "12:00", range(7))
	bookings = (Booked(utc(2026, 6, 1, 22), utc(2026, 6, 1, 23)),)
	rng = (utc(2026, 6, 1), utc(2026, 6, 3))
	got = starts(slots(rules(daily_limit=1), spec(schedule=sch, bookings=bookings), rng=rng))
	assert {(g + timedelta(hours=9)).day for g in got} == {1}


def test_capacity_seats():
	b = lambda h: Booked(utc(2026, 6, 1, h), utc(2026, 6, 1, h + 1))
	sch = week("UTC", "09:00", "11:00")
	one = slots(rules(), spec(schedule=sch, capacity=3, bookings=(b(9), b(9), b(10))))
	assert [(s.start.hour, s.seats_left) for s in one] == [(9, 1), (10, 2)]
	full = slots(rules(), spec(schedule=sch, capacity=2, bookings=(b(9), b(9))))
	assert [s.start.hour for s in full] == [10]
	assert [s.seats_left for s in slots(rules(), spec(schedule=sch))] == [1, 1]


def test_specialist_rules_override_but_keep_event_duration_and_step():
	sp = spec(rules=Rules(duration=5, step=5, buffer_after=60))
	got = slots(rules(duration=60, step=60), sp)
	assert hours(got) == [9, 10, 11, 12, 13, 14, 15, 16]
	busy = ((utc(2026, 6, 1, 11), utc(2026, 6, 1, 12)),)
	assert 10 not in hours(slots(rules(), spec(rules=Rules(60, 60, buffer_after=1), busy=busy)))


def test_each_specialist_keeps_its_own_horizon_boundary():
	"""Range is cut to the LATEST horizon, so the per-specialist check must exclude a slot at its own boundary."""
	sch = Schedule("UTC", weekly=((1, time(0), time(2)),))
	now = utc(2026, 6, 1, 10)
	short = spec("a", sch, rules=Rules(60, 60, horizon_days=0))
	long_ = spec("b", sch, rules=Rules(60, 60, horizon_days=1))
	got = get_slots(rules(), [short, long_], "single", now, now, now + timedelta(days=5), "UTC")
	assert [(s.specialists, s.start.hour) for s in got] == [(("b",), 0), (("b",), 1)]


def test_validation_errors():
	with pytest.raises(ValueError):
		slots(rules(), spec(), mode="nope")
	with pytest.raises(ValueError):
		get_slots(rules(), [spec()], "single", EARLY.replace(tzinfo=None), MON, MON, "UTC")


@pytest.mark.parametrize(
	"kw",
	[
		{"duration": 0},
		{"step": 0},
		{"min_notice": -1},
		{"buffer_before": -1},
		{"buffer_after": -5},
		{"daily_limit": -1},
		{"horizon_days": -1},
	],
)
def test_rules_reject_nonsense(kw):
	with pytest.raises(ValueError):
		rules(**kw)


def test_naive_datetimes_are_rejected_in_the_data_classes():
	naive = datetime(2026, 6, 1, 9)
	with pytest.raises(ValueError):
		Booked(naive, utc(2026, 6, 1, 10))
	with pytest.raises(ValueError):
		Booked(utc(2026, 6, 1, 9), utc(2026, 6, 1, 10), blocked_start=naive)
	with pytest.raises(ValueError):
		spec(busy=((naive, utc(2026, 6, 1, 10)),))
	with pytest.raises(ValueError):
		spec(time_off=((utc(2026, 6, 1, 9), naive),))


def test_a_window_crossing_midnight_is_an_error():
	sch = Schedule("UTC", weekly=((0, time(22), time(2)),))
	with pytest.raises(ValueError):
		slots(rules(), spec(schedule=sch))
	ok = Schedule("UTC", weekly=((0, time(22), time(0)),))
	assert hours(slots(rules(), spec(schedule=ok))) == [22, 23]


def test_a_huge_range_is_cut_and_fast():
	import time as clock

	begin = clock.monotonic()
	got = get_slots(rules(), [spec()], "single", EARLY, utc(1, 1, 1), utc(9999, 12, 31), "UTC")
	assert clock.monotonic() - begin < 5
	assert got and got[0].start >= EARLY and got[-1].start < EARLY + timedelta(days=367)
	got = get_slots(rules(horizon_days=10**9), [spec()], "single", EARLY, EARLY, utc(9999, 12, 31), "UTC")
	assert got and got[-1].start < EARLY + timedelta(days=367)


def test_the_range_is_cut_to_the_horizon():
	now = utc(2026, 6, 1, 10)
	got = get_slots(rules(horizon_days=2), [spec()], "single", now, now, utc(9999, 12, 31), "UTC")
	assert {s.start.day for s in got} == {1, 2, 3}


def test_slot_exactly_at_the_horizon_boundary_is_excluded():
	"""horizon_days=0 and now on Monday: the horizon ends at Tuesday 00:00, a slot starting then is out."""
	sch = Schedule("UTC", weekly=((0, time(22), time(0)), (1, time(0), time(2))))
	now = utc(2026, 6, 1, 10)
	got = get_slots(
		rules(horizon_days=0), [spec(schedule=sch)], "single", now, now, now + timedelta(days=3), "UTC"
	)
	assert hours(got) == [22, 23]
	got = get_slots(
		rules(horizon_days=1), [spec(schedule=sch)], "single", now, now, now + timedelta(days=3), "UTC"
	)
	assert [(s.start.day, s.start.hour) for s in got] == [(1, 22), (1, 23), (2, 0), (2, 1)]


def test_non_utc_aware_input_is_accepted():
	from zoneinfo import ZoneInfo

	tokyo = ZoneInfo("Asia/Tokyo")
	got = get_slots(
		rules(),
		[spec()],
		"single",
		EARLY,
		MON.astimezone(tokyo),
		(MON + timedelta(days=1)).astimezone(tokyo),
		"UTC",
	)
	assert len(got) == 8 and got[0].start.utcoffset() == timedelta(0)


def test_no_specialists_and_empty_range():
	assert slots(rules(), []) == []
	assert slots(rules(), [], mode="collective") == []
	assert slots(rules(), spec(), rng=(MON, MON)) == []


def test_local_helper_in_rule_tests():
	assert local("UTC", 2026, 6, 1, 9) == utc(2026, 6, 1, 9)
