from datetime import datetime

import pytest

from foss_booking.booking_core import logic
from foss_booking.engine.tz import load_zone


def stored(zone, local, instant):
	"""What a booking keeps: the wall-clock intent, its offset and the UTC instant (naive)."""
	return (
		zone,
		local,
		int(
			instant.replace(tzinfo=load_zone("UTC")).astimezone(load_zone(zone)).utcoffset().total_seconds()
			// 60
		),
	)


@pytest.mark.parametrize(
	("zone", "local", "start"),
	[
		("Europe/Kyiv", datetime(2027, 3, 10, 12), datetime(2027, 3, 10, 10)),
		("Europe/Kyiv", datetime(2027, 7, 10, 12), datetime(2027, 7, 10, 9)),
		("Europe/Kyiv", datetime(2027, 3, 28, 4, 0), datetime(2027, 3, 28, 1, 0)),
		(
			"Europe/Kyiv",
			datetime(2027, 10, 31, 3, 30),
			datetime(2027, 10, 31, 0, 30),
		),  # first pass of the repeated hour
		("Europe/Kyiv", datetime(2027, 10, 31, 3, 30), datetime(2027, 10, 31, 1, 30)),  # second pass
		("America/New_York", datetime(2027, 11, 7, 1, 30), datetime(2027, 11, 7, 6, 30)),
		("UTC", datetime(2027, 5, 5, 5), datetime(2027, 5, 5, 5)),
	],
)
def test_unchanged_rules_give_back_the_stored_instant_exactly(zone, local, start):
	assert logic.derive_instant(zone, local, stored(zone, local, start)[2]) == start


def test_a_changed_rule_gives_another_instant():
	"""A booking for 12:00 local made when Kyiv was at +01:00 stored 11:00 UTC. Under today's rules (+03:00 in July) the
	wall time is 09:00 UTC: the stored offset has no reading any more, so the job sees the difference and flags it."""
	moved = logic.derive_instant("Europe/Kyiv", datetime(2027, 7, 10, 12), 60)
	assert moved == datetime(2027, 7, 10, 9) and moved != datetime(2027, 7, 10, 11)


def test_a_wall_time_that_no_longer_exists_takes_the_first_instant_after_the_gap():
	# 03:30 on 28 March 2027 does not exist in Kyiv; stored with +02:00 (the old rule)
	assert logic.derive_instant("Europe/Kyiv", datetime(2027, 3, 28, 3, 30), 120) == datetime(
		2027, 3, 28, 1, 0
	)
