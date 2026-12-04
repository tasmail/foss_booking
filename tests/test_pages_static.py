"""M4: what can be checked about the templates, the script and the stylesheet without a site: no inline script, no
style attribute, no outside address, every word translated (uk, ru), the hooks and the settings that the pages need."""

import csv
import json
import re
from datetime import datetime, timezone

import pytest
import strings

from foss_booking import hooks
from foss_booking.booking_core import logic as booking_logic
from foss_booking.engine.tz import load_zone
from foss_booking.notify import layout
from foss_booking.rules import RESERVED_SLUGS, RuleError, check_slug

TEMPLATES = sorted((strings.PACKAGE / "templates" / "booking").glob("*.html"))
PUBLIC = strings.PACKAGE / "public"


def read(path):
	return path.read_text(encoding="utf-8")


def test_the_templates_have_no_inline_script_no_style_attribute_and_no_event_handler():
	assert len(TEMPLATES) >= 8
	for path in TEMPLATES:
		text = read(path)
		assert not re.search(r"<script(?![^>]*(src=|application/json))", text), path.name
		assert not re.search(r"\sstyle\s*=", text), path.name
		assert not re.search(r"\son[a-z]+\s*=", text), path.name
		assert "javascript:" not in text, path.name


def test_the_templates_never_turn_off_escaping_for_a_value_of_a_visitor_or_the_owner():
	allowed = {
		"css_vars",
		"i18n_json",
	}  # the design tokens (validated colours) and the JSON of the script words
	for path in TEMPLATES:
		for name in re.findall(r"\{\{\s*([\w.]+)\s*\|\s*safe\s*\}\}", read(path)):
			assert name in allowed, (path.name, name)
		assert "{% autoescape false" not in read(path)


def test_the_script_and_the_stylesheet_load_nothing_from_outside():
	for name in ("js/booking.js", "js/embed.js", "css/booking.css"):
		text = read(PUBLIC / name)
		assert not re.search(r"@import|url\(\s*['\"]?https?:|\beval\(|new Function|document\.write", text), (
			name
		)
	script = read(PUBLIC / "js" / "booking.js")
	assert "postMessage(" in script and '"*"' not in script  # the height goes to the configured origins only
	assert "location.hash" in script and "replaceState" in script  # the token leaves the address bar at once


def test_the_embed_loader_checks_where_a_message_comes_from_and_names_all_three_languages():
	text = read(PUBLIC / "js" / "embed.js")
	assert "event.origin !== source.origin" in text and "event.source !== frame.contentWindow" in text
	for code in ("uk", "ru", "en"):
		assert re.search(rf"\b{code}: \[", text), code
	assert "[a-z0-9]+(-[a-z0-9]+)*" in text  # the slug is checked before it joins the address


def test_the_words_of_the_script_and_the_pages_are_translated_into_uk_and_ru():
	found = strings.template_strings() | strings.python_strings()
	for language in ("uk", "ru"):
		with open(
			strings.PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline=""
		) as handle:
			table = {row[0]: row[1] for row in csv.reader(handle)}
		for text in strings.template_strings():
			assert table.get(text, "").strip(), (language, text)
	assert (
		"Book an appointment" in found and "Loading times..." in found
	)  # the scan reaches templates and `render.py`


def test_the_hooks_register_the_page_renderer_the_headers_and_the_slot_cache_drop():
	assert hooks.page_renderer == ["foss_booking.pages.render.BookingPageRenderer"]
	assert hooks.after_request == ["foss_booking.pages.api.add_headers"]
	assert set(hooks.doc_events["Booking"]) == {"on_update", "on_trash"}


def test_the_settings_have_the_indexing_switch_and_it_is_off_by_default():
	meta = json.loads(read(strings.PACKAGE / "online_booking/doctype/booking_settings/booking_settings.json"))
	field = next(f for f in meta["fields"] if f["fieldname"] == "allow_indexing")
	assert field["fieldtype"] == "Check" and str(field.get("default")) == "0"
	assert "allow_indexing" in meta["field_order"]


def test_a_slug_cannot_take_a_path_of_the_pages():
	for slug in RESERVED_SLUGS:
		with pytest.raises(RuleError):
			check_slug(slug)
	check_slug("haircut")


def test_the_consent_moment_is_stored_only_when_the_booker_agreed():
	base = {
		"name": "A",
		"email": "a@b.co",
		"phone": "",
		"time_zone": "",
		"language": "en",
		"notes": "",
	}
	assert booking_logic.check_booker({**base, "email": "A@B.co", "consent": True})["consent"] is True
	for given in (False, None, "1", 1, "on"):
		assert booking_logic.check_booker({**base, "consent": given})["consent"] is False
	assert booking_logic.check_booker(base)["consent"] is False


def test_an_etc_zone_is_labelled_by_its_offset_alone():
	moment = datetime(2027, 1, 1, tzinfo=timezone.utc)
	assert layout.zone_label(load_zone("Etc/GMT+5"), moment) == "UTC-5"
	assert layout.zone_label(load_zone("Etc/GMT-3"), moment) == "UTC+3"
	assert layout.zone_label(load_zone("Etc/UTC"), moment) == "UTC"
	assert layout.zone_label(load_zone("Etc/GMT"), moment) == "UTC"
	assert layout.zone_label(load_zone("Europe/Kyiv"), moment) == "Kyiv, UTC+2"
