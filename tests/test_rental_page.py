"""The public rental page (no site): the form fields, the quote words, the rules of the public path, the limits."""

import json
import re

import pytest
from strings import PACKAGE

from foss_booking.pages import logic


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


GOOD = {"start_date": "2027-01-20", "start_time": "10:00", "end_date": "2027-01-21", "end_time": "12:00"}


def test_a_complete_interval_is_read_as_two_wall_clock_times():
	start, end = logic.parse_rental_times(GOOD)
	assert (start.isoformat(), end.isoformat()) == ("2027-01-20T10:00:00", "2027-01-21T12:00:00")


@pytest.mark.parametrize(
	"change",
	[
		{"start_date": ""},
		{"end_time": ""},
		{"start_time": "24:00"},
		{"start_time": "9:00"},
		{"end_time": "10:60"},
		{"start_date": "2027-02-30"},
		{"end_date": "1999-01-01"},
		{"end_date": "2101-01-01"},
		{"start_date": "20270120"},
		{"start_time": 10},
		{"end_date": None},
	],
)
def test_a_missing_or_malformed_field_is_none_never_a_guess(change):
	assert logic.parse_rental_times({**GOOD, **change}) is None


def test_the_time_selects_follow_the_step_grid():
	hourly = logic.time_options(60)
	assert hourly[0] == "00:00" and hourly[-1] == "23:00" and len(hourly) == 24
	assert logic.time_options(30)[:3] == ["00:00", "00:30", "01:00"] and len(logic.time_options(30)) == 48
	assert len(logic.time_options(5)) == 288
	assert (
		len(logic.time_options(0)) == 24 and len(logic.time_options(None)) == 24
	)  # a bad step is the default
	assert logic.time_options(1)[1] == "00:05"  # never finer than the cell


def test_the_values_to_show_again_are_only_the_four_strings():
	values = logic.rental_values({**GOOD, "name": "secret", "end_time": 5})
	assert set(values) == set(logic.RENTAL_FIELDS) and values["end_time"] == "" and "name" not in values


def test_a_rental_is_reachable_by_the_public_path_with_an_end_only_for_a_rental():
	body = read("pages/service.py")
	book = body[body.index("def _book(") : body.index("# --- the booking of a link")]
	assert 'if event.booking_mode == "Rental":' in book and "rental_interval(event, form)" in book
	assert "end=end," in book
	assert 'elif form.get("end") or any(form.get(name) for name in logic.RENTAL_FIELDS):' in book
	assert "rental.MSG_END_FOR_APPOINTMENT" in book  # an end sent to an appointment: its own refusal
	assert '"booking_mode": ["!=", "Rental"]' not in body  # a rental is listed now


def test_the_quote_endpoint_is_limited_read_only_and_for_rentals_only():
	body = read("pages/service.py")
	quote = body[body.index("def quote(") : body.index("def services(")]
	assert 'event.booking_mode != "Rental"' in quote
	check = body[body.index("def rental_check") : body.index("def quote(")]
	assert (
		'limited("quote")' in check
	)  # every computed quote counts: the endpoint, the Check page and a failed form
	assert '"quote": (120, 600)' in body
	api = read("pages/api.py")
	assert 'methods=["GET"]' in api[api.index("def rental_quote") - 120 : api.index("def rental_quote")]
	assert "service.quote(params)" in api


def test_the_quote_says_hours_rate_and_the_rule_in_plain_words_without_vat():
	body = read("pages/service.py")
	words = body[body.index("def rental_quote_text") : body.index("def rental_check")]
	assert "A started hour is billed as a whole hour. The minimum is {0} h." in words
	assert "Billed: {0} h at {1} per hour = {2}" in words
	assert not re.search(r'_\("[^"]*VAT', words) and "pricing.quote(minutes, event.price, min_hours)" in words


def test_the_open_requests_cap_is_a_setting_with_a_safe_default():
	meta = json.loads(read("online_booking/doctype/booking_settings/booking_settings.json"))
	field = {f["fieldname"]: f for f in meta["fields"]}["rental_open_requests_per_product"]
	assert field["default"] == "20" and field["fieldtype"] == "Int"
	assert "rental_open_requests_per_product" in read(
		"online_booking/doctype/booking_settings/booking_settings.py"
	)
	core = read("booking_core/service.py")
	assert "_check_product_requests(ctx.event, settings, db_now)" in core
	assert "if not limit:" in core and "MSG_RENTAL_BUSY" in core


def test_the_template_has_the_check_form_the_copies_and_the_request_wording():
	html = read("templates/booking/rental.html")
	assert 'method="get"' in html and "data-fb-rental-check" in html and "fb-nojs" in html
	assert len(re.findall(r'data-fb-copy="(start_date|start_time|end_date|end_time)"', html)) == 4
	assert 'name="start_date"' in html and 'type="date"' in html and "<select" in html
	assert "Send request" in html and "This is a request, not a confirmed booking" in html
	assert "VAT" not in html
	result = read("templates/booking/_result.html")
	assert "Nothing is confirmed yet" in result and "result.rental" in result


def test_the_script_copies_the_fields_and_asks_for_the_quote():
	js = read("public/js/booking.js")
	block = js[js.index("function rentalForm") : js.index("/* --- the height of the embed")]
	assert 'api + "rental_quote?"' in block and "data-fb-copy" in block and "textContent" in block
	assert "innerHTML" not in block  # the quote is text, never markup
	assert "rentalForm();" in js


def test_a_total_is_shown_with_its_thousands_apart_and_release_1_prices_are_untouched():
	assert logic.money_text(182000, "UAH") == "182\u00a0000 UAH"
	assert logic.money_text(450, "UAH") == "450 UAH" and logic.money_text(12.5, "EUR") == "12.50 EUR"
	assert logic.money_text("1234.5", "UAH") == "1\u00a0234.50 UAH"
	assert logic.money_text(0, "UAH") == "" and logic.money_text(None, "UAH") == ""
	assert logic.price_text(1500, "UAH") == "1500 UAH"  # a service price reads as it always did


@pytest.mark.parametrize(
	"amount,expected",
	[
		(2.675, "2.68 EUR"),  # half up from the decimal text, not the binary float (which would give 2.67)
		("2.675", "2.68 EUR"),
		(0.004, ""),
		(float("nan"), ""),
		(float("inf"), ""),
		("abc", ""),
		(-5, ""),
		(10**30, ""),  # more digits than money has
	],
)
def test_money_is_exact_decimal_and_never_a_non_finite_number(amount, expected):
	assert logic.money_text(amount, "EUR") == expected


def test_the_cheap_limits_run_before_the_database_in_the_page_and_in_the_core():
	page = read("pages/service.py")
	interval = page[page.index("def rental_interval") : page.index("def rental_quote_text")]
	assert interval.index("rental.check_span(") < interval.index('return values, "", (start, end)')
	core = read("booking_core/service.py")
	quote = core[core.index("def rental_quote") : core.index("def _book_once")]
	assert quote.index("_check_span(event_type, start, end, now)") < quote.index("load_context(")
	once = core[core.index("def _book_once") : core.index("def _recount_daily")]
	assert once.index("_check_span(event_type, start, end, now, override)") < once.index("load_context(")


def test_the_core_refuses_an_end_for_an_appointment_before_it_loads_anything():
	once = read("booking_core/service.py")
	once = once[once.index("def _book_once") : once.index("def _recount_daily")]
	assert "if end is not None and not is_rental:\n\t\traise BookingError(MSG_END_FOR_APPOINTMENT)" in once
	assert once.index("MSG_END_FOR_APPOINTMENT") < once.index("load_context(")


def test_the_open_requests_cap_skips_holds_that_ran_out_and_says_it_is_soft():
	core = read("booking_core/service.py")
	cap = core[core.index("def _check_product_requests") : core.index("def rental_quote")]
	assert "hold_expires_at is null or hold_expires_at >= %(now)s" in cap and "soft cap" in cap
	meta = json.loads(read("online_booking/doctype/booking_settings/booking_settings.json"))
	field = {f["fieldname"]: f for f in meta["fields"]}["rental_open_requests_per_product"]
	assert "soft cap" in field["description"].lower()


def test_the_list_rental_button_theme_machine_wording_and_the_script_guard():
	assert "item.rental" in read("templates/booking/list.html")
	html = read("templates/booking/rental.html")
	assert "filter_state|urlencode" in html  # another request keeps the theme and the language
	assert "A machine is free at this time." in html and "No machine is free at this time." in html
	js = read("public/js/booking.js")
	block = js[js.index("function rentalForm") : js.index("/* --- the height of the embed")]
	assert "++latest" in block and block.count("mine === latest") == 2  # the answer and the failure


def test_a_staff_override_keeps_the_structural_limits_only_and_the_horizon_is_the_loosest():
	core = read("booking_core/service.py")
	once = core[core.index("def _book_once") : core.index("def _recount_daily")]
	assert "_check_span(event_type, start, end, now, override)" in once
	check = core[core.index("def _check_span") : core.index("def _check_product_requests")]
	assert "structural=override" in check and "rental.loosest_horizon(fields.horizon_days, rows)" in check
	page = read("pages/service.py")
	interval = page[page.index("def rental_interval") : page.index("def rental_quote_text")]
	assert "rental.loosest_horizon(" in interval and 'row.get("horizon_days")' in interval


def test_a_billed_line_is_never_half_a_sentence_and_a_stale_answer_cannot_render():
	page = read("pages/service.py")
	words = page[page.index("def rental_quote_text") : page.index("def rental_check")]
	assert "if rate and total:" in words
	js = read("public/js/booking.js")
	block = js[js.index("function rentalForm") : js.index("/* --- the height of the embed")]
	assert "if (!complete) {\n\t\t\t\tlatest++;" in block
