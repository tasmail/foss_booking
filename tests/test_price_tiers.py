"""FB-5 price tiers (no site): the pure pricing rule of `rental/pricing.py`, the price rows of `rental/rates.py`, the tiers
block and the breakdown of `shop_logic.py`, the quote and the cart line of `shop.py` and `orders.py` on a stub of
Frappe, the demo plan and the amounts to the cent from the quote to the order line. The real ERPNext (the line's
pricing rules, the Sales Order made from the request) is the combined run on a site."""

import importlib
import os
import random
import sys
from datetime import datetime, timedelta
from decimal import Decimal as D
from types import ModuleType, SimpleNamespace
from zoneinfo import ZoneInfo

import erpnext_fake as erp
import pytest
from engine.conftest import needs_tzdata
from strings import PACKAGE
from test_shop import CONFIG, MONEY, TAG, WORDS, inner, translator

from foss_booking import demo, orders_logic
from foss_booking import shop_logic as rules
from foss_booking.engine import rental
from foss_booking.rental import pricing, rates
from foss_booking.rental.pricing import PricingError

SIZES = {"hour": 1, "day": 24, "week": 168, "month": 720}
FULL = {"hour": D(100), "day": D(800), "week": D(4000), "month": D(12000)}
KYIV = ZoneInfo("Europe/Kyiv")


def reference(hours, prices):
	"""The cheapest cover of at least `hours` by whole units, by dynamic programming: what the rule must never beat."""
	costs = [D(0)] + [None] * (hours + 720)
	for covered in range(1, hours + 721):
		options = [
			costs[covered - SIZES[unit]] + price
			for unit, price in prices.items()
			if covered >= SIZES[unit] and costs[covered - SIZES[unit]] is not None
		]
		costs[covered] = min(options) if options else None
	return min(cost for cost in costs[hours:] if cost is not None)


# --- the rule ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
	"hours,total,parts",
	[
		(1, 100, (("hour", 1),)),
		(7, 700, (("hour", 7),)),
		(8, 800, (("day", 1),)),  # a day costs the same as 8 hours: the whole unit (fewer parts) on a tie
		(9, 800, (("day", 1),)),  # a partial day is billed as the cheaper of its hours and one whole day
		(24, 800, (("day", 1),)),
		(25, 900, (("day", 1), ("hour", 1))),
		(26, 1000, (("day", 1), ("hour", 2))),
		(31, 1500, (("day", 1), ("hour", 7))),
		(32, 1600, (("day", 2),)),
		(48, 1600, (("day", 2),)),
		(72, 2400, (("day", 3),)),
		(100, 3600, (("day", 4), ("hour", 4))),  # four days and four hours cost less than the week
		(140, 4000, (("week", 1),)),  # 5 days 20 h = 4800 against the week
		(168, 4000, (("week", 1),)),
		(169, 4100, (("week", 1), ("hour", 1))),
		(192, 4800, (("week", 1), ("day", 1))),
		(195, 5100, (("week", 1), ("day", 1), ("hour", 3))),
		(219, 5900, (("week", 1), ("day", 2), ("hour", 3))),
		(720, 12000, (("month", 1),)),
		(721, 12100, (("month", 1), ("hour", 1))),
		(744, 12800, (("month", 1), ("day", 1))),  # the longest rental: 31 days
		(600, 12000, (("month", 1),)),  # 3 weeks + 4 days = 15600: one whole month is cheaper
		(1440, 24000, (("month", 2),)),
	],
)
def test_the_total_is_the_cheapest_combination_of_whole_units_counted_from_the_start(hours, total, parts):
	result = pricing.tier_quote(hours, FULL)
	assert (result.total, result.parts) == (D(total), parts)
	assert result.hours == hours and result.hourly == 100
	assert result.total == reference(hours, FULL)  # no cheaper cover by units exists


def test_a_missing_tier_is_skipped_and_its_hours_go_to_the_smaller_units():
	no_week = {"hour": D(100), "day": D(800), "month": D(12000)}
	assert pricing.tier_quote(168, no_week).parts == (("day", 7),)
	assert pricing.tier_quote(168, no_week).total == 5600
	only_week = {"hour": D(100), "week": D(4000)}
	assert (pricing.tier_quote(200, only_week).total, pricing.tier_quote(200, only_week).parts) == (
		D(4000) + D(3200),
		(("week", 1), ("hour", 32)),
	)
	only_month = pricing.tier_quote(744, {"hour": D(100), "month": D(12000)})
	assert (only_month.total, only_month.parts) == (D(12000) + D(2400), (("month", 1), ("hour", 24)))
	assert pricing.tier_quote(50, {"hour": D(100), "month": D(12000)}).parts == (("hour", 50),)


def test_a_tier_that_is_not_cheaper_is_not_used_and_the_total_never_exceeds_hours_times_rate():
	dear = {"hour": D(10), "day": D(5000), "week": D(90000), "month": D(900000)}
	for hours in (1, 24, 168, 720, 744):
		result = pricing.tier_quote(hours, dear)
		assert result.parts == (("hour", hours),) and result.total == 10 * hours and not result.cheaper
	assert pricing.tier_quote(24, FULL).cheaper and pricing.tier_quote(2, FULL).cheaper is False


def test_the_rule_agrees_with_the_cheapest_cover_on_many_price_lists():
	random.seed(5)
	for _ in range(60):
		hour = random.randint(1, 50)
		prices = {"hour": D(hour)}
		for unit, size in (("day", 24), ("week", 168), ("month", 720)):
			if random.random() < 0.8:
				prices[unit] = D(random.randint(1, size * hour * 2))
		for hours in random.sample(range(1, 800), 6):
			result = pricing.tier_quote(hours, prices)
			assert result.total <= hour * hours
			assert result.total == reference(hours, prices), (prices, hours)
			assert (
				sum(count * (SIZES[unit]) for unit, count in result.parts) >= hours
			)  # the parts cover the hours
			assert sum(count * prices[unit] for unit, count in result.parts) == result.total


def test_with_only_the_hourly_rate_the_total_is_exactly_hours_times_rate():
	for hours in (1, 2, 23, 24, 168, 720, 744, 10**6):
		for rate in ("0", "0.01", "3.125", "7000", "999999.99"):
			result = pricing.tier_quote(hours, {"hour": rate})
			assert result.total == D(rate) * hours and result.parts == (("hour", hours),)
			assert result.cheaper is False


@pytest.mark.parametrize("minutes", [1, 59, 60, 61, 90, 150, 24 * 60, 24 * 60 + 1, 7 * 24 * 60, 744 * 60])
@pytest.mark.parametrize("minimum", [1, 2, 8])
def test_hourly_only_prices_equal_the_old_quote_to_the_last_digit(minutes, minimum):
	old = pricing.quote(minutes, "7000.5", minimum)
	new = pricing.tier_quote(old.billable_hours, {"hour": "7000.5"})
	assert new.total == old.net and str(new.total) == str(old.net)


def test_the_minimum_hours_come_first_the_tiers_price_the_billable_hours():
	billable = pricing.billable_hours(30, 8)  # half an hour with a minimum of 8 hours
	assert (
		billable == 8 and pricing.tier_quote(billable, FULL).total == 800
	)  # the day price, not 8 x 100 either way
	assert pricing.tier_quote(pricing.billable_hours(30, 1), FULL).total == 100


@needs_tzdata
def test_a_day_is_24_hours_of_elapsed_time_whatever_the_clocks_did():
	def minutes(start, end):
		return rental.check_interval(KYIV, start, end, 1, 744, 60).minutes

	spring = minutes(datetime(2027, 3, 27, 12), datetime(2027, 3, 28, 12))  # the clocks go forward at 03:00
	autumn = minutes(datetime(2027, 10, 30, 12), datetime(2027, 10, 31, 12))  # and back
	plain = minutes(datetime(2027, 6, 1, 12), datetime(2027, 6, 2, 12))
	assert (spring, autumn, plain) == (23 * 60, 25 * 60, 24 * 60)
	totals = [pricing.tier_quote(pricing.hours_of(m), FULL) for m in (spring, autumn, plain)]
	assert [(t.total, t.parts) for t in totals] == [
		(D(800), (("day", 1),)),  # 23 hours: a started day, cheaper than 23 hours
		(D(900), (("day", 1), ("hour", 1))),  # 25 hours: the day and one hour
		(D(800), (("day", 1),)),
	]


def test_large_spans_stay_exact_integers_and_decimals():
	result = pricing.tier_quote(720 * 12 + 168 * 2 + 24 * 2 + 5, FULL)
	assert result.parts == (("month", 12), ("week", 2), ("day", 2), ("hour", 5))
	assert result.total == 12 * 12000 + 2 * 4000 + 2 * 800 + 500
	huge = pricing.tier_quote(10**9, {"hour": "1", "month": "600"})
	assert huge.total == D(600) * (10**9 // 720) + min(D(600), D(10**9 % 720)) and huge.cheaper


@pytest.mark.parametrize("hours", [0, -1, 1.5, True, None, "8"])
def test_bad_hours_are_refused(hours):
	with pytest.raises(PricingError):
		pricing.tier_quote(hours, FULL)


@pytest.mark.parametrize(
	"prices",
	[{}, {"day": 800}, {"hour": "x"}, {"hour": -1}, {"hour": 100, "day": "abc"}, {"hour": 100, "week": -5}],
)
def test_bad_rates_are_refused(prices):
	with pytest.raises(PricingError):
		pricing.tier_quote(24, prices)


def test_a_tier_of_zero_is_not_a_price_and_an_unknown_unit_is_ignored():
	result = pricing.tier_quote(24, {"hour": 100, "day": 0, "week": "0", "year": 1})
	assert result.total == 2400 and result.parts == (("hour", 24),)


# --- the line: the effective rate and the amount to the cent ----------------------------------------------------------


def line_amount(hours, rate, places):
	"""The amount of a line as ERPNext makes it: `hours x rate` rounded half up to the currency's `places`."""
	return (rate * hours).quantize(D(1).scaleb(-places), rounding="ROUND_HALF_UP")


@pytest.mark.parametrize("places", [2, 3, 4, 6])
def test_the_effective_rate_is_the_total_per_hour_rounded_to_the_places_of_the_rate_field(places):
	rate = pricing.effective_rate(D(800), 24, places)
	assert (
		rate == (D(800) / 24).quantize(D(1).scaleb(-places), rounding="ROUND_HALF_UP") and len(str(rate)) > 2
	)
	assert pricing.effective_rate(D(225), 168, 2) == D("1.34")  # 1.3392857...
	assert pricing.effective_rate(D("2.5"), 4, 2) == D("0.63")  # 0.625: half up, never to even


def test_the_deviation_from_the_tier_total_is_at_most_hours_times_half_the_last_decimal():
	"""The one rounding of a tier price: the line has a quantity (the hours) and a rate of the field's precision."""
	random.seed(11)
	worst = {}
	for places in (2, 3, 6):
		for _ in range(400):
			prices = {"hour": D(random.randint(1, 20000)) / 100}
			for unit, size in (("day", 24), ("week", 168), ("month", 720)):
				prices[unit] = (D(random.randint(10, 100)) / 100 * size * prices["hour"]).quantize(D("0.01"))
			hours = random.randint(1, 744)
			total = pricing.tier_quote(hours, prices).total
			rate = pricing.effective_rate(total, hours, places)
			deviation = abs(line_amount(hours, rate, 2) - total.quantize(D("0.01")))
			bound = D(hours) * D(1).scaleb(-places) / 2 + D("0.005")  # the half cent of the final rounding
			assert deviation <= bound, (places, hours, total, rate)
			worst[places] = max(worst.get(places, D(0)), deviation)
	assert worst[2] > D("0.5")  # at the default precision a month is off by whole units of money
	assert worst[6] <= D("0.01")  # a rate with six decimals puts every rental of up to 744 h within a cent


def test_with_six_decimals_the_line_amount_is_the_tier_total_to_the_cent_for_every_period():
	for hours in range(1, 745):
		total = pricing.tier_quote(hours, FULL).total
		rate = pricing.effective_rate(total, hours, 6)
		assert line_amount(hours, rate, 2) == total, hours


def test_the_demo_prices_are_exact_for_whole_units_and_the_deviation_of_a_mix_is_shown():
	crane = demo.rental_plan("en")["cranes"][0]
	prices = {"hour": D(crane["rate"]), **{unit: D(rate) for unit, rate in crane["tiers"].items()}}
	for hours in (24, 168, 720):
		total = pricing.tier_quote(hours, prices).total
		assert line_amount(hours, pricing.effective_rate(total, hours, 2), 2) - total <= D("0.12") * 3
	mixed = pricing.tier_quote(219, prices)
	rate = pricing.effective_rate(mixed.total, 219, 2)
	assert abs(line_amount(219, rate, 2) - mixed.total) <= D("1.10")


# --- the price rows of an Item ---------------------------------------------------------------------------------------


class Row(dict):
	__getattr__ = dict.get


def price_row(rate, uom, currency="UAH"):
	return Row(rate=rate, uom=uom, currency=currency)


TABLE = {"Година": 1, "День": 24, "Тиждень": 168, "Місяць": 720}


def test_a_unit_is_told_by_its_hours_not_by_its_name():
	hours = pricing.unit_hours
	assert hours("День", "Година", TABLE) == 24 and hours("Тиждень", "Година", TABLE) == 168
	assert hours("Година", "Година", TABLE) == 1 and hours(None, "Година", TABLE) == 1
	assert hours("Hour", "Nos", {}) == 1  # the Hour of ERPNext is always one hour
	assert hours("Day", "Hour", {"Day": 24, "Hour": 1}) == 24
	assert hours("Nos", "Nos", {"Hour": D("0.125")}) == 8  # a Nos is hired for 8 hours
	assert hours("Box", "Nos", {"Box": 4, "Hour": 1}) == 4
	assert hours("Box", "Nos", {}) is None  # the table does not know it
	assert (
		hours("Day", "Hour", {"Day": 24 * 3600, "Hour": 3600}) == 24
	)  # stock unit seconds: only the ratio counts


def test_a_price_in_the_stock_hour_on_an_item_counted_in_an_earlier_language_unit_is_still_hourly():
	# the name shortcut `== "Hour"` of `unit_hours` and `hourly_rate`: old Items hold "Година" as the stock unit
	table = {"Година": 1, "Hour": 1, "День": 24}
	assert (
		pricing.unit_hours("Hour", "Година", table) == 1 and pricing.unit_hours("День", "Година", table) == 24
	)
	assert pricing.hourly_rate(900, "Hour", "Година", table) == 900
	assert pricing.hourly_rate(900, "Година", "Година", table) == 900
	base, tiers = pricing.split_rows([price_row(800, "День"), price_row(900, "Hour")], "Година", table)
	assert base.uom == "Hour" and tiers["day"].uom == "День"


def test_the_rows_are_told_apart_the_same_with_the_stock_hour_and_with_a_unit_in_the_site_language():
	# new demo data: the stock "Hour" with the unit names of the language; old demo data: "Година" as the stock unit
	for hour in ("Hour", "Година"):
		table = {hour: 1, "День": 24, "Тиждень": 168, "Місяць": 720}
		rows = [
			price_row(900, hour),
			price_row(800, "День"),
			price_row(4000, "Тиждень"),
			price_row(12000, "Місяць"),
		]
		base, tiers = pricing.split_rows(rows, hour, table)
		assert base.uom == hour and {unit: row.uom for unit, row in tiers.items()} == {
			"day": "День",
			"week": "Тиждень",
			"month": "Місяць",
		}
		assert pricing.hourly_rate(900, hour, hour, table) == 900


def test_the_hourly_row_is_the_first_that_is_not_a_tier_and_the_tiers_are_the_first_rows_of_each_unit():
	week2, week1 = price_row(3900, "Тиждень"), price_row(4000, "Тиждень")
	rows = [price_row(900, "Година"), week2, price_row(800, "День"), week1, price_row(12000, "Місяць")]
	base, tiers = pricing.split_rows(rows, "Година", TABLE)
	assert base.rate == 900 and tiers["week"] is week2 and set(tiers) == {"week", "day", "month"}
	# the newest row of the list is a tier: it is not the hourly price
	base, tiers = pricing.split_rows([price_row(800, "День"), price_row(100, "Година")], "Година", TABLE)
	assert base.rate == 100 and set(tiers) == {"day"}
	# one row, any UOM: it is the hourly price as before, whatever its UOM
	for uom in ("Година", "Box", "Nos", "День"):
		only = price_row(50, uom)
		assert pricing.split_rows([only], "Година", {**TABLE, "Box": 4, "Nos": 5}) == (only, {})
	assert pricing.split_rows([], "Година", TABLE) == (None, {})


def fake_site(monkeypatch, rows, table, stock="Година", apps=("erpnext",), variant_of=None):
	"""`frappe` as `item_rates` reads it: the Item, its UOM table, the price rows by Item code."""
	fake = SimpleNamespace(
		get_installed_apps=lambda: list(apps),
		get_cached_doc=lambda name: Row(price_list="Web", rental_price_list="Web"),
		db=SimpleNamespace(
			get_value=lambda doctype, name, fields, as_dict=False: Row(
				disabled=0, is_sales_item=1, stock_uom=stock, variant_of=variant_of
			)
		),
		get_all=lambda *a, **k: [Row(uom=uom, conversion_factor=f) for uom, f in table.items()],
	)
	monkeypatch.setattr(rates, "frappe", fake)
	monkeypatch.setattr(rates, "_price_rows", lambda code, price_list: rows.get((code, price_list), []))
	return fake


def test_the_item_has_an_hourly_rate_and_a_price_for_each_tier_of_its_list(monkeypatch):
	rows = {
		("CRANE", "Web"): [
			price_row(800, "День"),
			price_row(100, "Година"),
			price_row(4000, "Тиждень"),
			price_row(12000, "Місяць"),
		]
	}
	fake_site(monkeypatch, rows, TABLE)
	found = rates.item_rates("CRANE")
	assert found == rates.ItemRates(
		"UAH", {"hour": D(100), "day": D(800), "week": D(4000), "month": D(12000)}
	)
	assert rates.item_rate("CRANE") == (D(100), "UAH")
	assert rates.item_rates("CRANE", "Other") is None  # another list has no row
	assert rates.tiered("CRANE", 24).total == 800 and rates.tiered("CRANE", 24, hour_rate=50).total == 800
	assert (
		rates.tiered("CRANE", 24, hour_rate=10).total == 240
	)  # the hourly rate of the line wins over the row


def test_a_row_in_another_currency_or_without_a_price_is_no_tier_and_an_item_without_tiers_has_none(
	monkeypatch,
):
	rows = {
		("CRANE", "Web"): [
			price_row(100, "Година"),
			price_row(800, "День", "USD"),
			price_row(0, "Тиждень"),
			price_row("x", "Місяць"),
		],
		("PLAIN", "Web"): [price_row(100, "Година")],
	}
	fake_site(monkeypatch, rows, TABLE)
	assert rates.item_rates("CRANE").rates == {"hour": D(100)}
	assert rates.tiered("CRANE", 24) is None and rates.tiered("PLAIN", 24) is None


def test_the_hourly_row_is_needed_for_the_tiers_and_the_variant_takes_the_template(monkeypatch):
	rows = {
		("CRANE", "Web"): [price_row(800, "День")],
		("TEMPLATE", "Web"): [price_row(100, "Година"), price_row(800, "День")],
	}
	fake_site(monkeypatch, rows, TABLE)
	# a single row is the hourly price as before (an Item with a day price only prices its hours by it)
	assert rates.item_rates("CRANE").rates == {"hour": D(800)}
	fake_site(monkeypatch, rows, TABLE, variant_of="TEMPLATE")
	assert rates.item_rates("VARIANT").rates == {"hour": D(100), "day": D(800)}


def test_nothing_changes_for_an_item_with_one_price_row_in_any_unit(monkeypatch):
	fake_site(
		monkeypatch,
		{("CRANE", "Web"): [price_row(56000, "Nos")], ("BOX", "Web"): [price_row(2000, "Box")]},
		{"Nos": 1, "Hour": D("0.125"), "Box": 4},
		stock="Nos",
	)
	assert rates.item_rates("CRANE").rates == {"hour": D(7000)}
	assert rates.item_rates("BOX").rates == {
		"hour": pricing.hourly_rate("2000", "Box", "Nos", {"Box": 4, "Hour": D("0.125")})
	}
	assert rates.tiered("CRANE", 100) is None


class Event(SimpleNamespace):
	def get(self, name, default=None):
		return getattr(self, name, default)


def event(**values):
	return Event(**{"item": "CRANE", "price": 50, "currency": "EUR", "rental_min_hours": 1, **values})


def test_the_price_of_a_period_follows_the_tiers_and_the_booking_snapshot_keeps_the_effective_rate(
	monkeypatch,
):
	rows = {("CRANE", "Web"): [price_row(100, "Година"), price_row(800, "День"), price_row(4000, "Тиждень")]}
	fake_site(monkeypatch, rows, TABLE)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	priced = rates.price(event(), 168 * 60)
	assert (priced.source, priced.currency, priced.quote.billable_hours) == ("item", "UAH", 168)
	assert priced.quote.rate == D("23.809524") and priced.quote.net == D(
		"4000.000032"
	)  # hours x the rate of 6 places
	assert priced.quote.net.quantize(D("0.01")) == D("4000.00")
	snapshot = rates.price(event(), 168 * 60, rate=priced.quote.rate, currency="UAH")
	assert (
		snapshot.quote.net == priced.quote.net and snapshot.source == "snapshot"
	)  # the notice repeats the request


def test_an_hourly_only_item_and_an_offer_price_are_priced_exactly_as_before(monkeypatch):
	fake_site(monkeypatch, {("CRANE", "Web"): [price_row(7000, "Година")]}, TABLE)
	monkeypatch.setattr(
		rates, "field_places", lambda field, currency=None: 1 / 0
	)  # never asked without tiers
	for minutes in (60, 90, 150, 24 * 60, 7 * 24 * 60):
		priced = rates.price(event(rental_min_hours=2), minutes)
		old = pricing.quote(minutes, 7000, 2)
		assert (priced.quote, priced.currency, priced.source) == (old, "UAH", "item")
	bare = rates.price(SimpleNamespace(item=None, price=200, currency="EUR", rental_min_hours=1), 24 * 60)
	assert (bare.source, bare.quote.net) == ("event", 4800)  # the price field has no tiers


def test_a_failing_tier_lookup_is_logged_and_the_price_field_is_used(monkeypatch):
	logged = []
	fake = fake_site(monkeypatch, {("CRANE", "Web"): [price_row(100, "Година")]}, TABLE)
	fake.log_error = lambda **kw: logged.append(kw["title"])
	fake.get_traceback = lambda: "trace"
	monkeypatch.setattr(rates, "tiered", lambda *a, **k: 1 / 0)
	priced = rates.price(event(), 120)
	assert (priced.source, priced.quote.net, len(logged)) == ("event", 100, 1)


def test_the_rate_places_are_those_of_the_rate_field_of_a_quotation_line(monkeypatch):
	seen = []
	meta = ModuleType("frappe.model.meta")
	meta.get_field_precision = lambda df, doc, currency: seen.append((df, doc, currency)) or 2
	monkeypatch.setitem(sys.modules, "frappe.model.meta", meta)
	monkeypatch.setattr(
		rates,
		"frappe",
		SimpleNamespace(get_meta=lambda doctype: SimpleNamespace(get_field=lambda name: (doctype, name))),
	)
	assert rates.field_places("rate", "UAH") == 2 and seen == [(("Quotation Item", "rate"), None, "UAH")]


# --- the tiers block and the breakdown --------------------------------------------------------------------------------


CARDS = {
	"en": (("Per 1 day", "$75.00"), ("Per 1 week", "$225.00"), ("Per 1 month", "$675.00")),
	"uk": (("За 1 день", "3 500,00 ₴"), ("За 1 тиждень", "21 000,00 ₴")),
	"ru": (("За 1 день", "3 500,00 ₽"),),
}


def test_the_tiers_block_is_a_row_of_cards_only_for_the_prices_that_exist():
	assert rules.price_tiers_html() == "" and rules.price_tiers_html([]) == ""
	html = rules.price_tiers_html(CARDS["en"])
	assert html.count('class="fb-tier"') == 3 and html.count("data-fb-tiers") == 1
	assert html.index("Per 1 day") < html.index("Per 1 week") < html.index("Per 1 month")
	assert rules.price_tiers_html(CARDS["ru"]).count('class="fb-tier"') == 1


def test_the_tier_names_are_in_the_language_of_the_page():
	assert rules.tier_words(translator("en")) == {
		"day": "Per 1 day",
		"week": "Per 1 week",
		"month": "Per 1 month",
	}
	assert rules.tier_words(translator("uk"))["week"] == "За 1 тиждень"
	assert rules.tier_words(translator("ru"))["month"] == "За 1 месяц"


def test_the_golden_tiers_block_of_every_language():
	golden = PACKAGE.parent / "tests" / "golden" / "picker"
	for language, cards in CARDS.items():
		path = golden / f"tiers.{language}.html"
		html = rules.price_tiers_html(cards)
		if os.environ.get("UPDATE_GOLDEN"):
			path.write_text(html.replace("><", ">\n<") + "\n", encoding="utf-8")
		assert html.replace("><", ">\n<") + "\n" == path.read_text(encoding="utf-8"), language


def test_the_tiers_stand_in_front_of_the_picker_outside_its_root_and_the_contract_of_qa_verify_holds():
	for language in ("en", "uk", "ru"):
		words = rules.picker_words(translator(language), language, 8, 744, "Kyiv")
		html = rules.picker_html("CRANE-25", {**CONFIG, "lang": language}, words, CARDS["en"])
		assert html.index("data-fb-tiers") < html.index("data-fb-rental-picker")
		root = inner(html, "data-fb-rental-picker")
		quote = inner(root, "data-fb-quote")
		assert quote == "" and "data-fb-tiers" not in root
		assert not MONEY.search(
			TAG.sub(" ", root.replace(quote, "", 1))
		)  # no money in the picker but its quote
		assert MONEY.search(TAG.sub(" ", html))  # the cards do show money, in front of the picker
		assert (
			html.count("data-fb-rental-picker") == 1 and "product-price" not in html
		)  # the shop's price once
		assert html.count("<script") == 1
	assert rules.picker_html("CRANE-25", CONFIG, WORDS) == rules.picker_html("CRANE-25", CONFIG, WORDS, ())


def test_every_value_of_a_card_is_escaped():
	html = rules.price_tiers_html((('<b>"x"', "<script>alert(1)</script>"),))
	assert (
		"<script>" not in html and "<b>" not in html and "&lt;script&gt;" in html and "&quot;x&quot;" in html
	)


def test_the_breakdown_names_the_units_in_the_language_of_the_page():
	parts = (("month", 1), ("week", 2), ("day", 1), ("hour", 3))
	assert rules.breakdown_text(parts, "en") == "1 month + 2 weeks + 1 day + 3 h"
	assert rules.breakdown_text(parts, "uk") == "1 міс + 2 тиж + 1 дн + 3 год"
	assert rules.breakdown_text(parts, "ru") == "1 мес + 2 нед + 1 дн + 3 ч"
	assert rules.breakdown_text((("week", 1), ("day", 2), ("hour", 3)), "en") == "1 week + 2 days + 3 h"
	assert rules.breakdown_text((("day", 1),), "de") == "1 day"  # an unknown language reads English


def test_the_shop_rate_applies_margin_and_discount_as_the_cart_line_does():
	assert rules.shop_rate(100, 0, None, 0, 0) == 100
	assert rules.shop_rate(100, 10, "Percentage", 0, 0) == pytest.approx(110)
	assert rules.shop_rate(100, 10, "Amount", 0, 0) == 110
	assert rules.shop_rate(100, 0, None, 20, 5) == pytest.approx(80)  # a percentage, else an amount
	assert rules.shop_rate(100, 0, None, 0, 5) == 95
	assert rules.shop_rate(100, 10, "Percentage", 10, 0) == pytest.approx(99)


def test_a_line_priced_by_the_list_may_get_the_tier_rate_and_a_manual_or_quoted_one_never():
	assert orders_logic.list_priced(None, None, None) and orders_logic.list_priced(0, 0, None)
	assert orders_logic.list_priced(100.0, 100, None)  # the list rate itself
	assert not orders_logic.list_priced(90, 100, None)  # a rate typed by hand
	assert not orders_logic.list_priced(
		90, 100, None, ruled_rate=None
	)  # no rule on the line: the seller's price
	assert orders_logic.list_priced(
		90, 100, None, ruled_rate=90.004, places=2
	)  # made by a pricing rule of the line
	assert not orders_logic.list_priced(
		90, 100, None, ruled_rate=90.006, places=2
	)  # more than a rounding away
	assert not orders_logic.list_priced(90, 100, "SAL-QTN-2026-00001-1", ruled_rate=90)
	assert not orders_logic.list_priced(100, 100, "SAL-QTN-2026-00001-1")  # taken over from a quotation line
	assert not orders_logic.list_priced(None, None, "row")


def test_a_line_names_a_pricing_rule_when_erpnext_has_kept_one():
	assert orders_logic.has_rules('["PRLE-0001"]') and orders_logic.has_rules("PRLE-0001,PRLE-0002")
	assert not any(orders_logic.has_rules(value) for value in (None, "", "[]", " [ ] "))


# --- the quote, the cart line and the order on a stub of Frappe ---------------------------------------------------------


def flt(value, precision=None):
	value = float(value or 0)
	return round(value, precision) if precision is not None else value


@pytest.fixture
def site(monkeypatch, frappe):
	"""`foss_booking.shop` and `.orders` imported on the stub of Frappe (its utils faked), as a site would run them."""
	before = set(sys.modules)
	utils = ModuleType("frappe.utils")
	utils.flt = flt
	utils.fmt_money = lambda amount, currency=None: f"{float(amount):.2f} {currency}"
	utils.nowdate = lambda: "2026-12-06"
	for name in (
		"add_days",
		"formatdate",
		"strip_html",
		"format_datetime",
		"get_datetime",
		"get_system_timezone",
	):
		setattr(utils, name, lambda *a, **k: None)
	utils.getdate = lambda value=None: value
	password = ModuleType("frappe.utils.password")
	password.get_decrypted_password = lambda *a, **k: None
	monkeypatch.setitem(sys.modules, "frappe.utils", utils)
	monkeypatch.setitem(sys.modules, "frappe.utils.password", password)
	for name in [n for n in sys.modules if n.startswith(("foss_booking.shop", "foss_booking.orders"))]:
		monkeypatch.delitem(sys.modules, name)
	shop = importlib.import_module("foss_booking.shop")
	orders = importlib.import_module("foss_booking.orders")
	frappe.session.user = "Guest"
	monkeypatch.setattr(frappe, "get_cached_value", lambda doctype, name, field: "UAH", raising=False)
	monkeypatch.setattr(
		shop,
		"frappe",
		SimpleNamespace(
			session=frappe.session,
			local=frappe.local,
			get_cached_doc=lambda name: SimpleNamespace(
				show_price=1,
				hide_price_for_guest=0,
				price_list="Web",
				company="Co",
				default_customer_group="All",
			),
			db=SimpleNamespace(get_value=lambda doctype, name, field: "UAH"),
			get_cached_value=lambda doctype, name, field: "UAH",
			log_error=lambda **kw: None,
			get_traceback=lambda: "trace",
		),
	)
	cart = SimpleNamespace(get_party=lambda: None, _set_price_list=lambda shop, quotation: "Web")
	monkeypatch.setattr(shop, "_webshop_cart", lambda: cart)
	yield SimpleNamespace(shop=shop, orders=orders, frappe=frappe, cart=cart)
	for name in set(sys.modules) - before:
		if name.startswith("foss_booking."):
			del sys.modules[name]
	package = importlib.import_module("foss_booking")
	for name in ("shop", "orders"):
		vars(package).pop(name, None)


def item_details(site, monkeypatch, price_list_rate, **rule):
	module = ModuleType("erpnext.stock.get_item_details")
	module.get_item_details = lambda args: {"price_list_rate": price_list_rate, **rule}
	utils = ModuleType("erpnext.setup.utils")
	utils.get_exchange_rate = lambda source, target, date=None, args=None: 1 if source == target else 0
	for name in ("erpnext", "erpnext.stock", "erpnext.setup"):
		monkeypatch.setitem(sys.modules, name, ModuleType(name))
	monkeypatch.setitem(sys.modules, "erpnext.stock.get_item_details", module)
	monkeypatch.setitem(sys.modules, "erpnext.setup.utils", utils)


EXCHANGE = {("EUR", "UAH"): 40.0, ("USD", "EUR"): 0.5}


def erpnext_currencies(site, monkeypatch, raw, list_currency, company_currency, exchange=None):
	"""ERPNext's currency handling on the faked pieces, as it is written in `get_item_details` (`validate_conversion_rate`
	looks the rate up when the rate given is 1 and the currency is not the company's; the list rate is `rate x plc rate /
	conversion rate`) and `Quotation.set_price_list_currency` (the cart's rates). Returns the rate of the cart line."""
	exchange = EXCHANGE if exchange is None else exchange

	def get_exchange_rate(source, target, date=None, args=None):
		return 1 if source == target else exchange.get((source, target), 0)

	def get_item_details(args):
		conversion = args["conversion_rate"]
		if conversion == 1 and args["currency"] != company_currency:
			conversion = get_exchange_rate(args["currency"], company_currency) or 1.0
		return {"price_list_rate": raw * args["plc_conversion_rate"] / conversion}

	utils = ModuleType("erpnext.setup.utils")
	utils.get_exchange_rate = get_exchange_rate
	item_details(site, monkeypatch, raw)
	monkeypatch.setitem(sys.modules, "erpnext.setup.utils", utils)
	sys.modules["erpnext.stock.get_item_details"].get_item_details = get_item_details
	site.shop.frappe.db.get_value = lambda doctype, name, field: list_currency
	site.shop.frappe.get_cached_value = lambda doctype, name, field: company_currency
	plc = 1.0 if list_currency == company_currency else get_exchange_rate(list_currency, company_currency)
	return raw * plc / (plc or 1)  # the cart: currency = price list currency, conversion rate = plc rate


@pytest.mark.parametrize(
	("list_currency", "company_currency", "raw"),
	[("EUR", "UAH", 12.5), ("UAH", "UAH", 12.5), ("USD", "EUR", 12.5), ("EUR", "EUR", 12.5)],
)
def test_the_quote_rate_is_the_cart_line_rate_in_every_currency_case(
	site, monkeypatch, list_currency, company_currency, raw
):
	cart_rate = erpnext_currencies(site, monkeypatch, raw, list_currency, company_currency)
	with_rows(monkeypatch)
	price = site.shop._shop_price("CRANE", 3)
	assert price[0] == pytest.approx(cart_rate) == pytest.approx(12.5)
	assert price[1] == list_currency and price[3] == pytest.approx(12.5)
	line = site.shop._billed_line("CRANE", 3, "en", *price)
	assert line.startswith(f"Billed: 3 h at 12.50 {list_currency} per hour = 37.50 {list_currency}")


def test_the_quote_gives_no_price_when_there_is_no_exchange_rate_for_the_list_currency(site, monkeypatch):
	erpnext_currencies(site, monkeypatch, 12.5, "EUR", "UAH", exchange={})
	assert site.shop._shop_price("CRANE", 3) is None


def with_rows(monkeypatch, hour=100, day=800, week=4000, month=12000):
	prices = {"hour": D(hour), "day": D(day), "week": D(week), "month": D(month)}
	prices = {unit: rate for unit, rate in prices.items() if rate}
	monkeypatch.setattr(
		rates, "item_rates", lambda code, price_list=None: rates.ItemRates("UAH", dict(prices))
	)
	return prices


def test_the_quote_line_names_the_units_and_the_total_of_the_cart_line(site, monkeypatch):
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	item_details(site, monkeypatch, 100)
	price = site.shop._shop_price("CRANE", 219)
	assert price[:4] == (100, "UAH", "Web", 100)
	line = site.shop._billed_line("CRANE", 219, "en", *price)
	assert line == "Billed: 1 week + 2 days + 3 h = 5900.00 UAH"
	uk = site.shop._billed_line("CRANE", 219, "uk", *price)
	assert uk == "Billed: 1 тиж + 2 дн + 3 год = 5900.00 UAH"


def test_a_period_with_no_cheaper_tier_keeps_the_old_hourly_line_word_for_word(site, monkeypatch):
	item_details(site, monkeypatch, 100)
	with_rows(monkeypatch)
	price = site.shop._shop_price("CRANE", 5)
	assert (
		site.shop._billed_line("CRANE", 5, "en", *price) == "Billed: 5 h at 100.00 UAH per hour = 500.00 UAH"
	)
	monkeypatch.setattr(
		rates, "item_rates", lambda code, price_list=None: rates.ItemRates("UAH", {"hour": D(100)})
	)
	price = site.shop._shop_price("CRANE", 100)
	assert site.shop._billed_line("CRANE", 100, "en", *price) == (
		"Billed: 100 h at 100.00 UAH per hour = 10000.00 UAH"
	)


def test_the_quote_takes_the_rules_of_the_shop_into_the_tier_rate_too(site, monkeypatch):
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	item_details(site, monkeypatch, 100, discount_percentage=10)
	price = site.shop._shop_price("CRANE", 24)
	assert price[0] == pytest.approx(90) and price[3] == 100
	assert (
		site.shop._billed_line("CRANE", 24, "en", *price) == "Billed: 1 day = 720.00 UAH"
	)  # 800 less 10 percent


def test_the_shop_shows_no_price_to_a_guest_when_it_hides_it_and_then_no_quote_line_and_no_cards(
	site, monkeypatch
):
	site.shop.frappe.get_cached_doc = lambda name: SimpleNamespace(
		show_price=1, hide_price_for_guest=1, price_list="Web", company="Co", default_customer_group="All"
	)
	item_details(site, monkeypatch, 100)
	assert site.shop._shop_price("CRANE", 24) is None and site.shop._tier_cards("CRANE") == ()
	site.shop.frappe.session.user = "buyer@example.com"
	assert site.shop._shop_price("CRANE", 24) is not None


def test_the_cards_are_the_tier_prices_of_the_visitors_list_in_the_shops_money_format(site, monkeypatch):
	with_rows(monkeypatch, week=0)
	monkeypatch.setattr(site.frappe, "_", lambda text, lang=None, context=None: "T:" + text, raising=False)
	site.shop._ = lambda text: "T:" + text
	assert site.shop._tier_cards("CRANE") == (
		("T:Per 1 day", "800.00 UAH"),
		("T:Per 1 month", "12000.00 UAH"),
	)
	monkeypatch.setattr(
		rates, "item_rates", lambda code, price_list=None: rates.ItemRates("UAH", {"hour": D(100)})
	)
	assert site.shop._tier_cards("CRANE") == ()  # no tier price: no cards, the page is as before
	monkeypatch.setattr(rates, "item_rates", lambda code, price_list=None: 1 / 0)
	assert site.shop._tier_cards("CRANE") == ()  # a failure never breaks the product page


def make_line(**values):
	return SimpleNamespace(
		item_code="CRANE",
		get=lambda name, default=None: values.get(name, default),
		**{"rate": None, "price_list_rate": None, "quotation_item": None, **values},
	)


def run_line(site, monkeypatch, hours, **values):
	"""`orders.tier_line` on a cart line; ERPNext then makes the amount as `flt(qty x rate, 2)`."""
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	row = make_line(**values)
	row.get = lambda name, default=None: getattr(row, name, default)
	doc = SimpleNamespace(
		get=lambda name, default=None: {"selling_price_list": "Web", "currency": "UAH"}.get(name, default)
	)
	site.orders.tier_line(doc, row, hours)
	return row


@pytest.mark.parametrize("hours", [9, 24, 25, 48, 100, 168, 195, 219, 336, 720, 744])
def test_quantity_times_rate_is_the_total_on_the_cart_line_in_the_quote_and_on_the_booking(
	site, monkeypatch, hours
):
	row = run_line(site, monkeypatch, hours)
	total = pricing.tier_quote(hours, FULL).total
	amount = flt(hours * row.rate, 2)  # ERPNext: the amount of a line
	assert (
		amount == float(total) and row.price_list_rate == row.rate
	)  # the list rate of the line is the tier rate
	item_details(site, monkeypatch, 100)
	price = site.shop._shop_price("CRANE", hours)
	assert site.shop._billed_line("CRANE", hours, "en", *price).endswith(f"= {amount:.2f} UAH")
	monkeypatch.setattr(rates, "item_rate", lambda code: (D(100), "UAH"))
	fake_site_event = SimpleNamespace(item="CRANE", price=1, currency="UAH", rental_min_hours=1)
	priced = rates.price(
		fake_site_event, hours * 60
	)  # what the Booking stores: rate_snapshot and the notice total
	assert float(priced.quote.net.quantize(D("0.01"))) == amount and priced.quote.billable_hours == hours


def test_at_the_default_precision_the_cart_line_is_off_by_the_stated_bound_and_the_quote_says_what_the_line_will(
	site, monkeypatch
):
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 2)
	item_details(site, monkeypatch, 100)
	row = make_line()
	row.get = lambda name, default=None: getattr(row, name, default)
	doc = SimpleNamespace(
		get=lambda name, default=None: {"selling_price_list": "Web", "currency": "UAH"}.get(name, default)
	)
	site.orders.tier_line(doc, row, 168)
	line_amount = flt(168 * row.rate, 2)
	assert row.rate == 23.81 and line_amount == 4000.08  # 4000 / 168 = 23.8095..., two decimals
	assert abs(line_amount - 4000) <= 168 * 0.005
	price = site.shop._shop_price("CRANE", 168)
	assert site.shop._billed_line("CRANE", 168, "en", *price) == "Billed: 1 week = 4000.08 UAH"


def test_a_line_that_the_tiers_do_not_cheapen_or_that_is_not_list_priced_is_left_to_erpnext(
	site, monkeypatch
):
	row = run_line(site, monkeypatch, 5)  # 5 hours: the hourly price
	assert (row.rate, row.price_list_rate) == (None, None)
	row = run_line(site, monkeypatch, 24, rate=90, price_list_rate=100)  # a rate typed by hand
	assert (row.rate, row.price_list_rate) == (90, 100)
	row = run_line(site, monkeypatch, 24, quotation_item="QTN-1-1")  # a line of an approved request
	assert (row.rate, row.price_list_rate) == (None, None)
	row = run_line(site, monkeypatch, 24, rate=100.0, price_list_rate=100)  # the list price itself: repriced
	assert row.rate == pytest.approx(33.333333, abs=1e-6)
	row = run_line(site, monkeypatch, 5, rate=33.333333, price_list_rate=33.333333)  # the period got shorter
	assert (row.rate, row.price_list_rate) == (None, None)


# --- a Pricing Rule on the cart line (F5): the transcription of Webshop and ERPNext is `tests/erpnext_fake.py` --------

RULES = {
	"10 percent": {"discount_percentage": 10},
	"5 per hour": {"discount_amount": 5},
	"20 percent margin": {"margin_type": "Percentage", "margin_rate_or_amount": 20},
	"margin and discount": {
		"margin_type": "Percentage",
		"margin_rate_or_amount": 20,
		"discount_percentage": 10,
	},
}


def cart_doc(**values):
	return SimpleNamespace(
		get=lambda name, default=None: {"selling_price_list": "Web", "currency": "UAH", **values}.get(
			name, default
		)
	)


def saved_line(site, monkeypatch, hours, rule, tiers=True, places=6):
	"""The cart line as `add_to_cart` makes it: Webshop clears and refetches it, `before_validate` of the app runs
	`tier_line`, ERPNext validates it. without `tiers` the app does not touch the line (the hourly price)."""
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: places)
	row = erp.line()
	row.get = erp.get(row)
	erp.webshop_cart_save(row, 100, rule, hours, places)
	doc = cart_doc()
	if tiers:
		site.orders.tier_line(doc, row, hours)
	erp.validate(row, 100, rule, hours, places)
	return row


@pytest.mark.parametrize("hours", [24, 168, 219, 744])
@pytest.mark.parametrize("name", list(RULES))
def test_a_pricing_rule_on_the_line_works_on_the_tier_rate_and_the_quote_says_what_the_line_holds(
	site, monkeypatch, name, hours
):
	rule = RULES[name]
	row = saved_line(site, monkeypatch, hours, rule)
	item_details(site, monkeypatch, 100, **erp.rule_details(100, rule))
	billed = site.shop._billed_line("CRANE", hours, "en", *site.shop._shop_price("CRANE", hours))
	quoted = float(billed.rsplit("= ", 1)[1].split()[0])
	assert row.amount == pytest.approx(quoted, abs=0.01)  # the quote and the line agree
	hourly = saved_line(site, monkeypatch, hours, rule, tiers=False)
	assert (
		row.amount < hourly.amount
	)  # the tier is cheaper than the rule on the hourly price: it was not dropped
	kept = (row.price_list_rate, row.rate, row.amount)
	site.orders.tier_line(cart_doc(), row, hours)  # the cart is saved again
	erp.validate(row, 100, rule, hours, 6)
	assert (row.price_list_rate, row.rate, row.amount) == kept  # and nothing is discounted twice


@pytest.mark.parametrize("name", list(RULES))
def test_a_ruled_line_of_a_period_the_tiers_do_not_cheapen_is_priced_as_before(site, monkeypatch, name):
	rule = RULES[name]
	row = saved_line(site, monkeypatch, 5, rule)
	plain = saved_line(site, monkeypatch, 5, rule, tiers=False)
	assert (row.price_list_rate, row.rate, row.amount) == (plain.price_list_rate, plain.rate, plain.amount)
	long = saved_line(
		site, monkeypatch, 219, rule
	)  # the period gets shorter: the tier rate of the line before goes
	site.orders.tier_line(cart_doc(), long, 5)
	erp.validate(long, 100, rule, 5, 6)
	assert (long.price_list_rate, long.rate, long.amount) == (plain.price_list_rate, plain.rate, plain.amount)


def test_the_rate_of_a_ruled_line_is_what_the_rule_makes_of_the_tier_rate_before_erpnext_validates(
	site, monkeypatch
):
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	row = erp.line()
	row.get = erp.get(row)
	erp.webshop_cart_save(row, 100, RULES["10 percent"], 219, 6)
	assert (row.price_list_rate, row.rate) == (100, 90)  # the hourly price with the rule: what the hook meets
	site.orders.tier_line(cart_doc(), row, 219)
	tier_rate = 5900 / 219
	assert row.price_list_rate == pytest.approx(tier_rate, abs=1e-6)
	assert row.rate == pytest.approx(tier_rate * 0.9, abs=1e-6)


def test_a_rate_the_seller_typed_stays_also_when_erpnext_has_made_it_a_margin_or_a_rule_is_on_the_line(
	site, monkeypatch
):
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	row = erp.line(price_list_rate=100, rate=180)  # typed above the list rate
	row.get = erp.get(row)
	erp.validate(row, 100, None, 24, 6)
	assert (row.margin_type, row.margin_rate_or_amount) == (
		"Amount",
		80,
	)  # ERPNext reads it as a margin of 80
	site.orders.tier_line(cart_doc(), row, 24)  # the document is saved again
	assert (row.rate, row.price_list_rate) == (180, 100)
	typed = erp.line(price_list_rate=100, rate=77, pricing_rules='["PRLE-0001"]', discount_percentage=10)
	typed.get = erp.get(typed)  # a rule is on the line but the seller typed another rate over it
	site.orders.tier_line(cart_doc(), typed, 24)
	assert (typed.rate, typed.price_list_rate) == (77, 100)


def test_a_document_in_another_currency_than_its_price_list_is_left_to_erpnext(site, monkeypatch):
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	row = erp.line()
	row.get = erp.get(row)
	site.orders.tier_line(
		cart_doc(currency="USD"), row, 24
	)  # the tier prices are in UAH, the list's currency
	assert (row.rate, row.price_list_rate) == (None, None)
	site.orders.tier_line(cart_doc(currency="UAH"), row, 24)
	assert row.rate == pytest.approx(33.333333, abs=1e-6)
	fresh = erp.line()
	fresh.get = erp.get(fresh)
	site.orders.tier_line(cart_doc(currency=None), fresh, 24)  # no currency yet: ERPNext sets it later
	assert fresh.rate == pytest.approx(33.333333, abs=1e-6)


# --- the hourly row stays the first of the list (F6) ----------------------------------------------------------------


class PriceTable:
	"""The Item Prices of one Item and list as the database holds them, and what Webshop's price block takes from them
	(`erpnext.utilities.product.get_price`: `frappe.get_all` with no order, so Item Price's `modified` ascending, the
	first row). `save` does what a save of the document does: the new `modified` (a string, as Frappe's `now()`), then
	the `on_update` hook of the app."""

	def __init__(self, monkeypatch, offer=True):
		self.rows, self.clock = [], datetime(2026, 12, 6, 10, 0, 0)
		fake = SimpleNamespace(
			db=SimpleNamespace(
				exists=lambda *a, **k: offer, get_value=lambda *a, **k: "Година", set_value=self.set_value
			),
			get_all=self.get_all,
			utils=SimpleNamespace(
				get_datetime=lambda value: (
					value if isinstance(value, datetime) else datetime.fromisoformat(value)
				)
			),
		)
		monkeypatch.setattr(rates, "frappe", fake)

	def get_all(self, doctype, filters=None, fields=None):
		if doctype == "UOM Conversion Detail":
			return [Row(uom=uom, conversion_factor=factor) for uom, factor in TABLE.items()]
		return [Row(row) for row in self.rows if row["name"] != filters["name"][1]]

	def set_value(self, doctype, name, field, value, update_modified=True):
		assert (doctype, field, update_modified) == (
			"Item Price",
			"modified",
			False,
		)  # no event, no new stamp
		next(row for row in self.rows if row["name"] == name)[field] = value

	def save(self, uom, rate):
		self.clock += timedelta(minutes=1)
		row = next((r for r in self.rows if r["uom"] == uom), None)
		if not row:
			row = {
				"name": f"ITEM-PRICE-{len(self.rows) + 1}",
				"item_code": "CRANE",
				"price_list": "Web",
				"uom": uom,
			}
			self.rows.append(row)
		row.update(rate=rate, modified=f"{self.clock:%Y-%m-%d %H:%M:%S.%f}")
		rates.hourly_first(Row(row, doctype="Item Price"))

	def price(self):
		"""The rate Webshop shows: the first row by `modified` ascending."""
		order = sorted(self.rows, key=lambda row: rates.frappe.utils.get_datetime(row["modified"]))
		return order[0]["rate"]


def test_editing_the_hourly_price_keeps_it_the_price_webshop_shows(monkeypatch):
	table = PriceTable(monkeypatch)
	for uom, rate in (("Година", 100), ("День", 800), ("Тиждень", 4000), ("Місяць", 12000)):
		table.save(uom, rate)
	assert table.price() == 100  # made in this order, as the demo does
	table.save("Година", 120)  # the owner edits the hourly price in the Desk
	assert table.price() == 120  # not the day price, which is now the row edited longest ago
	others = {row["uom"]: row["modified"] for row in table.rows if row["uom"] != "День"}
	table.save(
		"День", 900
	)  # a tier price is edited: the hourly row is still older than it, nothing else is written
	assert {row["uom"]: row["modified"] for row in table.rows if row["uom"] != "День"} == others
	table.save("Година", 130)
	table.save("Тиждень", 4100)
	assert table.price() == 130
	assert all(
		rates.frappe.utils.get_datetime(row["modified"])
		>= rates.frappe.utils.get_datetime(table.rows[0]["modified"])
		for row in table.rows
	)


def test_an_item_without_a_rental_offer_is_not_touched_by_the_hourly_price_hook(monkeypatch):
	table = PriceTable(monkeypatch, offer=False)
	for uom, rate in (("Година", 100), ("День", 800)):
		table.save(uom, rate)
	table.save("Година", 120)
	assert table.price() == 800  # ERPNext's own order stays for every other Item


def test_the_hook_of_the_hourly_price_is_registered_on_the_item_price():
	from foss_booking import hooks

	assert hooks.doc_events["Item Price"]["on_update"] == "foss_booking.rental.rates.hourly_first"
	assert callable(rates.hourly_first)


def test_an_item_without_tier_prices_is_not_touched_at_all(site, monkeypatch):
	monkeypatch.setattr(
		rates, "item_rates", lambda code, price_list=None: rates.ItemRates("UAH", {"hour": D(100)})
	)
	row = make_line(rate=100.0, price_list_rate=100)
	row.get = lambda name, default=None: getattr(row, name, default)
	doc = SimpleNamespace(get=lambda name, default=None: {"selling_price_list": "Web"}.get(name, default))
	site.orders.tier_line(doc, row, 24)
	assert (row.rate, row.price_list_rate) == (100.0, 100)
	site.orders.tier_line(SimpleNamespace(get=lambda *a, **k: None), row, 24)  # a document with no price list
	assert (row.rate, row.price_list_rate) == (100.0, 100)


def test_the_cart_and_the_desk_set_the_tier_rate_for_rental_lines_only_after_the_quantity():
	shop = (PACKAGE / "shop.py").read_text(encoding="utf-8")
	body = shop[shop.index("def before_validate") : shop.index("def before_save")]
	assert body.index("row.qty = 1, orders._quantity") < body.index("orders.tier_line(doc, row, row.qty)")
	assert 'offer.booking_mode == "Rental"' in body
	orders = (PACKAGE / "orders.py").read_text(encoding="utf-8")
	body = orders[orders.index("def before_validate") : orders.index("# --- before save, before submit")]
	assert body.index("row.qty = _quantity(offer, minutes)") < body.index("tier_line(doc, row, row.qty)")
	assert 'offer.booking_mode == "Rental"' in body


def test_the_quantity_stays_the_billable_hours_so_the_checks_of_the_orders_still_hold():
	orders = (PACKAGE / "orders.py").read_text(encoding="utf-8")
	assert "flt(row.qty) != _quantity(offer, minutes)" in orders  # the Update Items check is unchanged
	assert "row.qty = _quantity(offer, minutes)" in orders
	shop = (PACKAGE / "shop.py").read_text(encoding="utf-8")
	assert '"qty": booking.rental_billable_hours or 1' in shop


def test_the_quote_endpoint_adds_the_billed_line_of_the_tiers(site, monkeypatch):
	"""`shop.quote` end to end on the stub: the interval, the free unit and the language of the page."""
	with_rows(monkeypatch)
	monkeypatch.setattr(rates, "field_places", lambda field, currency=None: 6)
	item_details(site, monkeypatch, 100)
	offer = SimpleNamespace(name="O", booking_mode="Rental", rental_min_hours=2, resources=[1])
	shop = site.shop
	monkeypatch.setattr(shop, "rental_offer", lambda code: offer)
	start = datetime(2027, 3, 1, 9, tzinfo=KYIV)
	monkeypatch.setattr(shop, "_interval", lambda offer, params: (start, start))
	monkeypatch.setattr(
		shop.core, "rental_quote", lambda name, s, e: {"minutes": 195 * 60 - 20, "free": True}
	)
	pages = importlib.import_module("foss_booking.pages")
	service = SimpleNamespace(hit=lambda name: True, MSG_PICK="pick")
	monkeypatch.setitem(sys.modules, "foss_booking.pages.service", service)
	monkeypatch.setattr(pages, "service", service, raising=False)
	shop._ = lambda text, lang=None: text
	monkeypatch.setattr(shop, "_", lambda text, lang=None: text)
	site.frappe.local.lang = "en"
	answer = shop.quote("CRANE", "2027-03-01", "09:00", "2027-03-09", "12:00")
	assert answer["free"] is True
	assert answer["lines"][0].startswith("Rental time:")
	assert answer["lines"][1] == "Billed: 1 week + 1 day + 3 h = 5100.00 UAH"
	assert answer["lines"][2].startswith("A started hour is billed as a whole hour")
	site.frappe.local.lang = "uk"
	assert shop.quote("CRANE", "2027-03-01", "09:00", "2027-03-09", "12:00")["lines"][1] == (
		"Billed: 1 тиж + 1 дн + 3 год = 5100.00 UAH"
	)


# --- the demo, the stylesheet, the words -----------------------------------------------------------------------------


def test_every_crane_of_the_demo_has_a_day_a_week_and_a_month_price_that_each_cost_less_than_the_hours():
	for language in ("uk", "ru", "en"):
		plan = demo.rental_plan(language)
		units = plan["texts"]["tier_uoms"]
		assert set(units) == {"day", "week", "month"} and len({*units.values(), plan["texts"]["uom"]}) == 4
		for crane in plan["cranes"]:
			tiers = crane["tiers"]
			assert set(tiers) == {"day", "week", "month"}
			assert all(tiers[unit] < crane["rate"] * demo.TIER_HOURS[unit] for unit in tiers)
			assert tiers["day"] < tiers["week"] < tiers["month"] and tiers["week"] < 7 * tiers["day"]
			assert tiers["day"] == crane["rate"] * 8 and tiers["month"] == crane["rate"] * 120
	assert demo.TIER_HOURS == {"day": 24, "week": 168, "month": 720} == pricing.TIER_HOURS
	assert demo.RENTAL_MAX_HOURS == rental.MAX_HOURS == 744  # the month price can be reached


def test_the_demo_makes_the_tier_units_the_uom_rows_and_the_prices_and_removes_them_with_the_registry():
	source = (PACKAGE / "demo_rentals.py").read_text(encoding="utf-8")
	make = source[source.index("def make(") :]
	assert 'tier_unit(reg, texts["tier_uoms"][unit], demo.TIER_HOURS[unit])' in make
	assert '"conversion_factor": demo.TIER_HOURS[unit]' in make and '"conversion_factor": 1}' in make
	assert make.index('("hour", crane["rate"])') < make.index(
		'crane["tiers"].items()'
	)  # the hourly row first
	assert "demo._insert(" in make[make.index("for unit, rate in") :]  # every price row is registered
	remove = (PACKAGE / "demo.py").read_text(encoding="utf-8")
	assert '"Item Price",\n\t\t"Item",' in remove  # prices go before their Item


def test_a_tier_unit_the_site_has_is_used_as_it_is_and_a_missing_one_is_made_with_its_hours(
	frappe, monkeypatch
):
	from foss_booking import demo_rentals

	made = []
	existing = {("UOM", "Day"), ("UOM", "Hour"), ("UOM Category", "Time")}
	monkeypatch.setattr(
		frappe.db, "exists", lambda doctype, key=None: (doctype, key) in existing, raising=False
	)
	monkeypatch.setattr(demo, "_insert", lambda reg, doctype, **values: made.append((doctype, values)))
	assert demo_rentals.tier_unit({}, "Day", 24) == "Day" and made == []
	assert demo_rentals.tier_unit({}, "Month", 720) == "Month"
	assert made == [
		("UOM", {"uom_name": "Month", "must_be_whole_number": 0, "enabled": 1}),
		("UOM Conversion Factor", {"category": "Time", "from_uom": "Month", "to_uom": "Hour", "value": 720}),
	]


def test_the_stylesheet_styles_the_cards_with_the_tokens_of_the_site_and_scopes_them():
	css = (PACKAGE / "public" / "css" / "booking.css").read_text(encoding="utf-8")
	for selector in (
		".fb-shell.fb-tiers",
		".fb-shell .fb-tier",
		".fb-shell .fb-tier-name",
		".fb-shell .fb-tier-price",
	):
		assert selector + " {" in css, selector
	block = css[css.index(".fb-shell.fb-tiers {") : css.index(".fb-shell .fb-rent-title {")]
	assert (
		"var(--fb-accent)" in block and "var(--fb-border)" in block and "text-transform: uppercase" in block
	)
	assert (
		"repeat(auto-fit, minmax(7rem, 1fr))" in block
	)  # three cards on a wide page, fewer or stacked on a phone


def test_the_new_words_are_translated_into_ukrainian_and_russian():
	for language in ("uk", "ru"):
		table = translator(language)
		for text in ("Per 1 day", "Per 1 week", "Per 1 month", "Billed: {0} = {1}"):
			assert table(text) and table(text) != text
		assert table("Billed: {0} = {1}").count("{") == 2


def test_the_product_page_passes_the_cards_to_the_picker_and_the_cards_never_break_the_page():
	source = (PACKAGE / "shop.py").read_text(encoding="utf-8")
	assert (
		"rules.picker_html(doc.item_code, config, words, _tier_cards(doc.item_code), shows_price)" in source
	)
	body = source[source.index("def _tier_cards") : source.index("def _shop_price")]
	assert "except Exception" in body and "frappe.log_error" in body and "return ()" in body
