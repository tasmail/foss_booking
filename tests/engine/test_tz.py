from datetime import date, datetime, time

import pytest
from conftest import local, needs_tzdata, utc

from foss_booking.engine import first_instant, load_zone, resolve_zone
from foss_booking.engine.tz import day_range, local_date, next_day_start, require_utc, window_to_utc

KYIV = "Europe/Kyiv"


def test_load_zone_unknown_and_empty():
	for bad in ("Mars/Base", "", None, "../etc/passwd"):
		with pytest.raises(ValueError):
			load_zone(bad)


def test_resolve_zone_falls_back_to_business_zone_never_to_india():
	assert resolve_zone("Mars/Base", "UTC").key == "UTC"
	assert resolve_zone("Asia/Tokyo", "UTC").key == "Asia/Tokyo"


def test_require_utc():
	assert require_utc(utc(2026, 1, 1), "x") == utc(2026, 1, 1)
	with pytest.raises(ValueError):
		require_utc(datetime(2026, 1, 1), "x")


@needs_tzdata
@pytest.mark.parametrize(
	"wall,expected",
	[
		# plain winter and summer times
		(datetime(2026, 1, 15, 9, 0), utc(2026, 1, 15, 7, 0)),
		(datetime(2026, 7, 15, 9, 0), utc(2026, 7, 15, 6, 0)),
		# spring-forward gap 03:00-04:00 on 29 March 2026: a gap time moves to the instant of the change (01:00 UTC)
		(datetime(2026, 3, 29, 2, 59), utc(2026, 3, 29, 0, 59)),
		(datetime(2026, 3, 29, 3, 0), utc(2026, 3, 29, 1, 0)),
		(datetime(2026, 3, 29, 3, 30), utc(2026, 3, 29, 1, 0)),
		(datetime(2026, 3, 29, 4, 0), utc(2026, 3, 29, 1, 0)),
		(datetime(2026, 3, 29, 4, 1), utc(2026, 3, 29, 1, 1)),
		# fall-back 25 October 2026: 03:00-03:59 happens twice, the FIRST pass (+03:00) wins
		(datetime(2026, 10, 25, 3, 30), utc(2026, 10, 25, 0, 30)),
		(datetime(2026, 10, 25, 4, 0), utc(2026, 10, 25, 2, 0)),
	],
)
def test_first_instant(wall, expected):
	assert first_instant(load_zone(KYIV), wall) == expected


@needs_tzdata
@pytest.mark.parametrize(
	"day,start,end,expected",
	[
		(date(2026, 3, 29), time(2), time(5), [(utc(2026, 3, 29, 0), utc(2026, 3, 29, 2))]),  # gap: 2 h not 3
		(date(2026, 3, 29), time(3, 15), time(3, 45), []),  # swallowed by the gap
		(date(2026, 3, 29), time(3, 30), time(5), [(utc(2026, 3, 29, 1), utc(2026, 3, 29, 2))]),
		# fall back 25 October: 04:00 +03:00 becomes 03:00 +02:00 at 01:00 UTC
		(
			date(2026, 10, 25),
			time(2),
			time(5),
			[(utc(2026, 10, 24, 23), utc(2026, 10, 25, 3))],
		),  # covers the fold
		(
			date(2026, 10, 25),
			time(3),
			time(4),
			[(utc(2026, 10, 25, 0), utc(2026, 10, 25, 2))],
		),  # the fold alone
		(  # starts inside the repeated hour
			date(2026, 10, 25),
			time(3, 30),
			time(5),
			[
				(utc(2026, 10, 25, 0, 30), utc(2026, 10, 25, 1)),
				(utc(2026, 10, 25, 1, 30), utc(2026, 10, 25, 3)),
			],
		),
		(  # ends inside the repeated hour
			date(2026, 10, 25),
			time(2),
			time(3, 30),
			[
				(utc(2026, 10, 24, 23), utc(2026, 10, 25, 0, 30)),
				(utc(2026, 10, 25, 1), utc(2026, 10, 25, 1, 30)),
			],
		),
		(  # entirely inside the repeated hour
			date(2026, 10, 25),
			time(3, 10),
			time(3, 20),
			[
				(utc(2026, 10, 25, 0, 10), utc(2026, 10, 25, 0, 20)),
				(utc(2026, 10, 25, 1, 10), utc(2026, 10, 25, 1, 20)),
			],
		),
		(date(2026, 6, 1), time(22), time(0), [(utc(2026, 6, 1, 19), utc(2026, 6, 1, 21))]),  # until midnight
	],
)
def test_window_to_utc(day, start, end, expected):
	assert window_to_utc(load_zone(KYIV), day, start, end) == expected


def test_day_range_and_local_helpers():
	zone = load_zone("Asia/Tokyo")
	days = list(day_range(zone, utc(2026, 1, 1, 20), utc(2026, 1, 2, 1)))
	assert days == [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)]
	assert local_date(zone, utc(2026, 1, 1, 20)) == date(2026, 1, 2)
	assert next_day_start(zone, date(2026, 1, 1)) == utc(2026, 1, 1, 15)


def test_local_helper_matches_first_instant():
	assert local("UTC", 2026, 1, 1, 5) == utc(2026, 1, 1, 5)


@needs_tzdata
@pytest.mark.parametrize("start,end", [(time(22), time(2)), (time(10), time(9)), (time(10), time(10))])
def test_window_that_crosses_midnight_or_is_empty_is_an_error(start, end):
	with pytest.raises(ValueError):
		window_to_utc(load_zone(KYIV), date(2026, 6, 1), start, end)
