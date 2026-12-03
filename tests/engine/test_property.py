"""Seeded randomised property test of the slot engine (single mode)."""

import random
from datetime import timedelta

from conftest import EARLY, needs_tzdata, utc

from foss_booking.engine import Booked, Rules, Schedule, Specialist, expand_windows, get_slots
from foss_booking.engine.tz import load_zone, local_date

ZONES = ["UTC", "Europe/Kyiv", "America/New_York", "Asia/Kolkata", "Pacific/Auckland", "Asia/Tokyo"]
SEED = 20261203


def _interval(rng, base):
	start = base + timedelta(minutes=5 * rng.randrange(0, 12 * 24 * 8))
	return start, start + timedelta(minutes=5 * rng.randrange(1, 60))


def _case(rng):
	from datetime import time

	zone = rng.choice(ZONES)
	weekly = tuple(
		(rng.randrange(7), time(rng.randrange(0, 20), 5 * rng.randrange(12)), time(rng.randrange(20, 24), 0))
		for _ in range(rng.randrange(1, 6))
	)
	base = utc(2026, rng.choice([3, 10, 6]), rng.choice([20, 24, 1]))
	step = rng.choice([5, 10, 15, 30, 60])
	r = Rules(
		duration=rng.choice([5, 15, 30, 45, 60, 90]),
		step=step,
		buffer_before=rng.choice([0, 0, 5, 15]),
		buffer_after=rng.choice([0, 0, 10, 30]),
		min_notice=rng.choice([0, 60, 600]),
		horizon_days=rng.choice([None, None, 3, 6]),
		daily_limit=rng.choice([None, None, 1, 3]),
		buffers_may_overlap_time_off=rng.random() < 0.3,
	)
	spec = Specialist(
		id="a",
		schedule=Schedule(zone, weekly=weekly),
		capacity=rng.choice([1, 1, 2]),
		time_off=tuple(_interval(rng, base) for _ in range(rng.randrange(3))),
		busy=tuple(_interval(rng, base) for _ in range(rng.randrange(5))),
		bookings=tuple(Booked(*_interval(rng, base)) for _ in range(rng.randrange(5))),
	)
	return r, spec, base


@needs_tzdata
def test_random_cases_hold_the_invariants():
	rng = random.Random(SEED)
	total = 0
	for _ in range(150):
		r, spec, base = _case(rng)
		now = base + timedelta(hours=rng.randrange(0, 48))
		start, end = base, base + timedelta(days=8)
		slots = get_slots(r, [spec], "single", now, start, end, "Europe/Kyiv")
		got = [s.start for s in slots]
		total += len(got)
		windows = expand_windows(spec.schedule, start, end)
		zone = load_zone(spec.schedule.zone)
		assert got == sorted(set(got)), "duplicate or unordered instants"
		for slot in slots:
			s = slot.start
			e = s + timedelta(minutes=r.duration)
			assert start <= s < end and s >= now + timedelta(minutes=r.min_notice)
			window = next(w for w in windows if w[0] <= s and e <= w[1])  # inside a window
			assert (s - window[0]) % timedelta(minutes=r.step) == timedelta(0), "stepping is stable"
			ext = (s - timedelta(minutes=r.buffer_before), e + timedelta(minutes=r.buffer_after))
			for a, b in spec.busy:
				assert not (ext[0] < b and a < ext[1])
			for a, b in spec.time_off:
				lo, hi = (s, e) if r.buffers_may_overlap_time_off else ext
				assert not (lo < b and a < hi)
			overlapping = [b for b in spec.bookings if ext[0] < b.blocked[1] and b.blocked[0] < ext[1]]
			assert len(overlapping) < spec.capacity
			if r.daily_limit:
				day = local_date(zone, s)
				assert sum(local_date(zone, b.start) == day for b in spec.bookings) < r.daily_limit
	assert total > 200, "the seed must exercise real slots"


@needs_tzdata
def test_running_twice_gives_the_same_result():
	rng = random.Random(SEED)
	r, spec, base = _case(rng)
	args = (r, [spec], "single", EARLY, base, base + timedelta(days=8), "UTC")
	assert get_slots(*args) == get_slots(*args)
