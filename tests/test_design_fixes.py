"""Review fixes of M5: the colour of the charts, the percent card, the renamed card, the Workspace layout, the
customer-facing booking number, the one word for a place, links in the brand colour, the demo guards that need no site."""

import json
import re
from datetime import date
from types import SimpleNamespace

from strings import PACKAGE, csv_table

from foss_booking import demo
from foss_booking.design import tokens
from foss_booking.notify import wording
from foss_booking.online_booking.doctype.booking.booking import Booking
from foss_booking.reports import logic


def load(path):
	return json.loads((PACKAGE / path).read_text(encoding="utf-8"))


def csv_rows(code):
	return csv_table(PACKAGE / "translations" / f"{code}.csv")


def test_the_charts_use_the_default_brand_colour():
	for name in ("bookings_per_day", "bookings_by_service", "bookings_by_resource"):
		meta = load(f"online_booking/dashboard_chart/{name}/{name}.json")
		assert meta["color"] == tokens.LIGHT["brand"]


def test_a_percent_card_has_one_decimal_and_a_count_none():
	assert logic.card(6.7, "Percent", "R")["precision"] == 1
	assert "precision" not in logic.card(3, "Int", "R")


def test_the_attention_card_is_called_needs_attention_everywhere():
	meta = load("online_booking/number_card/needs_attention/needs_attention.json")
	assert meta["name"] == meta["label"] == "Needs Attention"
	assert not (PACKAGE / "online_booking/number_card/needs_attention_count").exists()
	workspace = load("online_booking/workspace/online_booking/online_booking.json")
	assert "Needs Attention Count" not in json.dumps(workspace)
	assert {"label": "Needs Attention", "number_card_name": "Needs Attention"} in workspace["number_cards"]
	assert "foss_booking.patches.rename_needs_attention_card" in (PACKAGE / "patches.txt").read_text()
	patch = (PACKAGE / "patches/rename_needs_attention_card.py").read_text()
	assert '"Needs Attention Count"' in patch and "delete_doc" in patch


def test_the_charts_are_full_width_and_the_day_chart_has_day_of_month_labels():
	workspace = load("online_booking/workspace/online_booking/online_booking.json")
	cols = {
		b["data"]["chart_name"]: b["data"]["col"]
		for b in json.loads(workspace["content"])
		if b["type"] == "chart"
	}
	assert cols == {"Bookings per Day": 12, "Bookings by Service": 12, "Bookings by Resource": 12}
	rows = [{"start": date(2026, 12, 4), "total": 2}, {"start": date(2026, 12, 5), "total": 0}]
	assert logic.day_counts(rows) == [("4", 2), ("5", 0)]


def test_the_booking_form_shows_the_customer_number_and_hides_the_public_id():
	meta = load("online_booking/doctype/booking/booking.json")
	fields = {f["fieldname"]: f for f in meta["fields"]}
	assert fields["booking_number"]["is_virtual"] == 1 and fields["public_id"]["hidden"] == 1
	assert meta["field_order"].index("booking_number") < meta["field_order"].index("public_id")
	assert Booking.booking_number.fget(SimpleNamespace(public_id="abcdefghijkl")) == "abcd-efgh-ijkl"


def test_one_word_for_the_place_in_every_language():
	# Ukrainian keeps the standard "Location" site-wide and names the place only on the booking forms (the context)
	for code, key, location in (
		("uk", "Місце проведення", ("Location:Booking Offer", "Location:Booking")),
		("ru", "Место проведения", ("Location",)),
	):
		rows = csv_rows(code)
		assert rows["Place"] == key == wording.STRINGS[code]["label"]["place"]
		assert {rows[name] for name in location} == {key}
		assert rows["Seat"] != key


def test_text_links_use_the_brand_text_colour_not_the_browser_blue():
	css = (PACKAGE / "public/css/booking.css").read_text()
	assert re.search(r"\ba \{\s*color: var\(--fb-brand-text\);", css)
	assert "var(--fb-link)" not in css  # not in the embed language links nor in the "My data" summary either


def test_the_load_report_opens_on_the_last_two_weeks():
	js = (PACKAGE / "online_booking/report/load_by_resource/load_by_resource.js").read_text()
	assert "add_days(frappe.datetime.get_today(), -13)" in js


def test_the_demo_confirmation_says_what_a_live_site_gets_and_that_its_look_stays():
	js = (PACKAGE / "online_booking/doctype/booking_settings/booking_settings.js").read_text()
	assert "three bookable services" in js and "pictures and prices" in js
	assert "The name, look, language and contacts of the site are not changed" in js
	assert "overwrites" not in js


def test_the_force_argument_never_raises():
	assert [demo._flag(v) for v in (1, "1", "true", 0, "", None, "abc", "1; drop")] == [
		True,
		True,
		True,
		False,
		False,
		False,
		None,
		None,
	]


def test_no_report_label_shows_a_raw_zone_name():
	"""`Created (Europe/Kyiv)` was a raw IANA id: every label gets the friendly zone text (`Kyiv, UTC+2`)."""
	for path in (PACKAGE / "online_booking/report").glob("*/*.py"):
		assert ".format(zone)" not in path.read_text(encoding="utf-8"), path.name
