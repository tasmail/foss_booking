"""Rental by the hour: wall-clock intervals with DST, the one check for form and `book`, and who can take an interval
(the engine on a round-the-clock clone plus the endpoint rule), against an independent reference."""

import random
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import local, needs_tzdata, utc

from foss_booking.engine import Booked, Rules, Schedule, Specialist, rental
from foss_booking.engine.rental import RentalError

pytestmark = needs_tzdata
KYIV = ZoneInfo("Europe/Kyiv")
NOW = utc(2026, 12, 1, 6, 0)


def wall(*args):
	return datetime(*args)


# --- wall clock and DST -------------------------------------------------------------------------------------------


def test_a_wall_time_has_none_one_or_two_instants():
	assert rental.wall_instants(KYIV, wall(2027, 3, 28, 3, 30)) == ()  # the spring gap
	assert len(rental.wall_instants(KYIV, wall(2027, 3, 28, 4, 30))) == 1
	first, second = rental.wall_instants(KYIV, wall(2027, 10, 31, 3, 30))  # the repeated hour
	assert second - first == timedelta(hours=1)
	assert first == utc(2027, 10, 31, 0, 30) and second == utc(2027, 10, 31, 1, 30)


def test_the_repeated_hour_takes_the_first_pass_unless_the_second_is_asked_for():
	naive = wall(2027, 10, 31, 3, 30)
	assert rental.resolve_wall(KYIV, naive) == (utc(2027, 10, 31, 0, 30), True)
	assert rental.resolve_wall(KYIV, naive, second_pass=True) == (utc(2027, 10, 31, 1, 30), True)
	assert rental.resolve_wall(KYIV, wall(2027, 10, 31, 5, 0), second_pass=True)[1] is False


def test_a_time_in_the_gap_is_refused_for_the_start_and_for_the_end():
	for args, which in (
		((wall(2027, 3, 28, 3, 0), wall(2027, 3, 29, 12, 0)), "start"),
		((wall(2027, 3, 27, 12, 0), wall(2027, 3, 28, 3, 0)), "end"),
	):
		with pytest.raises(RentalError) as caught:
			rental.check_interval(KYIV, *args, 1, None, 60)
		assert caught.value.code == "no_such_time" and caught.value.params["which"] == which


def test_billed_time_is_real_elapsed_time_over_a_change():
	spring = rental.check_interval(KYIV, wall(2027, 3, 27, 12), wall(2027, 3, 28, 12), 1, None, 60)
	autumn = rental.check_interval(KYIV, wall(2027, 10, 30, 12), wall(2027, 10, 31, 12), 1, None, 60)
	assert spring.minutes == 23 * 60 and autumn.minutes == 25 * 60
	assert not (spring.start_ambiguous or spring.end_ambiguous)


def test_an_ambiguous_end_or_start_is_flagged_and_the_pass_changes_the_length():
	first = rental.check_interval(KYIV, wall(2027, 10, 31, 1), wall(2027, 10, 31, 3), 1, None, 60)
	second = rental.check_interval(
		KYIV, wall(2027, 10, 31, 1), wall(2027, 10, 31, 3), 1, None, 60, end_second=True
	)
	assert first.end_ambiguous and not first.start_ambiguous
	assert second.minutes - first.minutes == 60
	both = rental.check_interval(
		KYIV, wall(2027, 10, 31, 3, 30), wall(2027, 10, 31, 5, 0), 1, None, 30, start_second=True
	)
	assert both.start_ambiguous and not both.end_ambiguous and both.minutes == 90


# --- the one check ------------------------------------------------------------------------------------------------


def refused(code, *args, **kwargs):
	with pytest.raises(RentalError) as caught:
		rental.check_interval(KYIV, *args, **kwargs)
	assert caught.value.code == code, caught.value
	return caught.value


def test_start_and_end_must_be_on_the_step_grid_of_the_wall_clock():
	assert (
		rental.check_interval(KYIV, wall(2026, 12, 5, 10), wall(2026, 12, 5, 14), 1, None, 120).minutes == 240
	)
	refused("not_on_step", wall(2026, 12, 5, 9), wall(2026, 12, 5, 13), 1, None, 120)
	refused("not_on_step", wall(2026, 12, 5, 10), wall(2026, 12, 5, 13), 1, None, 120)
	refused("not_on_step", wall(2026, 12, 5, 10, 30), wall(2026, 12, 5, 14), 1, None, 60)
	refused("not_on_step", wall(2026, 12, 5, 10, 0, 1), wall(2026, 12, 5, 14), 1, None, 60)
	assert rental.check_interval(KYIV, wall(2026, 12, 5, 10, 30), wall(2026, 12, 5, 12), 1, None, 30)


def test_only_naive_datetimes_are_wall_clock_times():
	aware = datetime(2026, 12, 5, 10, tzinfo=KYIV)
	for bad_start, bad_end, which in (
		(aware, wall(2026, 12, 5, 12), "start"),
		("2026-12-05 10:00", wall(2026, 12, 5, 12), "start"),
		(wall(2026, 12, 5, 10), None, "end"),
		(wall(2026, 12, 5, 10), aware, "end"),
	):
		error = refused("bad_time", bad_start, bad_end, 1, None, 60)
		assert error.params["which"] == which


def test_the_messages_name_the_start_or_the_end_and_carry_no_english_word_parameters():
	start = refused("no_such_time", wall(2027, 3, 28, 3), wall(2027, 3, 29, 12), 1, None, 60)
	end = refused("no_such_time", wall(2027, 3, 27, 12), wall(2027, 3, 28, 3), 1, None, 60)
	assert start.template == rental.MSG_NO_START and end.template == rental.MSG_NO_END
	assert refused("not_on_step", wall(2026, 12, 5, 10, 30), wall(2026, 12, 5, 12), 1, None, 60).template == (
		rental.MSG_START_STEP
	)
	assert refused("not_on_step", wall(2026, 12, 5, 10), wall(2026, 12, 5, 12, 30), 1, None, 60).template == (
		rental.MSG_END_STEP
	)
	for name in dir(rental):
		if name.startswith("MSG_"):
			assert "{which}" not in getattr(rental, name) and "{reason}" not in getattr(rental, name)


def test_the_end_must_follow_the_start():
	refused("ends_before", wall(2026, 12, 5, 10), wall(2026, 12, 5, 10), 1, None, 60)
	refused("ends_before", wall(2026, 12, 5, 10), wall(2026, 12, 4, 10), 1, None, 60)
	# the autumn hour: 03:30 second pass to 03:30 first pass is backwards
	refused(
		"ends_before",
		wall(2027, 10, 31, 3, 30),
		wall(2027, 10, 31, 3, 30),
		1,
		None,
		30,
		start_second=True,
	)


def test_minimum_maximum_and_the_cap():
	refused("too_short", wall(2026, 12, 5, 10), wall(2026, 12, 5, 12), 3, None, 60)
	assert (
		rental.check_interval(KYIV, wall(2026, 12, 5, 10), wall(2026, 12, 5, 13), 3, None, 60).minutes == 180
	)
	refused("too_long", wall(2026, 12, 5, 10), wall(2026, 12, 5, 15), 1, 4, 60)
	assert rental.check_interval(KYIV, wall(2026, 12, 5, 10), wall(2026, 12, 5, 14), 1, 4, 60)
	start = wall(2026, 12, 1, 0)
	assert rental.check_interval(KYIV, start, start + timedelta(hours=744), 1, 0, 60).minutes == 744 * 60
	assert refused("too_long", start, start + timedelta(hours=745), 1, None, 60).params["hours"] == 744


@pytest.mark.parametrize(
	"args",
	[
		(0, None, 60),
		(1, 0, 7),
		(1, 745, 60),
		(5, 4, 60),
		(1, None, 0),
		(1, None, 1445),
		(1.5, None, 60),
		(True, None, 60),
		(1, False, 60),
		(1, 0.0, 60),
		(1, -3, 60),
	],
)
def test_the_settings_are_checked_by_the_same_module(args):
	with pytest.raises(RentalError) as caught:
		rental.check_settings(*args)
	assert caught.value.code == "settings"


def test_good_settings_give_the_effective_maximum():
	assert rental.check_settings(1, None, 60) == 744 and rental.check_settings(2, 0, 5) == 744
	assert rental.check_settings(2, 48, 1440) == 48


# --- the endpoint rule (option B) ---------------------------------------------------------------------------------

WEEKDAYS = Schedule("Europe/Kyiv", weekly=tuple((d, time(9), time(18)) for d in range(5)))


def at(day, hour, minute=0):
	return local("Europe/Kyiv", 2026, 12, day, hour, minute)


def test_a_rental_may_run_over_the_night_and_the_weekend_when_both_ends_are_in_working_hours():
	# 4 December 2026 is a Friday
	assert rental.endpoints_ok(WEEKDAYS, at(4, 17), at(7, 10))  # Friday 17:00 to Monday 10:00
	assert rental.endpoints_ok(
		WEEKDAYS, at(4, 17), at(7, 18)
	)  # ends exactly at closing: the last minute is inside
	assert not rental.endpoints_ok(WEEKDAYS, at(4, 17), at(7, 18, 30))
	assert not rental.endpoints_ok(WEEKDAYS, at(4, 8), at(4, 12))  # starts before opening
	assert not rental.endpoints_ok(WEEKDAYS, at(5, 10), at(7, 10))  # starts on a Saturday
	assert not rental.endpoints_ok(WEEKDAYS, at(4, 10), at(6, 12))  # ends on a Sunday


def test_a_schedule_round_the_clock_has_no_endpoint_rule():
	assert rental.endpoints_ok(rental.always("Europe/Kyiv"), at(5, 3), at(6, 4))


def test_the_synthetic_schedule_is_one_unbroken_window_over_a_clock_change():
	from foss_booking.engine.slots import expand_windows

	windows = expand_windows(rental.always("Europe/Kyiv"), utc(2027, 3, 26), utc(2027, 3, 30))
	assert len(windows) == 1


# --- who can take an interval -------------------------------------------------------------------------------------

RULES = Rules(duration=60, step=60)


def unit(name, schedule=None, **kwargs):
	return Specialist(name, schedule or rental.always("Europe/Kyiv"), **kwargs)


def free(units, start, end, rules=RULES, now=NOW):
	return rental.free_units(rules, units, now, start, end, "Europe/Kyiv")


def test_a_long_rental_is_offered_round_the_clock_without_a_schedule():
	assert free([unit("a")], utc(2026, 12, 5, 7), utc(2026, 12, 9, 15)) == ("a",)


def test_a_booking_that_started_days_before_blocks_an_overlapping_span_and_only_that_unit():
	long_booking = Booked(utc(2026, 12, 2, 8), utc(2026, 12, 12, 8))
	units = [unit("a", bookings=(long_booking,)), unit("b")]
	assert free(units, utc(2026, 12, 8, 8), utc(2026, 12, 9, 8)) == ("b",)
	assert free(units, utc(2026, 12, 12, 8), utc(2026, 12, 13, 8)) == ("a", "b")  # it ends exactly then
	assert free(units, utc(2026, 12, 1, 12), utc(2026, 12, 2, 8)) == ("a", "b")  # it ends before it starts


def test_a_rental_swallowing_a_booking_in_the_middle_is_refused():
	middle = Booked(utc(2026, 12, 6, 8), utc(2026, 12, 6, 10))
	assert free([unit("a", bookings=(middle,))], utc(2026, 12, 5, 8), utc(2026, 12, 7, 8)) == ()


def test_time_off_busy_time_and_the_buffers_block_the_whole_span():
	off = unit("a", time_off=((utc(2026, 12, 6, 0), utc(2026, 12, 6, 6)),))
	busy = unit("b", busy=((utc(2026, 12, 6, 0), utc(2026, 12, 6, 6)),))
	assert free([off, busy], utc(2026, 12, 5, 8), utc(2026, 12, 7, 8)) == ()
	assert free([off, busy], utc(2026, 12, 6, 6), utc(2026, 12, 7, 8)) == ("a", "b")
	buffers = Rules(duration=60, step=60, buffer_before=120, buffer_after=120)
	other = unit("c", bookings=(Booked(utc(2026, 12, 6, 12), utc(2026, 12, 6, 14)),))
	assert (
		free([other], utc(2026, 12, 6, 15), utc(2026, 12, 6, 18), rules=buffers) == ()
	)  # inside the 2 h after
	assert free([other], utc(2026, 12, 6, 16), utc(2026, 12, 6, 18), rules=buffers) == ("c",)
	assert (
		free([other], utc(2026, 12, 6, 9), utc(2026, 12, 6, 11), rules=buffers) == ()
	)  # the 2 h before the booking
	assert free([other], utc(2026, 12, 6, 8), utc(2026, 12, 6, 10), rules=buffers) == ("c",)


def test_notice_and_the_past():
	notice = Rules(duration=60, step=60, min_notice=180)
	assert free([unit("a")], NOW + timedelta(hours=2), NOW + timedelta(hours=5), rules=notice) == ()
	assert free([unit("a")], NOW + timedelta(hours=3), NOW + timedelta(hours=5), rules=notice) == ("a",)
	assert free([unit("a")], NOW - timedelta(hours=1), NOW + timedelta(hours=2)) == ()


def test_the_horizon_limits_the_start_only():
	horizon = Rules(duration=60, step=60, horizon_days=1)  # today and tomorrow (business zone)
	assert free([unit("a")], utc(2026, 12, 2, 20), utc(2026, 12, 10, 8), rules=horizon) == ("a",)
	assert (
		free([unit("a")], utc(2026, 12, 2, 22), utc(2026, 12, 10, 8), rules=horizon) == ()
	)  # starts on the third day


def test_units_come_in_sort_order_and_a_unit_rule_overrides_the_product_rule():
	units = [unit("b", sort_order=2), unit("a", sort_order=1)]
	assert free(units, utc(2026, 12, 5, 7), utc(2026, 12, 5, 9)) == ("a", "b")
	strict = unit("c", rules=Rules(duration=1, step=1, min_notice=60 * 24 * 30))
	assert free([strict, unit("d")], utc(2026, 12, 5, 7), utc(2026, 12, 5, 9)) == ("d",)


def test_the_real_schedule_limits_the_handover_not_the_nights_in_between():
	crane = unit("crane", WEEKDAYS)
	assert free([crane], at(4, 17), at(7, 10)) == ("crane",)
	assert free([crane], at(4, 17), at(7, 19)) == ()


def test_a_rental_over_the_spring_change_is_free_when_nothing_blocks_it():
	assert free([unit("a")], utc(2027, 3, 27, 10), utc(2027, 3, 28, 9), now=utc(2027, 3, 1)) == ("a",)
	blocker = Booked(utc(2027, 3, 28, 0, 30), utc(2027, 3, 28, 1, 30))  # across the change
	assert (
		free([unit("a", bookings=(blocker,))], utc(2027, 3, 27, 10), utc(2027, 3, 28, 9), now=utc(2027, 3, 1))
		== ()
	)


def test_a_rental_over_the_autumn_change_and_the_grid_is_the_wall_clock_of_the_start():
	start = rental.check_interval(KYIV, wall(2027, 10, 30, 12), wall(2027, 10, 31, 12), 1, None, 60)
	assert free([unit("a")], start.start, start.end, now=utc(2027, 10, 1)) == ("a",)
	odd = rental.check_interval(
		KYIV, wall(2027, 10, 31, 3, 30), wall(2027, 10, 31, 6, 0), 1, None, 30, start_second=True
	)
	assert free([unit("a")], odd.start, odd.end, now=utc(2027, 10, 1)) == ("a",)


def test_input_checks():
	with pytest.raises(ValueError):
		free([unit("a")], utc(2026, 12, 5, 9), utc(2026, 12, 5, 9))
	with pytest.raises(ValueError):
		free([unit("a")], utc(2026, 12, 5, 9), utc(2026, 12, 5, 9, 0, 30))
	with pytest.raises(ValueError):
		free([unit("a")], datetime(2026, 12, 5, 9), datetime(2026, 12, 5, 10))


# --- against an independent reference ----------------------------------------------------------------------------


def overlap(a0, a1, b0, b1):
	return a0 < b1 and b0 < a1


def reference(rules, spec, now, start, end, real_rows):
	"""The rules written out directly (winter dates, so the wall clock is a constant UTC+2)."""
	if start < now + timedelta(minutes=rules.min_notice):
		return False
	e0, e1 = start - timedelta(minutes=rules.buffer_before), end + timedelta(minutes=rules.buffer_after)
	if any(overlap(e0, e1, a, b) for a, b in (*spec.time_off, *spec.busy)):
		return False
	if any(overlap(e0, e1, *b.blocked) for b in spec.bookings):
		return False
	if real_rows is None:
		return True
	for instant in (start, end - timedelta(minutes=1)):
		local = instant.astimezone(KYIV)
		if not any(d == local.weekday() and f <= local.time() < t for d, f, t in real_rows):
			return False
	return True


def test_the_composition_agrees_with_the_reference_on_random_cases():
	rng = random.Random(7)
	base = utc(2026, 12, 7, 0)  # a Monday
	for _case in range(250):

		def moment():
			return base + timedelta(minutes=30 * rng.randrange(0, 2 * 24 * 14))

		def span(max_hours):
			a = moment()
			return (a, a + timedelta(minutes=30 * rng.randrange(1, 2 * max_hours)))

		bookings = tuple(Booked(*span(30)) for _ in range(rng.randrange(0, 3)))
		spec = Specialist(
			"u",
			WEEKDAYS if rng.random() < 0.5 else rental.always("Europe/Kyiv"),
			bookings=bookings,
			time_off=tuple(span(20) for _ in range(rng.randrange(0, 2))),
			busy=tuple(span(10) for _ in range(rng.randrange(0, 2))),
		)
		rules = Rules(
			duration=60,
			step=60,
			buffer_before=rng.choice((0, 60, 180)),
			buffer_after=rng.choice((0, 60, 180)),
			min_notice=rng.choice((0, 600)),
		)
		start, end = span(72)
		got = rental.free_units(rules, [spec], NOW, start, end, "Europe/Kyiv") == ("u",)
		rows = None if spec.schedule != WEEKDAYS else WEEKDAYS.weekly
		assert got == reference(rules, spec, NOW, start, end, rows), (start, end, spec)


def test_the_gap_messages_are_the_real_texts_for_the_start_and_for_the_end():
	start = refused("no_such_time", wall(2027, 3, 28, 3), wall(2027, 3, 29, 12), 1, None, 60)
	end = refused("no_such_time", wall(2027, 3, 27, 12), wall(2027, 3, 28, 3), 1, None, 60)
	assert str(start) == "The start time does not exist (the clocks change then). Choose another time."
	assert str(end) == "The end time does not exist (the clocks change then). Choose another time."


def test_no_message_constant_is_defined_twice():
	import ast
	from pathlib import Path

	names = [
		target.id
		for node in ast.parse(Path(rental.__file__).read_text(encoding="utf-8")).body
		if isinstance(node, ast.Assign)
		for target in node.targets
		if isinstance(target, ast.Name) and target.id.startswith("MSG_")
	]
	assert len(names) == len(set(names))


def span(start, end, now=NOW, max_hours=None, horizon=700):
	return rental.check_span(start, end, now, "Europe/Kyiv", max_hours, horizon)


def test_the_cheap_span_checks_refuse_before_any_read():
	ok = span(utc(2026, 12, 10, 9), utc(2026, 12, 11, 9))
	assert ok is None
	for start, end, kwargs, code in (
		(utc(2026, 12, 10, 9), utc(2026, 12, 10, 9), {}, "ends_before"),
		(utc(2026, 12, 10, 9), utc(2026, 12, 9, 9), {}, "ends_before"),
		(utc(2000, 1, 1), utc(2100, 12, 31), {}, "too_long"),
		(utc(2026, 12, 10, 9), utc(2026, 12, 10, 19), {"max_hours": 8}, "too_long"),
		(utc(2026, 12, 10, 9), utc(2027, 1, 20, 9), {}, "too_long"),  # more than 744 h
		(utc(2026, 11, 1), utc(2026, 11, 2), {}, "past"),
		(utc(2030, 1, 1), utc(2030, 1, 2), {}, "too_far"),
	):
		with pytest.raises(RentalError) as caught:
			span(start, end, **kwargs)
		assert caught.value.code == code, (start, end, kwargs)
	assert span(utc(2030, 1, 1), utc(2030, 1, 2), horizon=None) is None  # no horizon, no limit
	assert span(utc(2026, 12, 10, 9), utc(2027, 1, 10, 9)) is None  # 31 days is the longest
	assert span(utc(2026, 12, 1, 6), utc(2026, 12, 1, 8)) is None  # starting right now is fine
	with pytest.raises(ValueError):
		span(datetime(2026, 12, 10, 9), datetime(2026, 12, 11, 9))  # naive is a mistake, not a guess


def test_the_loosest_horizon_never_refuses_what_a_unit_would_accept():
	assert rental.loosest_horizon(100, []) == 100
	assert rental.loosest_horizon(100, [None, 0]) == 100  # no override: the product's
	assert rental.loosest_horizon(100, [30, 900]) == 900  # a machine with a longer horizon widens it
	assert rental.loosest_horizon(100, [30, None]) == 100  # one machine keeps the product's
	assert rental.loosest_horizon(None, [30]) == 30  # the only machine has its own
	assert rental.loosest_horizon(None, [30, 0]) is None  # another machine with no limit at all
	assert rental.loosest_horizon(0, [30, 0]) is None  # 0 is no limit, as in the engine
	assert rental.loosest_horizon(None, []) is None


def test_a_structural_check_keeps_only_the_end_and_the_length_for_a_staff_override():
	far = (utc(2030, 1, 1), utc(2030, 1, 2))
	rental.check_span(
		*far, NOW, "Europe/Kyiv", None, 700, structural=True
	)  # beyond the horizon: fine for staff
	rental.check_span(
		utc(2020, 1, 1), utc(2020, 1, 2), NOW, "Europe/Kyiv", None, 700, structural=True
	)  # the past too
	with pytest.raises(RentalError):
		rental.check_span(utc(2030, 1, 2), utc(2030, 1, 1), NOW, "Europe/Kyiv", None, None, structural=True)
	with pytest.raises(RentalError):
		rental.check_span(utc(2000, 1, 1), utc(2100, 1, 1), NOW, "Europe/Kyiv", None, None, structural=True)
