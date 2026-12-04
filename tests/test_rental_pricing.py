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
