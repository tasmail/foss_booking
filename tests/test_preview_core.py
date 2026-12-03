from datetime import datetime, timezone

import pytest

from foss_booking.preview_core import preview, schedule_of, time_off_utc

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)
MONDAY = "2026-12-07"  # Kyiv is UTC+2 in December
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


def week(start="09:00:00", end="17:00:00", **extra):
	return {
		"zone": "Europe/Kyiv",
		"weekly": [(day, start, end) for day in DAYS],
		"overrides": [],
		"closed_days": [],
		**extra,
	}


def member(name="anna", **extra):
	return {"id": name, "schedule": week(), **extra}


EVENT = {"assignment": "Customer chooses", "duration": 30, "step": 30, "buffer_after": 10}


def starts(slots):
	return [slot["start"][11:] for slot in slots]


def test_the_acceptance_day_lists_09_00_to_16_30_in_both_zones():
	slots = preview(EVENT, [member()], "Europe/Kyiv", MONDAY, NOW, "America/New_York", only="anna")
	assert len(slots) == 16 and starts(slots)[0] == "09:00" and starts(slots)[-1] == "16:30"
	assert slots[0]["start_visitor"] == "2026-12-07 02:00" and slots[0]["start_utc"].startswith(
		"2026-12-07T07:00"
	)
	assert slots[0]["specialists"] == ["anna"] and slots[0]["seats_left"] == 1


def test_without_a_visitor_zone_the_field_is_empty():
	slots = preview(EVENT, [member()], "Europe/Kyiv", MONDAY, NOW, only="anna")
	assert slots[0]["start_visitor"] is None


def test_a_weekend_and_a_closed_day_are_empty():
	assert preview(EVENT, [member()], "Europe/Kyiv", "2026-12-06", NOW, only="anna") == []
	closed = member(schedule=week(closed_days=[MONDAY]))
	assert preview(EVENT, [closed], "Europe/Kyiv", MONDAY, NOW, only="anna") == []


def test_an_override_replaces_the_weekly_hours_and_an_unavailable_row_closes_the_day():
	other = member(schedule=week(overrides=[(MONDAY, False, "10:00:00", "12:00:00")]))
	assert starts(preview(EVENT, [other], "Europe/Kyiv", MONDAY, NOW, only="anna")) == [
		"10:00",
		"10:30",
		"11:00",
		"11:30",
	]
	off = member(schedule=week(overrides=[(MONDAY, True, None, None)]))
	assert preview(EVENT, [off], "Europe/Kyiv", MONDAY, NOW, only="anna") == []


def test_time_off_is_wall_clock_in_the_schedule_zone_and_all_day_covers_whole_dates():
	zone = "Europe/Kyiv"
	assert time_off_utc(zone, [("2026-12-07 10:00:00", "2026-12-07 12:00:00", 0)]) == (
		(datetime(2026, 12, 7, 8, tzinfo=timezone.utc), datetime(2026, 12, 7, 10, tzinfo=timezone.utc)),
	)
	assert time_off_utc(zone, [("2026-12-07 15:00:00", "2026-12-08 01:00:00", 1)]) == (
		(datetime(2026, 12, 6, 22, tzinfo=timezone.utc), datetime(2026, 12, 8, 22, tzinfo=timezone.utc)),
	)
	assert starts(
		preview(
			EVENT,
			[member(time_off=[("2026-12-07 10:00:00", "2026-12-07 12:00:00", 0)])],
			"Europe/Kyiv",
			MONDAY,
			NOW,
			only="anna",
		)
	)[:4] == ["09:00", "12:00", "12:30", "13:00"]  # 09:30 + 30 min + 10 min buffer touches 10:00
	whole = member(time_off=[(MONDAY + " 00:00:00", MONDAY + " 00:00:00", 1)])
	assert preview(EVENT, [whole], "Europe/Kyiv", MONDAY, NOW, only="anna") == []


def test_bookings_and_busy_time_block_slots_and_capacity_allows_more():
	booked = [("2026-12-07 08:00:00", "2026-12-07 08:30:00", None, None)]  # 10:00 Kyiv
	assert "10:00" not in starts(
		preview(EVENT, [member(bookings=booked)], "Europe/Kyiv", MONDAY, NOW, only="anna")
	)
	two = member(bookings=booked, capacity=2)
	assert "10:00" in starts(preview(EVENT, [two], "Europe/Kyiv", MONDAY, NOW, only="anna"))
	busy = [("2026-12-07 08:00:00", "2026-12-07 09:00:00")]
	assert "10:30" not in starts(preview(EVENT, [member(busy=busy)], "Europe/Kyiv", MONDAY, NOW, only="anna"))
	blocked = [("2026-12-07 08:00:00", "2026-12-07 08:30:00", "2026-12-07 07:50:00", "2026-12-07 08:40:00")]
	slots = preview(EVENT, [member(bookings=blocked)], "Europe/Kyiv", MONDAY, NOW, only="anna")
	assert "09:00" in starts(slots) and "09:30" not in starts(slots)  # the booking holds its own buffers


def test_a_customer_chooses_service_lists_only_the_chosen_specialist():
	team = [member("anna"), member("boris", schedule=week("10:00:00", "18:00:00"))]
	slots = preview(EVENT, team, "Europe/Kyiv", MONDAY, NOW, only="boris")
	assert {name for slot in slots for name in slot["specialists"]} == {"boris"} and starts(slots)[
		0
	] == "10:00"


def test_round_robin_offers_a_slot_when_any_specialist_is_free_collective_when_all():
	team = [member("anna"), member("boris", schedule=week("10:00:00", "18:00:00"))]
	round_robin = preview({**EVENT, "assignment": "Round robin"}, team, "Europe/Kyiv", MONDAY, NOW)
	collective = preview({**EVENT, "assignment": "Collective"}, team, "Europe/Kyiv", MONDAY, NOW)
	assert starts(round_robin)[0] == "09:00" and starts(round_robin)[-1] == "17:30"
	assert round_robin[0]["specialists"] == ["anna"] and round_robin[2]["specialists"] == ["anna", "boris"]
	assert starts(collective)[0] == "10:00" and starts(collective)[-1] == "16:30"
	assert collective[0]["specialists"] == ["anna", "boris"]


def test_an_override_of_the_rules_applies_to_one_specialist_and_zero_means_inherit():
	team = [
		member("anna", override={"buffer_after": 0, "daily_limit": 0}),
		member("boris", override={"buffer_before": 20}),
	]
	rr = {**EVENT, "assignment": "Round robin", "buffer_after": 0}
	slots = preview(rr, team, "Europe/Kyiv", MONDAY, NOW)
	assert len(slots) == 16
	booked = [("2026-12-07 07:00:00", "2026-12-07 07:30:00", None, None)]  # 09:00 Kyiv
	boris = member("boris", bookings=booked, override={"buffer_before": 30})
	assert "09:30" not in starts(
		preview({**EVENT, "buffer_after": 0}, [boris], "Europe/Kyiv", MONDAY, NOW, only="boris")
	)
	plain = member("boris", bookings=booked, override={"buffer_before": 0})
	assert "09:30" in starts(
		preview({**EVENT, "buffer_after": 0}, [plain], "Europe/Kyiv", MONDAY, NOW, only="boris")
	)


def test_rules_of_the_event_apply_notice_daily_limit_and_time_off_buffers():
	soon = datetime(2026, 12, 7, 6, 45, tzinfo=timezone.utc)  # 08:45 Kyiv
	notice = {**EVENT, "min_notice": 60}
	assert starts(preview(notice, [member()], "Europe/Kyiv", MONDAY, soon, only="anna"))[0] == "10:00"
	booked = [("2026-12-07 07:00:00", "2026-12-07 07:30:00", None, None)]
	limit = {**EVENT, "daily_limit": 1}
	assert preview(limit, [member(bookings=booked)], "Europe/Kyiv", MONDAY, NOW, only="anna") == []
	off = [("2026-12-07 10:00:00", "2026-12-07 12:00:00", 0)]
	loose = preview(
		EVENT, [member(time_off=off)], "Europe/Kyiv", MONDAY, NOW, only="anna", may_overlap_time_off=True
	)
	assert "09:30" in starts(loose)


def test_the_horizon_counts_business_zone_days():
	near = {**EVENT, "horizon_days": 1}
	assert preview(near, [member()], "Europe/Kyiv", "2026-12-04", NOW, only="anna") != []
	assert preview(near, [member()], "Europe/Kyiv", "2026-12-09", NOW, only="anna") == []


def test_a_schedule_is_built_from_frappe_values():
	schedule = schedule_of(
		week(overrides=[(MONDAY, False, "10:00:00", "12:00:00")], closed_days=["2026-12-25"])
	)
	assert len(schedule.weekly) == 5 and schedule.weekly[0][0] == 0
	assert schedule.closed_days and len(schedule.overrides[datetime(2026, 12, 7).date()]) == 1


def test_invalid_input_raises():
	with pytest.raises(ValueError):
		preview(EVENT, [member()], "Mars/Olympus", MONDAY, NOW, only="anna")
	with pytest.raises(ValueError):
		preview(EVENT, [member()], "Europe/Kyiv", MONDAY, NOW, "Foo/Bar", only="anna")
