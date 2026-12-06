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
from foss_booking.notify import wording
from foss_booking.rules import RESERVED_SLUGS, RuleError, check_origin, check_slug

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
		"fb_html",
		"i18n_json",
	}  # the page body made by this same environment (the embed document) and the JSON of the script words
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
	assert wording.zone_label(load_zone("Etc/GMT+5"), moment) == "UTC-5"
	assert wording.zone_label(load_zone("Etc/GMT-3"), moment) == "UTC+3"
	assert wording.zone_label(load_zone("Etc/UTC"), moment) == "UTC"
	assert wording.zone_label(load_zone("Etc/GMT"), moment) == "UTC"
	assert wording.zone_label(load_zone("Europe/Kyiv"), moment) == "Kyiv, UTC+2"


# --- M4 review: the button colours, the tap targets, the overflow rule, the single tab stop -------------------------


def _blocks(css):
	"""`[(selector, {property: value})]` of the plain rules of the stylesheet, outside any @media block."""
	css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
	top = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
	rules = []
	for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", top):
		props = {
			m.group(1).strip(): m.group(2).strip() for m in re.finditer(r"([\w-]+)\s*:\s*([^;]+);", body)
		}
		for selector in selectors.split(","):
			rules.append((selector.strip(), props))
	return rules


def _fallbacks(css):
	"""`{token: colour}` of the `--fb-*` colours of `.fb-shell`: the last literal value of each (the value of a page
	without a site theme, and of the embed)."""
	block = re.search(r"\.fb-shell \{([^}]*)\}", css).group(1)
	found = {}
	for name, value in re.findall(r"--fb-([a-z-]+):\s*([^;]+);", block):
		colour = re.findall(r"#[0-9a-fA-F]{6}", value)
		if colour:
			found[name.replace("-", "_")] = colour[-1]
	return found


def _resolve(value, palette):
	# `var(--fb-x)`, or `var(--wk-y, var(--fb-x))`: a kit token with the own colour as the fallback (no kit: the own colour)
	found = re.fullmatch(r"var\((?:--wk-[a-z-]+,\s*var\()?--fb-([a-z-]+)\)+", value.strip())
	return palette[found.group(1).replace("-", "_")] if found else None


def _button_style(rules, classes):
	"""The text and the background of a button with these classes: the rules whose selector is `.fb-btn` plus a subset
	of the classes, the more classes the later (the order of the file otherwise)."""
	matching = []
	for order, (selector, props) in enumerate(rules):
		names = re.findall(r"\.([\w-]+)", selector)
		if (
			re.fullmatch(r"(\.[\w-]+)+(\[disabled\])?", selector)
			and set(names) <= {"fb-btn", *classes}
			and "[" not in selector
		):
			matching.append((len(names), order, props))
	style = {}
	for _count, _order, props in sorted(matching, key=lambda item: item[:2]):
		style.update({k: v for k, v in props.items() if k in ("color", "background")})
	return style


def test_every_button_class_combination_keeps_aa_contrast_with_the_own_colours():
	"""The colours a page has without a site theme (and the embed always has); a site theme brings its own, checked by
	its own tool (the Website Kit checks its presets)."""
	from foss_booking.design import tokens

	css = read(PUBLIC / "css" / "booking.css")
	rules = [(sel.removeprefix(".fb-shell "), props) for sel, props in _blocks(css)]
	palette = _fallbacks(css)
	for classes in ((), ("fb-primary",), ("fb-danger",), ("fb-primary", "fb-danger")):
		style = _button_style(rules, classes)
		text = _resolve(style.get("color", "var(--fb-text)"), palette)
		ground = _resolve(style.get("background", "var(--fb-surface)"), palette)
		assert text and ground, (classes, style)
		assert tokens.contrast(text, ground) >= tokens.AA, (classes, text, ground)
	for name in ("text", "muted", "brand_text", "danger", "success", "warn"):
		for ground in ("surface", "surface_alt"):
			assert tokens.contrast(palette[name], palette[ground]) >= tokens.AA, (name, ground)


def test_a_destructive_button_cannot_look_like_the_brand_button_on_the_default_red():
	rules = [
		(sel.removeprefix(".fb-shell "), props)
		for sel, props in _blocks(read(PUBLIC / "css" / "booking.css"))
	]
	plain = _button_style(rules, ("fb-primary",))
	danger = _button_style(rules, ("fb-danger",))
	assert plain["background"] != danger["background"]  # filled brand against an outline
	assert "content" in read(PUBLIC / "css" / "booking.css")  # and a mark in front of the label


def test_the_calendar_days_and_the_link_buttons_are_at_least_44_pixels():
	css = read(PUBLIC / "css" / "booking.css")
	assert re.search(r"\.fb-day \{[^}]*min-height: 2\.75rem", css)
	assert re.search(r"\.fb-shell \.fb-link \{[^}]*min-height: 2\.75rem", css)


def test_long_words_wrap_instead_of_widening_a_page():
	css = read(PUBLIC / "css" / "booking.css")
	assert re.search(r"h1,\s*\.fb-shell h2,[^{]*\{[^}]*overflow-wrap: anywhere", css)
	assert "grid-template-columns: minmax(0, 1fr)" in css


def test_the_calendar_is_one_tab_stop_with_arrow_keys():
	script = read(PUBLIC / "js" / "booking.js")
	assert 'setAttribute("tabindex", link === keep ? "0" : "-1")' in script
	for key in ("ArrowLeft", "ArrowDown", "Home", "PageUp"):
		assert key in script


def test_the_form_has_its_own_messages_and_an_expired_stamp_is_replaced():
	script = read(PUBLIC / "js" / "booking.js")
	for needle in ("aria-invalid", "aria-describedby", "info.ts", "form.elements.ts.value", "v_required"):
		assert needle in script
	assert "novalidate" in read(TEMPLATES[0].parent / "service.html")


def test_origins_that_could_widen_the_frame_rule_are_dropped():
	from foss_booking.pages import logic

	good = ["https://a.example", "http://localhost:8080", "https://b.example/"]
	bad = [
		"*",
		"*.evil.com",
		"https://*.evil.com",
		"*://a.example",
		"https://a.example.evil.com:99999",
		"https://a.example:0",
		"https://a.example:65536",
		"ftp://a.example",
		"javascript://a.example",
		"https://user@a.example",
		"https://user:pw@a.example",
		"https://a.example\n",
		"https://a.example/path",
		"https://",
		"//a.example",
		"https://a_b.example",
		"https://a.example:",
	]
	assert logic.clean_origins(good + bad) == [
		"https://a.example",
		"http://localhost:8080",
		"https://b.example",
	]
	for origin in good[:2] + ["https://a.example:65535", "https://a.example:1"]:
		check_origin(origin)
	for origin in bad[:-2] + ["https://a.example:99999", "https://a.example:0"]:
		with pytest.raises(RuleError):
			check_origin(origin)


def test_the_route_of_the_pages_cannot_take_a_page_the_site_already_has():
	from foss_booking.rules import check_route

	for name in (
		"contact", "about", "message", "list", "printview", "404", "unsubscribe", "rss", "robots", "sitemap",
		"complete-signup", "qrcode", "billing", "apps", "book-appointment", "all-products", "shop-by-category",
		"support", "login", "me", "app",
	):  # fmt: skip
		with pytest.raises(RuleError):
			check_route(name)
	check_route("book")
	check_route("reserve")


def test_the_text_helpers():
	from foss_booking.notify import content
	from foss_booking.pages import logic

	assert logic.split_text("short") == ("short", "") and logic.split_text("", 10) == ("", "")
	head, rest = logic.split_text("word " * 100, 60)
	assert (
		len(head) <= 60 and not head.endswith(" ") and (head + " " + rest).split() == ("word " * 100).split()
	)
	head, rest = logic.split_text("x" * 500, 100)
	assert head == "x" * 100 and rest == "x" * 400  # one long word is cut at the limit
	assert content.display_id("abcdefghijkl") == "abcd-efgh-ijkl" and content.display_id("") == ""
	for typed in ("abcd-efgh-ijkl", " ABCD efgh IJKL ", "abcd_efgh.ijkl"):
		assert content.normalise_id(typed) == "abcdefghijkl"
	assert len(content.normalise_id("a" * 500)) == 40


def test_the_finished_booking_address_is_signed_and_bound_to_the_service():
	from foss_booking.pages import logic

	value = logic.sign_done("secret", "haircut", "hold", 1800000000, "abcd2345wxyz")
	assert logic.check_done("secret", value, "haircut") == ("hold", 1800000000, "abcd2345wxyz")
	assert logic.check_done("secret", value, "massage") is None
	assert logic.check_done("other", value, "haircut") is None
	assert logic.check_done("secret", value.replace("hold", "ok", 1), "haircut") is None
	assert logic.check_done("secret", value.replace("abcd2345wxyz", "other"), "haircut") is None
	assert (
		logic.sign_done("secret", "haircut", "ok", 1, "A-b.c d!").split(".")[2] == "bcd"
	)  # letters and digits only
	for odd in (
		"A-b",
		"x" * 21,
		"a b",
		"é",
	):  # even with a genuine mac, a number outside the charset is refused
		mac = logic._mac("secret", 5, f"done:haircut:hold:{odd}")
		assert logic.check_done("secret", f"hold.5.{odd}.{mac}", "haircut") is None, odd
	for broken in (
		None,
		"",
		"x",
		"hold.1.2",
		"bad.1..x",
		"hold." + "9" * 30 + ".a." + "0" * 32,
		"hold.1.A.x",
	):
		assert logic.check_done("secret", broken, "haircut") is None


def test_the_short_list_of_zones_has_only_real_zones_and_the_current_one_is_kept():
	from foss_booking.pages import logic

	assert all(logic.valid_zone(name) == name for name in logic.COMMON_ZONES)
	rows = logic.zone_options(
		set(logic.COMMON_ZONES) | {"Asia/Kathmandu"},
		datetime(2027, 1, 1, tzinfo=timezone.utc),
		"Asia/Kathmandu",
	)
	assert {"Asia/Kathmandu", "Europe/Kyiv"} <= {name for name, _label in rows} and len(rows) <= len(
		logic.COMMON_ZONES
	) + 2


def test_the_default_danger_tone_is_far_from_the_default_brand_in_hue_and_keeps_contrast():
	import colorsys

	from foss_booking.design import tokens

	def hue(colour):
		r, g, b = (c / 255 for c in tokens.parse_hex(colour))
		return colorsys.rgb_to_hls(r, g, b)[0] * 360

	gap = abs(hue(tokens.LIGHT["brand"]) - hue(tokens.LIGHT["danger"]))
	assert min(gap, 360 - gap) >= 25, gap
	assert not tokens.failing_pairs()


def test_the_lost_link_page_lists_at_most_ten_bookings_and_shares_the_daily_mail_cap():
	service = read(strings.PACKAGE / "pages" / "service.py")
	assert re.search(r"^LISTED_BOOKINGS = 10\b", service, re.MULTILINE)
	assert "[:LISTED_BOOKINGS]" in service  # the cap is applied to the rows
	job = service[service.index("def process_link_request") : service.index("def my_bookings")]
	assert "send._within_rate_limit(" in job and job.index("_within_rate_limit") < job.index(
		"send_bookings_link"
	)


def test_the_pickers_of_the_manage_page_post_the_booking_and_never_put_the_token_in_an_address():
	picker = read(TEMPLATES[0].parent / "_picker.html")
	for needle in ('name="goto"', 'name="pick"', "hidden(p.post)", 'data-month="{{ p.month }}"'):
		assert needle in picker
	render = read(strings.PACKAGE / "pages" / "render.py")
	reschedule = render[render.index("def _reschedule_picker") : render.index("def route_manage")]
	assert 'picker["post"]' in reschedule and 'picker["post_action"]' in reschedule
	assert "href" not in reschedule.replace("post_action", "")  # no address is built from the token there


def test_a_dead_one_time_address_offers_a_new_link_and_the_other_errors_the_booking_page():
	render = read(strings.PACKAGE / "pages" / "render.py")
	error_page = render[render.index("def _error_page") : render.index("def embed_script")]
	assert error_page.count('code == "invalid_link"') == 2 and "new-link" in error_page


def test_the_workspace_blocks_are_found_by_the_desk_by_label():
	"""The Desk drops a workspace block whose `label` differs from the name in the block: a number card or a chart
	would silently not be drawn (it was not, before the labels equal the names)."""
	meta = json.loads(read(strings.PACKAGE / "online_booking/workspace/online_booking/online_booking.json"))
	blocks = json.loads(meta["content"])
	used = {b["data"].get("number_card_name") for b in blocks if b["type"] == "number_card"}
	assert used == {row["number_card_name"] for row in meta["number_cards"]} and used
	for row in meta["number_cards"]:
		assert row["label"] == row["number_card_name"]
	for row in meta["charts"]:
		assert row["label"] == row["chart_name"]
	assert {b["data"]["chart_name"] for b in blocks if b["type"] == "chart"} == {
		r["chart_name"] for r in meta["charts"]
	}


# --- redo PR2: the pages on the site shell -------------------------------------------------------------------------


def _selectors(css):
	css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
	css = re.sub(r"@media[^{]*\{", "", css)
	return [sel.strip() for head in re.findall(r"([^{}]+)\{", css) for sel in head.split(",") if sel.strip()]


def test_every_rule_of_the_booking_stylesheet_is_scoped_under_the_booking_root():
	css = read(PUBLIC / "css" / "booking.css")
	outside = [
		sel
		for sel in _selectors(css)
		if not sel.startswith(
			(".fb-shell", ".fb-js .fb-shell ", "html:not(.fb-js) .fb-shell ", ".fb-rental-picker ")
		)
	]
	assert not outside, outside  # an unscoped rule restyles the whole site page (prototype P2)
	assert "prefers-color-scheme" not in css and "data-theme" not in css  # the site decides light or dark
	for token in ("--wk-color-primary", "--wk-color-text", "--primary", "--text-color"):
		assert token in css  # the colours come from the kit, else from Frappe's website stylesheet


def test_the_shell_is_one_small_child_of_web_html_and_the_body_a_div_root():
	shell = read(strings.PACKAGE / "templates" / "booking_shell.html")
	assert '{% extends "templates/web.html" %}' in shell
	assert "{% block page_content %}{{ fb_html }}{% endblock %}" in shell
	assert "{% block content" not in shell  # web.html uses that name itself
	base = read(TEMPLATES[0].parent / "base.html")
	assert base.startswith('<div class="fb fb-shell') and "data-fb-root" in base
	assert "<main" not in base and "<header" not in base and "<footer" not in base  # the site's own
	assert "switcher" not in read(TEMPLATES[0].parent / "_macros.html")  # the site has the language switch
	head = read(TEMPLATES[0].parent / "_head.html")
	assert '{% if no_referrer %}<meta name="referrer" content="no-referrer">' in head
	embed = read(TEMPLATES[0].parent / "embed.html")
	assert "embed_css_url" in embed and "<header" not in embed


def test_the_script_works_inside_its_root_and_sends_the_session_token():
	script = read(PUBLIC / "js" / "booking.js")
	assert 'document.querySelector("[data-fb-root]")' in script and "document.body" not in script
	assert (
		script.count("document.querySelector") == 1 and "getElementById" not in script
	)  # all else inside the root
	assert '"X-Frappe-CSRF-Token"' in script and script.count("headers: headers()") == 3
	assert 'field.name = "csrf_token"' in script and script.count("csrfFields();") >= 3


def test_the_patch_drops_the_stored_look_values(frappe):
	from foss_booking.patches import drop_look_fields

	calls = []
	frappe.db.delete = lambda doctype, filters: calls.append((doctype, filters))
	try:
		drop_look_fields.execute()
	finally:
		del frappe.db.delete
	assert calls == [("Singles", {"doctype": "Booking Settings", "field": ("in", drop_look_fields.FIELDS)})]
	assert "foss_booking.patches.drop_look_fields" in read(strings.PACKAGE / "patches.txt")
	meta = json.loads(read(strings.PACKAGE / "online_booking/doctype/booking_settings/booking_settings.json"))
	assert not {f["fieldname"] for f in meta["fields"]} & set(drop_look_fields.FIELDS)
