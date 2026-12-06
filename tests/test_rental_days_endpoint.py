"""The rental calendar endpoint `rental_days` (no site): the answer of `rental/days.py` from a loaded context, and the
whitelisted function with the rate limit, the cache and the refusals, on a stub of Frappe (the modules of the public pages
that need a site are stubbed; `tests/integration/shop.py` runs the real thing)."""

import importlib
import json
import sys
from datetime import datetime, time, timedelta
from types import ModuleType, SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from engine.conftest import needs_tzdata
from strings import PACKAGE

from foss_booking.engine import Booked, Resource, Rules, Schedule, rental
from foss_booking.engine.tz import UTC
from foss_booking.rental import days

pytestmark = needs_tzdata
ZONE = "Europe/Kyiv"
KYIV = ZoneInfo(ZONE)
NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)  # 08:00 in Kyiv


def event(**values):
	return SimpleNamespace(
		**{
			"slot_step_minutes": 60,
			"rental_min_hours": 2,
			"rental_max_hours": 48,
			"horizon_days": None,
			"resources": [],
			**values,
		}
	)


def context(units=None, **values):
	units = [Resource("a", rental.always(ZONE))] if units is None else units
	return SimpleNamespace(
		event=event(**values), zone=ZONE, rules=Rules(duration=60, step=60), resources=units
	)


def local(*args):
	return datetime(*args, tzinfo=KYIV)


# --- the answer ---------------------------------------------------------------------------------------------------


def test_the_answer_names_the_zone_the_rental_fields_and_the_starts_as_utc_instants():
	reply = days.answer(context(), 2026, 12, None, NOW)
	assert (reply["zone"], reply["month"], reply["step"], reply["min_hours"], reply["max_hours"]) == (
		ZONE,
		"2026-12",
		60,
		2,
		48,
	)
	assert "ends" not in reply and set(reply) == {
		"zone",
		"month",
		"first",
		"last",
		"step",
		"min_hours",
		"max_hours",
		"starts",
	}
	assert reply["starts"]["2026-12-05"][0] == "2026-12-04T22:00:00Z"  # 00:00 local, as a UTC instant
	assert reply["starts"]["2026-12-01"][0] == "2026-12-01T06:00:00Z"  # nothing before now
	json.dumps(reply)  # plain data: it goes over the wire as it is


def test_the_answer_carries_no_resource_booking_or_person_data():
	booking = Booked(datetime(2026, 12, 8, 6, tzinfo=UTC), datetime(2026, 12, 8, 10, tzinfo=UTC))
	reply = days.answer(
		context([Resource("secret-unit", rental.always(ZONE), bookings=(booking,))]), 2026, 12, None, NOW
	)
	text = json.dumps(reply)
	assert "secret-unit" not in text and "@" not in text
	assert (
		"2026-12-08T04:00:00Z" in text and "2026-12-08T06:00:00Z" not in text
	)  # the booked hours are not offered


def test_with_a_start_the_answer_has_the_ends_of_that_start_instead_of_the_starts():
	start = datetime(2026, 12, 8, 6, tzinfo=UTC)  # 08:00 local
	reply = days.answer(context(), 2026, 12, start, NOW)
	assert (
		"starts" not in reply and reply["ends"]["2026-12-08"][0] == "2026-12-08T08:00:00Z"
	)  # 10:00 local, 2 h on
	assert (
		reply["ends"]["2026-12-10"][-1] == "2026-12-10T06:00:00Z" and "2026-12-11" not in reply["ends"]
	)  # 48 h at most


def test_the_months_shown_run_from_this_month_to_the_horizon_or_two_years():
	assert days.months(event(), ZONE, NOW) == (2026 * 12 + 11, 2026 * 12 + 11 + 24)
	first, last = days.months(event(horizon_days=70), ZONE, NOW)
	assert last - first == 2  # 1 December + 70 days is in February
	loose = event(horizon_days=None, resources=[{"horizon_days": 90}, {"horizon_days": 0}])
	assert (
		days.months(loose, ZONE, NOW)[1] - days.months(loose, ZONE, NOW)[0] == 24
	)  # a unit without a limit: the cap
	override = event(horizon_days=10, resources=[{"horizon_days": 90}])
	assert days.months(override, ZONE, NOW)[1] - days.months(override, ZONE, NOW)[0] == 3


def test_a_month_outside_the_shown_range_has_no_days_and_a_product_without_units_has_none():
	for year, month in ((2026, 11), (2029, 1)):
		reply = days.answer(context(), year, month, None, NOW)
		assert reply["starts"] == {} and reply["first"] == "2026-12" and reply["last"] == "2028-12"
	assert days.answer(context([]), 2026, 12, None, NOW)["starts"] == {}
	assert days.answer(context([]), 2026, 12, NOW, NOW)["ends"] == {}


def test_a_month_or_a_start_that_cannot_have_days_is_refused_before_anything_is_loaded():
	start = datetime(2026, 12, 8, 6, tzinfo=UTC)

	def ask(year, month, at=None):
		return days.wanted(event(), ZONE, year, month, at, NOW)

	assert ask(2026, 12) and ask(2028, 12) and not ask(2026, 11) and not ask(2029, 1) and not ask(2200, 12)
	assert ask(2026, 12, start) and not ask(2027, 1, start)  # 48 h at most: 8 December does not reach January
	assert not ask(2027, 3, start)
	assert not ask(2200, 12, datetime(1970, 1, 1, tzinfo=UTC))  # the case that loaded 230 years
	assert not ask(2026, 12, datetime(2026, 11, 30, 6, tzinfo=UTC))  # a start in the past
	assert not ask(2026, 12, datetime(2027, 1, 5, 6, tzinfo=UTC))  # a start after the month
	assert ask(2027, 1, datetime(2026, 12, 31, 6, tzinfo=UTC))
	assert not ask(2027, 1, datetime(2026, 12, 29, 6, tzinfo=UTC))  # more than 48 h before January
	shell = days.shell(event(), ZONE, 2200, 12, start, NOW)
	assert (
		shell["ends"] == {}
		and "starts" not in shell
		and shell["first"] == "2026-12"
		and shell["max_hours"] == 48
	)


def test_a_schedule_with_closed_nights_and_weekends_shows_only_the_working_days():
	week = Schedule(ZONE, weekly=tuple((d, time(8), time(20)) for d in range(5)))
	reply = days.answer(context([Resource("a", week)], rental_min_hours=1), 2026, 12, None, NOW)
	assert "2026-12-05" not in reply["starts"] and "2026-12-06" not in reply["starts"]
	assert reply["starts"]["2026-12-07"][0] == "2026-12-07T06:00:00Z"  # 08:00 local
	assert len(reply["starts"]["2026-12-07"]) == 12


def test_the_maximum_is_the_cap_when_the_product_has_none():
	assert days.answer(context(rental_max_hours=None), 2026, 12, None, NOW)["max_hours"] == 744
	assert days.answer(context(rental_max_hours=0), 2026, 12, None, NOW)["max_hours"] == 744


def test_the_range_to_load_covers_the_month_the_start_and_the_longest_rental():
	low, high = days.window(ZONE, 2027, 3)
	assert (high - low) == timedelta(days=31) - timedelta(
		hours=1
	)  # the spring change makes March an hour short
	assert low == datetime(2027, 2, 28, 22, tzinfo=UTC)
	early = datetime(2027, 2, 20, 8, tzinfo=UTC)
	assert days.window(ZONE, 2027, 3, early)[0] == early
	assert days.load_range(event(), ZONE, 2027, 3)[1] - high == timedelta(hours=48)


def test_a_stamp_is_the_utc_instant_with_a_z_and_a_bad_one_is_none():
	instant = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
	assert (
		days.stamp(instant) == "2026-12-07T06:00:00Z" and days.parse_stamp("2026-12-07T06:00:00Z") == instant
	)
	assert days.stamp(local(2026, 12, 7, 8)) == "2026-12-07T06:00:00Z"
	for bad in ("2026-12-07", "2026-12-07T06:00:00+02:00", "x", "", None, 5):
		assert days.parse_stamp(bad) is None


# --- the whitelisted function -------------------------------------------------------------------------------------


@pytest.fixture
def pages(monkeypatch, frappe):
	"""`foss_booking.pages.api` and `.service` imported on the stub of Frappe, with the modules that need a site stubbed."""
	before = set(sys.modules)
	for name in [
		n
		for n in sys.modules
		if n.startswith(("foss_booking.pages.", "foss_booking.booking_core.", "foss_booking.shop"))
	]:
		if name not in (
			"foss_booking.pages.logic",
			"foss_booking.booking_core.logic",
			"foss_booking.booking_core.errors",
		):
			monkeypatch.delitem(sys.modules, name)

	class Base:
		def __init__(self, *args, **kwargs):
			pass

	for name in (
		"frappe.website",
		"frappe.website.page_renderers",
		"frappe.website.page_renderers.base_template_page",
	):
		stub = mock.MagicMock(name=name)
		stub.BaseTemplatePage = Base
		monkeypatch.setitem(sys.modules, name, stub)
	for name in ("werkzeug", "werkzeug.wrappers", "frappe.utils", "frappe.utils.password"):
		monkeypatch.setitem(sys.modules, name, mock.MagicMock(name=name))
	frappe.local.response = {}
	frappe.local.request_ip = "203.0.113.5"
	store, ttls = {}, {}
	frappe.cache = lambda: SimpleNamespace(
		make_key=lambda key: key,
		get=lambda key: store.get(key),
		get_value=lambda key: store.get(key),
		set_value=lambda key, value, expires_in_sec=None: (
			store.update({key: value}) or ttls.update({key: expires_in_sec})
		),
		incr=lambda key: 1,
		ttl=lambda key: 5,
		expire=lambda key, seconds: None,
	)
	api = importlib.import_module("foss_booking.pages.api")
	service = importlib.import_module("foss_booking.pages.service")
	monkeypatch.setattr(service, "is_enabled", lambda: True)
	monkeypatch.setattr(service, "settings", lambda: SimpleNamespace(business_time_zone=ZONE))
	yield SimpleNamespace(api=api, service=service, store=store, ttls=ttls, frappe=frappe)
	for name in set(sys.modules) - before:
		if name.startswith("foss_booking."):
			del sys.modules[name]
	for module in ("api", "service", "render"):
		vars(importlib.import_module("foss_booking.pages")).pop(module, None)


def offer_on(monkeypatch, pages, found="CRANE"):
	shop = ModuleType("foss_booking.shop")
	shop.rental_offer = lambda item: SimpleNamespace(name="OFFER") if item == found else None
	monkeypatch.setitem(sys.modules, "foss_booking.shop", shop)
	monkeypatch.setattr(
		pages.api, "datetime", SimpleNamespace(now=lambda tz=None: NOW, strptime=datetime.strptime)
	)
	calls = []
	monkeypatch.setattr(
		pages.service,
		"rental_days",
		lambda offer, year, month, start=None: (
			calls.append((offer.name, year, month, start)) or {"month": f"{year}-{month}"}
		),
	)
	return calls


def test_a_guest_gets_the_days_of_a_rental_product(monkeypatch, pages):
	calls = offer_on(monkeypatch, pages)
	pages.frappe.session.user = "Guest"
	reply = pages.api.rental_days("CRANE", "2026-12")
	assert reply == {"ok": True, "month": "2026-12"} and calls == [("OFFER", 2026, 12, None)]
	assert pages.api.rental_days("CRANE")["month"] == "2026-12"  # no month: this month of the business zone
	start = pages.api.rental_days("CRANE", "2027-01", "2026-12-31T22:00:00Z")
	assert calls[-1] == ("OFFER", 2027, 1, datetime(2026, 12, 31, 22, tzinfo=UTC)) and start["ok"]


def test_a_plain_product_an_unknown_one_and_a_bad_request_are_refused_with_a_clean_answer(monkeypatch, pages):
	calls = offer_on(monkeypatch, pages)
	for args, status, code in (
		(("PLAIN", "2026-12"), 404, "not_found"),
		((None, "2026-12"), 404, "not_found"),
		((["x"], "2026-12"), 404, "not_found"),
		(("CRANE", "December"), 400, "bad_month"),
		(("CRANE", "2026-13"), 400, "bad_month"),
		(("CRANE", "2026-12", "tomorrow"), 400, "bad_start"),
		(("CRANE", "2026-12", "2026-12-07T06:00:00+02:00"), 400, "bad_start"),
	):
		reply = pages.api.rental_days(*args)
		assert reply["ok"] is False and reply["code"] == code, args
		assert pages.frappe.local.response["http_status_code"] == status, args
		assert "Traceback" not in json.dumps(reply)
	assert calls == []  # nothing is computed for a refused request


def test_the_function_is_off_when_booking_is_off_and_counted_per_client(monkeypatch, pages):
	offer_on(monkeypatch, pages)
	monkeypatch.setattr(pages.service, "is_enabled", lambda: False)
	assert pages.api.rental_days("CRANE")["code"] == "not_found"
	monkeypatch.setattr(pages.service, "is_enabled", lambda: True)
	seen = []
	monkeypatch.setattr(pages.service, "hit", lambda kind, **kwargs: seen.append(kind) or len(seen) < 2)
	assert pages.api.rental_days("CRANE")["ok"]
	limited = pages.api.rental_days("CRANE")
	assert seen == ["days", "days"] and limited["code"] == "rate_limited"
	assert pages.frappe.local.response["http_status_code"] == 429
	assert pages.service.LIMITS["days"] == pages.service.LIMITS["slots"]  # as the slot picker


class Frozen(datetime):
	@classmethod
	def now(cls, tz=None):
		return NOW


def test_the_answer_is_kept_a_few_seconds_per_product_version_month_and_start(monkeypatch, pages):
	service = pages.service
	monkeypatch.setattr(service, "datetime", Frozen)  # the months shown start at this month
	loaded = []
	context_ = context()
	monkeypatch.setattr(service, "load_context", lambda *args: loaded.append(args) or context_)
	monkeypatch.setattr(service, "_slot_version", lambda offer: 7)
	offer = SimpleNamespace(name="OFFER", **vars(event()))
	first = service.rental_days(offer, 2026, 12)
	assert first["month"] == "2026-12" and len(loaded) == 1 and first["starts"]
	assert service.rental_days(offer, 2026, 12) == first and len(loaded) == 1  # from the cache
	keys = list(pages.store)
	assert keys == ["foss_booking:days:OFFER:7:2026-12:"] and pages.ttls[keys[0]] == service.SLOT_TTL
	service.rental_days(offer, 2027, 1)
	service.rental_days(offer, 2026, 12, datetime(2026, 12, 8, 6, tzinfo=UTC))
	assert len(loaded) == 3 and "foss_booking:days:OFFER:7:2026-12:2026-12-08T06:00:00Z" in pages.store
	monkeypatch.setattr(
		service, "_slot_version", lambda offer: 8
	)  # any change of a Booking moves the version
	service.rental_days(offer, 2026, 12)
	assert len(loaded) == 4
	service.rental_days(offer, 2026, 12, now=NOW)  # a fixed `now` is never cached
	assert len(loaded) == 5 and len(pages.store) == 4


def test_a_request_outside_the_shown_range_loads_and_keeps_nothing(monkeypatch, pages):
	service = pages.service
	monkeypatch.setattr(service, "datetime", Frozen)
	loaded = []
	monkeypatch.setattr(service, "load_context", lambda *args: loaded.append(args) or context())
	offer = SimpleNamespace(name="OFFER", **vars(event()))
	far = service.rental_days(offer, 2200, 12, datetime(1970, 1, 1, tzinfo=UTC))
	assert far["ends"] == {} and far["zone"] == ZONE and far["month"] == "2200-12"
	assert service.rental_days(offer, 2029, 1)["starts"] == {}
	assert service.rental_days(offer, 2026, 12, datetime(2026, 11, 1, tzinfo=UTC))["ends"] == {}
	assert loaded == [] and pages.store == {}  # no database read, nothing cached under a key of the guest


def test_the_bookings_are_read_over_the_month_plus_the_longest_rental(monkeypatch, pages):
	service = pages.service
	loaded = []
	monkeypatch.setattr(service, "load_context", lambda *args: loaded.append(args) or context())
	monkeypatch.setattr(service, "_slot_version", lambda offer: 1)
	offer = SimpleNamespace(name="OFFER", **vars(event()))
	service.rental_days(offer, 2026, 12, now=NOW)
	name, low, high, now = loaded[0]
	assert (
		name == "OFFER"
		and low == datetime(2026, 11, 30, 22)
		and high == datetime(2026, 12, 31, 22) + timedelta(hours=48)
	)
	assert now == datetime(2026, 12, 1, 6)  # naive UTC, as the database stores it


# --- what the code says -------------------------------------------------------------------------------------------


def test_the_endpoint_is_a_guest_readable_get_function_behind_the_guard():
	body = (PACKAGE / "pages" / "api.py").read_text(encoding="utf-8")
	head = body[body.index("def rental_days") - 140 : body.index("def rental_days")]
	assert '@frappe.whitelist(allow_guest=True, methods=["GET"])' in head and "@_guarded" in head
	assert 'service.limited("days")' in body and "shop.rental_offer(item_code)" in body
	assert body.index('service.limited("days")') < body.index(
		"shop.rental_offer(item_code)"
	)  # counted before any work
	text = (PACKAGE / "pages" / "service.py").read_text(encoding="utf-8")
	assert "_slot_version(offer.name)" in text and "expires_in_sec=SLOT_TTL" in text
	assert "booking_changed" in text and "bump_slots(offer)" in text  # the same drop as the slot cache


def test_the_calendar_reads_the_engine_and_changes_none_of_the_booking_rules():
	for path in ("engine/rental_days.py", "rental/days.py"):
		text = (PACKAGE / path).read_text(encoding="utf-8")
		assert "frappe" not in text.replace("no Frappe", "")  # pure
	engine = (PACKAGE / "engine" / "rental_days.py").read_text(encoding="utf-8")
	assert "_seats_left" in engine and "expand_windows" in engine and "wall_instants" in engine
	for name in (
		"rental.py",
		"slots.py",
		"tz.py",
	):  # the rules the booking applies are untouched by this feature
		assert "rental_days" not in (PACKAGE / "engine" / name).read_text(encoding="utf-8")
