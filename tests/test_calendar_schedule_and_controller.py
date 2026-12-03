import random
from datetime import datetime, timedelta

import pytest
from helpers import Row  # noqa: F401 - kept for symmetry with the other controller tests
from test_controllers import make, refused

from foss_booking.calendars import provider, schedule


def test_the_wait_is_the_cache_time_and_doubles_with_every_error_up_to_six_hours():
	assert [schedule.wait_minutes(5, n) for n in range(9)] == [5, 10, 20, 40, 80, 160, 320, 360, 360]
	assert schedule.wait_minutes(0, 0) == 5 and schedule.wait_minutes(None, 0) == 5
	assert schedule.wait_minutes(10_000, 0) == 1440 and schedule.wait_minutes(10_000, 3) == 1440
	assert schedule.wait_minutes(-4, 0) == 1


def test_the_jitter_is_added_never_subtracted_and_is_at_most_ten_percent():
	now = datetime(2027, 3, 1, 12, 0)
	assert schedule.next_refresh(now, 10, 0, rand=lambda: 0) == now + timedelta(minutes=10)
	assert schedule.next_refresh(now, 10, 0, rand=lambda: 1) == now + timedelta(minutes=11)
	for _ in range(50):
		got = schedule.next_refresh(now, 10, 0, rand=random.random) - now
		assert timedelta(minutes=10) <= got <= timedelta(minutes=11)


def test_the_minimum_interval():
	now = datetime(2027, 3, 1, 12, 0, 30)
	assert schedule.recently_tried(now, datetime(2027, 3, 1, 12, 0, 20))
	assert not schedule.recently_tried(now, datetime(2027, 3, 1, 12, 0, 0))
	assert not schedule.recently_tried(now, None)


def test_the_provider_interface_has_no_write_path_for_the_feed():
	base = provider.CalendarProvider()
	assert base.create({}) is None and base.update({}) is None and base.delete({}) is None
	for name in ("busy", "recheck", "test"):
		with pytest.raises(NotImplementedError):
			getattr(base, name)(None) if name != "busy" else base.busy(None, None, None)
	assert provider.provider_for("Google") is None and provider.provider_for("Microsoft") is None


def connection(**values):
	return make(
		"booking_calendar_connection",
		"BookingCalendarConnection",
		**{"provider": "ICS feed", "cache_minutes": 5, "next_refresh_at": "x", **values},
	)


def test_the_feed_address_is_checked_when_it_is_saved(frappe):
	for url in (
		"http://example.com/a.ics",
		"https://u:p@example.com/a",
		"https://127.0.0.1/a.ics",
		"https://[::1]/a",
	):
		refused(frappe, connection(ics_url=url))
	frappe.translated["The calendar address must start with https://."] = "Адреса має починатися з https://."
	assert "https://." in refused(frappe, connection(ics_url="http://example.com/a.ics"))
	for url in ("https://calendar.example.com/ical/secret/basic.ics", "*****", None, ""):
		doc = connection(ics_url=url)
		doc.validate()
		assert doc.next_refresh_at is None  # a saved connection is fetched at the next run
	other = connection(provider="Google", ics_url="http://not-used.example")
	other.validate()


def test_the_cache_time_is_kept_in_its_limits(frappe):
	for given, kept in ((0, 5), (None, 5), (3, 3), (99_999, 1440)):
		doc = connection(cache_minutes=given)
		doc.validate()
		assert doc.cache_minutes == kept


def test_the_error_of_a_bad_address_does_not_echo_it(frappe):
	text = refused(frappe, connection(ics_url="http://secret-host.example/key=SECRETKEY"))
	assert "SECRETKEY" not in text and "secret-host" not in text
