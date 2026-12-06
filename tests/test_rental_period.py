"""The rental period (no site): the fields of the Webshop period picker, the rules of the period and the limits, and the rule
that a rental Offer has no public page (the entry to a rental is the product page of the shop)."""

import json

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


def test_the_public_book_form_is_for_appointments_only():
	body = read("pages/service.py")
	book = body[body.index("def _book(") : body.index("# --- the booking of a link")]
	assert 'booking_mode == "Rental"' not in book and "rental_interval" not in book and "end=end" not in book
	assert 'if form.get("end") or any(form.get(name) for name in logic.RENTAL_FIELDS):' in book
	assert "rental.MSG_END_FOR_APPOINTMENT" in book  # an end sent to an appointment: its own refusal


def test_a_rental_offer_has_no_public_page_list_embed_or_endpoint():
	body = read("pages/service.py")
	found = body[body.index("def get_event") : body.index("def resources(")]
	assert (
		'event.booking_mode == "Rental" or not event.is_published' in found
	)  # page, embed, slots, book: one 404
	listing = body[body.index("def services(") : body.index("def get_event")]
	assert '"booking_mode": ["!=", "Rental"]' in listing
	assert "rental" not in body[body.index("def _service_row") : body.index("def rental_interval")]
	for gone in ("def quote(", "def rental_check", "def rental_quote_text", "def rental_from_text"):
		assert gone not in body, gone
	assert "def rental_quote" not in read("pages/api.py") and "rental_quote" not in read(
		"public/js/booking.js"
	)
	assert not (PACKAGE / "templates/booking/rental.html").exists()
	for name in ("_rental_context", "rental.html", "rental_free", "send_request"):
		assert name not in read("pages/render.py"), name
	assert "rentalForm" not in read("public/js/booking.js") and "data-fb-rental" not in read(
		"public/js/booking.js"
	)
	assert "item.rental" not in read("templates/booking/list.html")


def test_the_pages_of_an_existing_rental_booking_stay_and_offer_no_link_to_the_gone_page():
	service = read("pages/service.py")
	view = service[service.index("def booking_view") : service.index("def ics_file")]
	assert (
		'"rental": event.booking_mode == "Rental"' in view and "can_move = (\n\t\tevent.booking_mode" in view
	)
	token = read("templates/booking/token.html")
	assert (
		'view.status in ("Cancelled", "Expired") and not view.rental' in token
	)  # "Book again" is for appointments
	render = read("pages/render.py")
	assert '"booking_mode") == "Rental"' in render and "a rental has no page: back to the list" in render


def test_a_rental_offer_has_no_route(frappe, monkeypatch):
	from test_controllers import offer

	from foss_booking.online_booking.doctype.booking_offer.booking_offer import BookingOffer

	# the Item lookups need a database; only the route is looked at here
	monkeypatch.setattr(BookingOffer, "check_item_unique", lambda self: None)
	monkeypatch.setattr(BookingOffer, "check_rental_item", lambda self: None)
	rental = offer(
		frappe,
		booking_mode="Rental",
		item="crane",
		assignment="Customer chooses",
		rental_min_hours=1,
		rental_max_hours=24,
	)
	rental.validate()
	assert rental.route == ""
	plain = offer(frappe)
	plain.validate()
	assert plain.route == "book/consultation"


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
	interval = page[page.index("def rental_interval") : page.index("def services(")]
	assert interval.index("rental.check_span(") < interval.index('return values, "", (start, end)')
	core = read("booking_core/service.py")
	quote = core[core.index("def rental_quote") : core.index("def _book_once")]
	assert quote.index("_check_span(offer, start, end, now)") < quote.index("load_context(")
	once = core[core.index("def _book_once") : core.index("def _recount_daily")]
	assert once.index("_check_span(offer, start, end, now, override)") < once.index("load_context(")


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


def test_a_staff_override_keeps_the_structural_limits_only_and_the_horizon_is_the_loosest():
	core = read("booking_core/service.py")
	once = core[core.index("def _book_once") : core.index("def _recount_daily")]
	assert "_check_span(offer, start, end, now, override)" in once
	check = core[core.index("def _check_span") : core.index("def _check_product_requests")]
	assert "structural=override" in check and "rental.loosest_horizon(fields.horizon_days, rows)" in check
	page = read("pages/service.py")
	interval = page[page.index("def rental_interval") : page.index("def services(")]
	assert "rental.loosest_horizon(" in interval and 'row.get("horizon_days")' in interval
