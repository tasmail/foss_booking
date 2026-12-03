from datetime import timedelta

import pytest
from conftest import EARLY, needs_tzdata, rules, spec, starts, utc, week

from foss_booking.engine import Booked, get_slots, pick_specialist

MON = utc(2026, 6, 1)
RNG = (MON, MON + timedelta(days=1))


def team(mode, members, r=None, rng=RNG):
	return get_slots(r or rules(), members, mode, EARLY, rng[0], rng[1], "UTC")


def test_single_lists_each_specialist_separately():
	got = team("single", [spec("a", week("UTC", "09:00", "10:00")), spec("b", week("UTC", "09:00", "11:00"))])
	assert [(s.start.hour, s.specialists) for s in got] == [(9, ("a",)), (9, ("b",)), (10, ("b",))]


def test_round_robin_offers_a_slot_when_any_is_free_in_sort_order():
	a = spec(
		"a",
		week("UTC", "09:00", "12:00"),
		sort_order=2,
		bookings=(Booked(utc(2026, 6, 1, 9), utc(2026, 6, 1, 10)),),
	)
	b = spec("b", week("UTC", "10:00", "12:00"), sort_order=1)
	got = team("round_robin", [a, b])
	assert [(s.start.hour, s.specialists) for s in got] == [(10, ("b", "a")), (11, ("b", "a"))]
	only_a = [
		spec("a", week("UTC", "09:00", "11:00")),
		spec("b", week("UTC", "10:00", "11:00"), sort_order=-1),
	]
	assert [(s.start.hour, s.specialists) for s in team("round_robin", only_a)] == [
		(9, ("a",)),
		(10, ("b", "a")),
	]


def test_round_robin_seats_left_is_the_best_candidate():
	a = spec("a", capacity=2, bookings=(Booked(utc(2026, 6, 1, 9), utc(2026, 6, 1, 10)),))
	b = spec("b")
	assert team("round_robin", [a, b])[0].seats_left == 1
	assert team("round_robin", [spec("a", capacity=3), b])[0].seats_left == 3


def test_pick_specialist_least_recently_booked_then_sort_order():
	last = {"a": utc(2026, 5, 30), "b": utc(2026, 5, 20), "c": utc(2026, 5, 20)}
	assert pick_specialist(["a", "b", "c"], last) == "b"
	assert pick_specialist(["a", "b", "c"], last, {"b": 5, "c": 1}) == "c"
	assert pick_specialist(["a", "b"], {"a": None, "b": utc(2026, 1, 1)}) == "a"  # never booked goes first
	assert pick_specialist(["x", "y"], {}, {"y": -1}) == "y"
	assert pick_specialist(["y", "x"], {}) == "x"  # full tie: the id, deterministic
	with pytest.raises(ValueError):
		pick_specialist([], {})


def test_round_robin_rotation_is_deterministic():
	"""Simulate bookings: every pick becomes the latest booking, so the order rotates a, b, c, a, b, c."""
	last, order, picks = {}, {"a": 0, "b": 1, "c": 2}, []
	for day in range(6):
		who = pick_specialist(["c", "a", "b"], last, order)
		picks.append(who)
		last[who] = utc(2026, 6, 1) + timedelta(days=day)
	assert picks == ["a", "b", "c", "a", "b", "c"]


def test_collective_needs_all_free_at_once():
	a = spec("a", week("UTC", "09:00", "13:00"))
	b = spec("b", week("UTC", "11:00", "15:00"), busy=((utc(2026, 6, 1, 12), utc(2026, 6, 1, 13)),))
	assert [s.start.hour for s in team("collective", [a, b])] == [11]
	got = team("collective", [a, b])
	assert got[0].specialists == ("a", "b") and got[0].seats_left == 1


def test_collective_each_participant_applies_its_own_rules():
	win = week("UTC", "09:00", "13:00")
	a = spec("a", win, time_off=((utc(2026, 6, 1, 9), utc(2026, 6, 1, 10)),))
	b = spec("b", win, bookings=(Booked(utc(2026, 6, 1, 12), utc(2026, 6, 1, 13)),))
	assert [s.start.hour for s in team("collective", [a, b])] == [10, 11]
	from foss_booking.engine import Rules

	c = spec(
		"c", win, rules=Rules(60, 60, buffer_after=30), busy=((utc(2026, 6, 1, 12), utc(2026, 6, 1, 12, 15)),)
	)
	assert [s.start.hour for s in team("collective", [a, b, c])] == [10]
	d = spec(
		"d",
		win,
		rules=Rules(60, 60, daily_limit=1),
		bookings=(Booked(utc(2026, 6, 1, 9), utc(2026, 6, 1, 10)),),
	)
	assert team("collective", [a, d]) == []


@needs_tzdata
def test_collective_across_schedule_zones_is_the_intersection():
	"""Kyiv 09-17 (06:00-14:00 UTC in June) and New York 09-17 (13:00-21:00 UTC) share 13:00-14:00 UTC."""
	a = spec("a", week("Europe/Kyiv", days=range(7)))
	b = spec("b", week("America/New_York", days=range(7)))
	assert starts(team("collective", [a, b])) == [utc(2026, 6, 1, 13)]
	assert [s.start.hour for s in team("round_robin", [a, b])] == [
		6,
		7,
		8,
		9,
		10,
		11,
		12,
		13,
		14,
		15,
		16,
		17,
		18,
		19,
		20,
	]
	busy = ((utc(2026, 6, 1, 13, 30), utc(2026, 6, 1, 14)),)
	assert team("collective", [a, spec("b", b.schedule, busy=busy)]) == []
	# a third participant in Tokyo (00:00-08:00 UTC) has no common time with New York
	t = spec("t", week("Asia/Tokyo", days=range(7)))
	assert team("collective", [a, b, t]) == []


@needs_tzdata
def test_collective_daily_limit_is_counted_in_each_participants_zone():
	"""20:30 UTC on 1 June is 05:30 on 2 June in Tokyo, so Tokyo's limit closes the Tokyo date 2 June."""
	from foss_booking.engine import Rules

	late = Booked(utc(2026, 6, 1, 20, 30), utc(2026, 6, 1, 21))
	a = spec(
		"a",
		week("Asia/Tokyo", "00:00", "00:00", range(7)),
		rules=Rules(60, 60, daily_limit=1),
		bookings=(late,),
	)
	b = spec("b", week("UTC", "00:00", "00:00", range(7)))
	got = team("collective", [a, b], rng=(utc(2026, 6, 1, 12), utc(2026, 6, 2, 18)))
	assert [(s.start.day, s.start.hour) for s in got] == [
		(1, 12),
		(1, 13),
		(1, 14),
		(2, 15),
		(2, 16),
		(2, 17),
	]
