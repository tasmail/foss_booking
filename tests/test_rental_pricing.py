"""Rental pricing: whole hours rounded up, the minimum, hours x rate (Decimal), nothing from Frappe."""

import ast
from decimal import Decimal
from pathlib import Path

import pytest

from foss_booking.rental import pricing
from foss_booking.rental.pricing import PricingError


@pytest.mark.parametrize(
	"minutes,hours", [(1, 1), (59, 1), (60, 1), (61, 2), (120, 2), (121, 3), (23 * 60, 23), (744 * 60, 744)]
)
def test_a_started_hour_is_billed(minutes, hours):
	assert pricing.hours_of(minutes) == hours


def test_the_minimum_hours_bill_a_short_rental_as_the_minimum():
	assert pricing.billable_hours(30, 3) == 3
	assert pricing.billable_hours(180, 3) == 3
	assert pricing.billable_hours(181, 3) == 4
	assert pricing.billable_hours(30) == 1


def test_the_price_is_billable_hours_times_the_rate():
	result = pricing.quote(90, "7000", min_hours=1)
	assert (result.hours, result.billable_hours, result.net) == (2, 2, Decimal(14000))
	assert pricing.quote(30, 450.5, min_hours=4).net == Decimal("1802.0")  # 4 x 450.5, no float error
	assert pricing.quote(24 * 60, Decimal(0)).net == Decimal(0)
	assert pricing.quote(23 * 60, "100.10").net == Decimal("2302.30")


def test_a_float_rate_is_read_as_written_not_as_binary():
	assert pricing.to_rate(0.1) == Decimal("0.1") and pricing.quote(60, 0.1).net == Decimal("0.1")


@pytest.mark.parametrize("bad", [-1, "-0.01", "abc", None, float("nan"), float("inf"), "1e999"])
def test_a_bad_rate_is_refused(bad):
	with pytest.raises(PricingError):
		pricing.to_rate(bad)


@pytest.mark.parametrize("minutes", [0, -5, 1.5, True, None, "60"])
def test_a_bad_duration_is_refused(minutes):
	with pytest.raises(PricingError):
		pricing.hours_of(minutes)


@pytest.mark.parametrize("minimum", [0, -1, 1.5, True, None])
def test_a_bad_minimum_is_refused(minimum):
	with pytest.raises(PricingError):
		pricing.billable_hours(60, minimum)


def test_the_pricing_module_imports_only_the_standard_library():
	import sys

	path = Path(pricing.__file__)
	for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
		names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
		if isinstance(node, ast.ImportFrom) and node.level == 0:
			names = [node.module]
		for name in names:
			assert name.split(".")[0] in sys.stdlib_module_names, name


def test_big_numbers_stay_exact_integers_and_exact_money():
	assert pricing.hours_of(10**30) == 10**30 // 60 + 1
	assert pricing.hours_of(60 * 10**20) == 10**20
	rate = Decimal("999999999999.999999999999")
	assert (
		pricing.quote(60 * 10**20, rate).net == rate * 10**20
	)  # the default 28-digit context would round this
	assert pricing.quote(10**30, "1").net == Decimal(10**30 // 60 + 1)


def test_an_item_price_becomes_an_hourly_rate_through_the_uom_of_the_item():
	hourly = pricing.hourly_rate
	assert hourly("7000", "Hour", "Nos") == Decimal(7000)  # the price is already per hour
	assert hourly("7000", None, "Hour") == Decimal(7000)  # the stock unit is the hour
	assert hourly("7000", None, "Nos") == Decimal(7000)  # no Hour row: the price is what one hour costs
	assert hourly("56000", None, "Nos", {"Hour": 0.125}) == Decimal(
		7000
	)  # a Nos is hired for 8 hours: 1 h = 1/8 Nos
	assert hourly("56000", "Nos", "Nos", {"Hour": "0.125"}) == Decimal(7000)
	assert hourly("2000", "Box", "Nos", {"Box": 4, "Hour": 1}) == Decimal(
		500
	)  # per Box (4 Nos) -> per Nos -> per hour
	assert hourly("100", "Box", "Nos", {"Hour": 1}) == Decimal(100)  # a UOM the table does not know: as it is
	with pytest.raises(PricingError):
		hourly("x", None, "Hour")


class _Event(dict):
	__getattr__ = dict.get


def test_the_item_price_wins_and_the_price_field_is_the_fallback(monkeypatch):
	from foss_booking.rental import rates

	event = _Event(item="CRANE", item_doctype="Item", price=500, currency="UAH", rental_min_hours=2)
	monkeypatch.setattr(rates, "item_rate", lambda code: (Decimal(7000), "EUR"))
	priced = rates.price(event, 90)
	assert (priced.source, priced.currency, priced.quote.rate, priced.quote.net) == (
		"item",
		"EUR",
		7000,
		14000,
	)
	monkeypatch.setattr(rates, "item_rate", lambda code: None)  # no ERPNext, no list or no Item Price
	priced = rates.price(event, 90)
	assert (priced.source, priced.currency, priced.quote.net) == ("event", "UAH", Decimal(1000))
	assert rates.price(_Event(price=0, rental_min_hours=1), 60) is None
	assert rates.price(_Event(item="CRANE", item_doctype="Item"), 60) is None
	assert rates.rate_of(_Event(item="X", item_doctype="Website Item", price=5, currency="UAH"))[2] == "event"


def test_a_stored_rate_is_used_as_it_is_and_the_item_price_is_not_asked_again(monkeypatch):
	from foss_booking.rental import rates

	def boom(code):
		raise AssertionError("looked up again")

	monkeypatch.setattr(rates, "item_rate", boom)
	event = _Event(item="CRANE", item_doctype="Item", price=500, currency="UAH", rental_min_hours=1)
	priced = rates.price(event, 61, rate=7000, currency="EUR")
	assert (priced.source, priced.currency, priced.quote.billable_hours, priced.quote.net) == (
		"snapshot",
		"EUR",
		2,
		Decimal(14000),
	)


def _shop(monkeypatch, apps, shop_list="", booking_list=""):
	"""The settings the rate lookup reads, as a stub of Frappe."""
	import types

	from foss_booking.rental import rates

	docs = {
		"Webshop Settings": _Event(price_list=shop_list),
		"Booking Settings": _Event(rental_price_list=booking_list),
	}
	fake = types.SimpleNamespace(
		get_installed_apps=lambda: apps,
		get_cached_doc=lambda name: docs[name],
		db=types.SimpleNamespace(),
	)
	monkeypatch.setattr(rates, "frappe", fake)
	return rates, fake


def test_the_price_list_is_the_one_of_the_webshop_else_the_one_of_booking_settings(monkeypatch):
	rates, _ = _shop(monkeypatch, ["erpnext", "webshop"], shop_list="Web", booking_list="Own")
	assert rates.guest_price_list() == "Web"
	rates, _ = _shop(monkeypatch, ["erpnext", "webshop"], shop_list="", booking_list="Own")
	assert rates.guest_price_list() == "Own"  # the Webshop has no list of its own
	rates, _ = _shop(monkeypatch, ["erpnext"], shop_list="Web", booking_list="Own")
	assert rates.guest_price_list() == "Own"  # no Webshop: its settings are not read


def test_the_rate_comes_from_one_row_a_variant_falls_back_to_its_template_and_a_sale_item_only(monkeypatch):
	rates, fake = _shop(monkeypatch, ["erpnext"], booking_list="Own")
	item = {"disabled": 0, "is_sales_item": 1, "stock_uom": "Nos", "variant_of": "TEMPLATE"}
	fake.db.get_value = lambda doctype, name, fields, as_dict=False: _Event(item)
	fake.get_all = lambda *a, **k: []
	rows = {"TEMPLATE": _Event(rate=56000, uom="Hour", currency="UAH")}
	monkeypatch.setattr(rates, "_price_row", lambda code, price_list: rows.get(code))
	assert rates.item_rate("VARIANT") == (
		Decimal(56000),
		"UAH",
	)  # the template's row: rate and UOM of that row
	rows["VARIANT"] = _Event(rate=100, uom="Nos", currency="UAH")
	assert rates.item_rate("VARIANT") == (Decimal(100), "UAH")  # its own row wins, with its own UOM
	item["disabled"] = 1
	assert rates.item_rate("VARIANT") is None
	item.update(disabled=0, is_sales_item=0)
	assert rates.item_rate("VARIANT") is None


def test_a_failing_lookup_is_logged_and_the_price_field_is_used(monkeypatch):
	import types

	from foss_booking.rental import rates

	logged = []
	fake = types.SimpleNamespace(
		log_error=lambda **kw: logged.append(kw["title"]), get_traceback=lambda: "trace"
	)
	monkeypatch.setattr(rates, "frappe", fake)

	def broken(code):
		raise RuntimeError("pricing rule failed")

	monkeypatch.setattr(rates, "item_rate", broken)
	event = _Event(item="CRANE", item_doctype="Item", price=500, currency="UAH", rental_min_hours=1)
	priced = rates.price(event, 60)
	assert (priced.source, priced.quote.net, len(logged)) == ("event", Decimal(500), 1)


def test_the_notice_and_the_snapshot_use_what_the_booking_stored():
	from foss_booking.rental import rates

	event = _Event(item="CRANE", item_doctype="Item", price=500, currency="UAH", rental_min_hours=1)
	booking = _Event(rental_billable_hours=3, rate_snapshot=7000, duration_minutes=150, currency="EUR")
	stored = rates.stored_price(booking, event)
	assert (stored.source, stored.currency, stored.quote.net) == ("snapshot", "EUR", Decimal(21000))
	assert (
		rates.stored_price(_Event(rental_billable_hours=0, rate_snapshot=0, duration_minutes=150), event)
		is None
	)
	assert rates.stored_price(_Event(duration_minutes=150), event) is None  # an old booking: no total
	quote = pricing.quote(150, 7000, 1)
	from test_booking_logic import values as booking_values

	row = booking_values(price=quote.net, currency="UAH", rental=quote)[1]
	assert (row["price_snapshot"], row["rate_snapshot"], row["rental_billable_hours"]) == (21000, 7000, 3)
	plain = booking_values()[1]
	assert (plain["rate_snapshot"], plain["rental_billable_hours"]) == (0, 0)


def test_install_and_migrate_store_the_type_of_the_price_list_link():
	import frappe

	from foss_booking import install

	install.ensure_price_list_type()
	assert frappe.db.get_single_value("Booking Settings", "rental_price_list_doctype") == "Price List"
	assert "ensure_price_list_type()" in Path(install.__file__).read_text().split("def after_migrate")[1]
