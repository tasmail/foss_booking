"""M4: the pure logic of the public pages: language, time zone, the signed form timestamp, headers, the calendar
(also in months with a clock change), the grouping of slots by the visitor's day, routes, credentials, answers."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from foss_booking.notify import content
from foss_booking.pages import logic

UTC = timezone.utc


# --- language ----------------------------------------------------------------------------------------------------


def test_accept_language_is_ordered_by_quality_and_hostile_tags_are_skipped():
	header = "de;q=0.4, uk-UA;q=0.9, en;q=0.8, ru;q=0, *;q=0.1, <script>;q=1, en-US;q=bad"
	assert logic.parse_accept_language(header) == ["uk", "en", "de"]
	assert logic.parse_accept_language(None) == [] and logic.parse_accept_language("x" * 900) != ["x"]


def test_language_order_is_query_then_cookie_then_browser_then_default():
	offered = ["uk", "ru", "en"]
	pick = logic.negotiate_language
	assert pick("en", "ru", "uk", offered, "uk") == "en"
	assert pick(None, "ru", "uk", offered, "uk") == "ru"
	assert pick(None, None, "en-GB,en;q=0.9", offered, "uk") == "en"
	assert pick(None, None, None, offered, "ru") == "ru"


def test_only_offered_languages_count_and_the_fallback_never_breaks():
	assert logic.negotiate_language("ru", "ru", "ru", ["uk", "en"], "uk") == "uk"  # not offered: default
	assert logic.negotiate_language("xx", "yy", "zz", ["uk", "en"], "en") == "en"
	assert (
		logic.negotiate_language(None, None, None, ["uk", "en"], "ru") == "uk"
	)  # default not offered: first
	assert logic.negotiate_language(None, None, None, [], "ru") == "ru"  # nothing configured: all three
	assert logic.negotiate_language("<b>", None, None, ["uk"], None) == "uk"


# --- time zone ---------------------------------------------------------------------------------------------------


def test_zone_validation_accepts_iana_names_and_renamed_ones_and_rejects_the_rest():
	assert logic.valid_zone("Europe/Kyiv") == "Europe/Kyiv"
	assert logic.valid_zone("Europe/Kiev") == "Europe/Kyiv"
	assert logic.valid_zone("UTC") == "UTC"
	for bad in ("", None, 5, "Mars/Base", "../etc/passwd", "Europe/Kyiv\n", "A" * 200, "Europe//Kyiv", "<x>"):
		assert logic.valid_zone(bad) is None, bad
	assert logic.visitor_zone("nope", "Europe/Kyiv") == "Europe/Kyiv"
	assert logic.visitor_zone("Asia/Tokyo", "Europe/Kyiv") == "Asia/Tokyo"


def test_two_names_of_one_clock_are_the_same_clock_and_two_zones_are_not():
	start = datetime(2027, 1, 1, tzinfo=UTC)
	assert logic.same_clock("Europe/Kiev", "Europe/Kyiv", start)
	assert not logic.same_clock("Europe/Kyiv", "Europe/London", start)
	assert not logic.same_clock("Europe/Kyiv", "Asia/Tokyo", start)


def test_zone_options_are_labelled_without_the_raw_id_and_hide_etc_and_old_names():
	rows = dict(
		logic.zone_options(
			[
				"Europe/Kyiv",
				"Europe/Kiev",
				"Etc/GMT+5",
				"posix/Europe/Kyiv",
				"US/Alaska",
				"Australia/ACT",
				"Asia/Kolkata",
				"UTC",
				"Bad",
			],
			datetime(2027, 1, 1, tzinfo=UTC),
			"Etc/GMT+5",
		)
	)
	assert rows["Europe/Kyiv"] == "Kyiv, UTC+2"
	assert not {"Europe/Kiev", "posix/Europe/Kyiv", "US/Alaska", "Australia/ACT"} & set(rows)
	assert rows["Asia/Kolkata"] == "Kolkata, UTC+5:30"
	assert rows["Etc/GMT+5"] == "UTC-5"  # the zone the visitor has is kept, labelled by its offset only
	assert rows["UTC"] == "UTC"


def test_the_zone_select_follows_the_language_of_the_page():
	"""The select showed `Kyiv, UTC+2` on a Ukrainian or Russian page: the city is named in the language of the page, a
	zone that has no word there by its offset, as the zone line of the rental picker does."""
	names = ["Europe/Kyiv", "Europe/London", "Asia/Kathmandu"]
	start = datetime(2027, 1, 1, tzinfo=UTC)
	for language, kyiv, london in (
		("uk", "Київ, UTC+2", "Лондон, UTC+0"),
		("ru", "Киев, UTC+2", "Лондон, UTC+0"),
		("en", "Kyiv, UTC+2", "London, UTC+0"),
	):
		rows = dict(logic.zone_options(names, start, "Europe/Kyiv", language))
		assert rows["Europe/Kyiv"] == kyiv and rows["Europe/London"] == london, language
		assert rows["UTC"] == "UTC"
	assert dict(logic.zone_options(names, start, "Europe/Kyiv", "uk"))["Asia/Kathmandu"] == "UTC+5:45"
	assert (
		dict(logic.zone_options(names, start, "Europe/Kyiv"))["Europe/Kyiv"] == "Kyiv, UTC+2"
	)  # default: English


def test_the_pages_hand_their_language_to_the_zone_labels():
	pages = Path(__file__).parent.parent / "foss_booking" / "pages"
	assert "zone_choices(zone_name, service.settings().business_time_zone, full, lang=lang)" in (
		pages / "render.py"
	).read_text(encoding="utf-8")
	service = (pages / "service.py").read_text(encoding="utf-8")
	assert "logic.zone_options(names, instant or datetime.now(UTC), zone, lang)" in service
	assert (
		'"zone_label": wording.zone_label(zone, now, lang),' in service
	)  # the label of an option the script adds


# --- the signed form timestamp -----------------------------------------------------------------------------------


def test_the_stamp_is_genuine_only_for_its_service_and_in_its_time_window():
	stamp = logic.sign_stamp("secret", 1000, "haircut")
	assert logic.check_stamp("secret", stamp, "haircut", 1010) is None
	assert logic.check_stamp("secret", stamp, "haircut", 1001) == "early"
	assert logic.check_stamp("secret", stamp, "haircut", 1000 + logic.MAX_FORM_AGE_SECONDS + 1) == "expired"
	assert logic.check_stamp("secret", stamp, "massage", 1010) == "forged"  # another service
	assert logic.check_stamp("other", stamp, "haircut", 1010) == "forged"  # another secret
	assert logic.check_stamp("secret", "1000." + "0" * 32, "haircut", 1010) == "forged"
	assert logic.check_stamp("secret", f"999.{stamp.split('.')[1]}", "haircut", 1010) == "forged"  # moved
	for broken in (None, "", "x", ".", "abc.def", "9" * 30 + ".00", 5):
		assert logic.check_stamp("secret", broken, "haircut", 1010) in ("missing", "forged")


# --- headers -----------------------------------------------------------------------------------------------------


def test_full_pages_are_on_the_site_shell_with_no_policy_of_their_own_and_framed_by_this_site_only():
	for kind in (logic.PAGE, logic.TOKEN):
		headers = logic.response_headers(kind)
		assert (
			"Content-Security-Policy" not in headers
		)  # the site's fonts, theme and scripts must load (redo PR2)
		assert headers["X-Frame-Options"] == "SAMEORIGIN"
		assert headers["X-Content-Type-Options"] == "nosniff" and headers["Referrer-Policy"] == "no-referrer"


def test_the_embed_names_the_configured_origins_never_a_wildcard_and_sends_no_frame_option():
	headers = logic.response_headers(
		logic.EMBED,
		origins=["https://shop.example", "*", "https://a.example:8443/", "javascript:x", "http://"],
	)
	policy = headers["Content-Security-Policy"]
	assert "frame-ancestors 'self' https://shop.example https://a.example:8443" in policy
	assert "*" not in policy and "javascript" not in policy
	assert "X-Frame-Options" not in headers and headers["X-Robots-Tag"].startswith("noindex")
	assert policy.endswith("frame-ancestors 'self' https://shop.example https://a.example:8443")
	assert logic.response_headers(logic.EMBED)["Content-Security-Policy"].endswith("frame-ancestors 'self'")


def test_the_embed_keeps_a_strict_policy_and_token_pages_are_never_stored():
	policy = logic.response_headers(logic.EMBED)["Content-Security-Policy"]
	assert "default-src 'none'" in policy and "script-src 'self'" in policy and "style-src 'self';" in policy
	assert "'unsafe-inline'" not in policy and "'unsafe-eval'" not in policy and "nonce" not in policy
	assert (
		"form-action 'self'" in policy and "base-uri 'none'" in policy and "img-src 'self' data:;" in policy
	)
	assert logic.response_headers(logic.TOKEN)["Cache-Control"] == "no-store"
	assert logic.response_headers(logic.PAGE)["Cache-Control"] == "private, no-cache"
	assert logic.response_headers(logic.DATA)["Cache-Control"] == "no-store"
	assert "Content-Security-Policy" not in logic.response_headers(logic.DATA)
	assert logic.response_headers(logic.SCRIPT)["Cache-Control"].startswith("public")


def test_indexing_is_allowed_only_on_the_pages_of_services_and_only_when_the_settings_say_so():
	assert "X-Robots-Tag" in logic.response_headers(logic.PAGE)
	assert "X-Robots-Tag" not in logic.response_headers(logic.PAGE, indexable=True)
	for kind in (logic.TOKEN, logic.EMBED):
		assert "X-Robots-Tag" in logic.response_headers(kind, indexable=True)


# --- the calendar ------------------------------------------------------------------------------------------------


def test_a_month_grid_starts_on_monday_ends_on_sunday_and_enables_days_with_slots():
	weeks = logic.month_grid(2027, 3, {"2027-03-15": 4}, date(2027, 3, 10))
	assert all(len(week) == 7 for week in weeks) and len(weeks) == 5
	assert weeks[0][0]["date"] == "2027-03-01" and weeks[-1][-1]["date"] == "2027-04-04"
	cells = {cell["date"]: cell for week in weeks for cell in week}
	assert cells["2027-03-15"]["enabled"] and cells["2027-03-15"]["free"] == 4
	assert (
		not cells["2027-03-16"]["enabled"] and cells["2027-03-09"]["past"] and not cells["2027-03-10"]["past"]
	)
	assert not cells["2027-04-01"]["in_month"] and not cells["2027-04-01"]["enabled"]


def test_the_grid_of_every_month_is_whole_weeks_also_for_february_and_a_month_that_starts_on_sunday():
	for year in (2026, 2027, 2028):
		for month in range(1, 13):
			weeks = logic.month_grid(year, month, {}, date(2026, 1, 1))
			assert 4 <= len(weeks) <= 6 and all(len(w) == 7 for w in weeks)
			days = [c["date"] for w in weeks for c in w]
			assert days == sorted(set(days))
			assert date.fromisoformat(days[0]).weekday() == 0
			assert [c["day"] for w in weeks for c in w if c["in_month"]] == list(
				range(1, len([c for w in weeks for c in w if c["in_month"]]) + 1)
			)


def test_month_arithmetic_and_parsing():
	assert logic.shift_month(2026, 12, 1) == (2027, 1) and logic.shift_month(2027, 1, -1) == (2026, 12)
	assert logic.shift_month(2027, 3, -15) == (2025, 12)
	assert logic.parse_month("2027-03") == (2027, 3)
	for bad in ("2027-13", "2027-3", "x", None, "2027-03-01", "0001-01"):
		assert logic.parse_month(bad) is None
	assert logic.parse_day("2027-03-28") == date(2027, 3, 28)
	assert logic.parse_day("2027-02-30") is None and logic.parse_day(5) is None


@pytest.mark.parametrize(
	"zone,year,month,hours",
	[
		(
			"Europe/Kyiv",
			2027,
			3,
			31 * 24 - 1,
		),  # the clock moves forward on 28 March: the month is one hour short
		("Europe/Kyiv", 2026, 10, 31 * 24 + 1),  # and back on 25 October: one hour long
		("America/New_York", 2027, 11, 30 * 24 + 1),
		("Asia/Tokyo", 2027, 3, 31 * 24),
		("Australia/Lord_Howe", 2027, 4, 30 * 24 + 0.5),  # a half hour change
	],
)
def test_the_range_of_a_local_month_in_a_month_with_a_clock_change(zone, year, month, hours):
	low, high = logic.month_range_utc(zone, year, month)
	assert (high - low).total_seconds() / 3600 == hours
	assert low.tzinfo is UTC


def test_slots_are_grouped_by_the_visitors_local_day_not_the_utc_day():
	slots = [{"start_utc": "2027-03-14T22:30:00Z"}, {"start_utc": "2027-03-15T09:00:00Z"}]
	days = logic.group_by_day(slots, "Europe/Kyiv")
	assert sorted(days) == ["2027-03-15"] and [s["time"] for s in days["2027-03-15"]] == ["00:30", "11:00"]
	days = logic.group_by_day(slots, "America/Los_Angeles")
	assert sorted(days) == ["2027-03-14", "2027-03-15"] and days["2027-03-14"][0]["time"] == "15:30"


def test_the_clock_change_days_group_correctly():
	forward = [{"start_utc": f"2027-03-28T{h:02d}:00:00Z"} for h in range(4)]
	days = logic.group_by_day(forward, "Europe/Kyiv")["2027-03-28"]
	assert [s["time"] for s in days] == [
		"02:00",
		"04:00",
		"05:00",
		"06:00",
	]  # 03:00 to 03:59 local does not exist
	back = [{"start_utc": f"2026-10-24T{h:02d}:30:00Z"} for h in range(20, 24)] + [
		{"start_utc": f"2026-10-25T{h:02d}:30:00Z"} for h in range(3)
	]
	days = logic.group_by_day(back, "Europe/Kyiv")
	assert sorted(days) == ["2026-10-25"] or sorted(days) == ["2026-10-24", "2026-10-25"]
	repeated = [s for s in days["2026-10-25"] if s["time"] == "03:30"]
	assert len(repeated) == 2 and {s["label"] for s in repeated} == {"03:30 (UTC+3)", "03:30 (UTC+2)"}
	assert all(s["label"] == s["time"] for s in days["2026-10-25"] if s["time"] != "03:30")


def test_the_whole_month_of_slots_every_half_hour_lands_on_the_right_days_across_a_change():
	start = datetime(2027, 2, 28, 22, 0, tzinfo=UTC)
	slots = [
		{"start_utc": (start + timedelta(minutes=30 * i)).strftime("%Y-%m-%dT%H:%M:%SZ")}
		for i in range(24 * 2 * 31)
	]
	days = logic.group_by_day(slots, "Europe/Kyiv")
	assert min(days) == "2027-03-01"
	assert len(days["2027-03-28"]) == 46 and len(days["2027-03-27"]) == 48  # a short day


# --- routes, credentials, text -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
	"rest,expected",
	[
		("", ("list", None)),
		("embed.js", ("script", None)),
		("haircut", ("service", "haircut")),
		("confirm", ("confirm", None)),
		("manage", ("manage", None)),
		("new-link", ("link", None)),
		("embed/haircut", ("embed", "haircut")),
		("my-data/download/" + "a" * 43, ("data_download", "a" * 43)),
		("my-data/erase/" + "b-_" * 10, ("data_erase", "b-_" * 10)),
		("Haircut", None),
		("a//b", None),
		("embed", ("embed_list", None)),
		("embed/Bad Slug", None),
		("my-data/download/short", None),
		("my-bookings/" + "a" * 43, ("bookings", "a" * 43)),
		("my-bookings/short", None),
		("my-bookings/" + "a" * 129, None),
		("my-bookings/" + "a" * 20 + "+/=" * 5, None),
		("my-bookings/" + "a" * 20 + "." * 5, None),
		("my-bookings/" + "a" * 20 + "%2e", None),
		("my-bookings", None),
		("my-bookings/" + "é" * 20, None),
		("my-data/other/" + "a" * 43, None),
		("haircut/extra", None),
		("../x", None),
	],
)
def test_route_matching(rest, expected):
	assert logic.match_route(rest) == expected


def test_credentials_are_only_what_the_app_issues():
	assert logic.clean_credentials("abcd2345wxyz", "A" * 43) == ("abcd2345wxyz", "A" * 43)
	for bad in (
		("", "x"),
		("x", ""),
		(None, "x"),
		("a b", "x"),
		("x", "y" * 65),
		("x'", "y"),
		("x", "<y>"),
		(5, 5),
	):
		assert logic.clean_credentials(*bad) is None, bad


def test_the_links_of_the_mails_carry_the_token_in_the_fragment_only():
	links = content.build_links("https://x.test", "book", "abc", "tok-1_")
	assert links["manage_link"] == "https://x.test/book/manage#id=abc&t=tok-1_"
	for link in links.values():
		assert "?" not in link and "#id=abc" in link
	assert content.fragment("a b", "c&d") == "#id=a%20b&t=c%26d"


def test_safe_url_allows_only_plain_web_addresses():
	assert logic.safe_url("https://example.com/terms?a=1") == "https://example.com/terms?a=1"
	for bad in (
		"javascript:alert(1)",
		"data:text/html,x",
		"//evil.test",
		"https://",
		"https://a b",
		'https://x"onclick=1',
		"",
	):
		assert logic.safe_url(bad) == "", bad


def test_duration_and_price_are_text():
	assert logic.duration_text(30, "en") == "30 min" and logic.duration_text(60, "uk") == "1 год"
	assert logic.duration_text(90, "ru") == "1 ч 30 мин" or "1" in logic.duration_text(90, "ru")
	assert logic.price_text(500, "UAH") == "500 UAH" and logic.price_text(12.5, "EUR") == "12.5 EUR"
	assert logic.price_text(0, "UAH") == "" and logic.price_text(None, None) == ""


def test_answers_are_taken_by_their_type_and_a_select_must_name_an_option():
	questions = [("q1", "Data", ""), ("q2", "Check", ""), ("q3", "Select", "Red\nBlue"), ("q4", "Check", "")]
	form = {"q_q1": " hi ", "q_q2": "on", "q_q3": "Green", "q_other": "x"}
	assert logic.answers_from_form(form, questions) == [
		{"question": "q1", "value": "hi"},
		{"question": "q2", "value": "1"},
		{"question": "q3", "value": ""},  # not an option
		{"question": "q4", "value": "0"},
	]
	assert logic.answers_from_form({"q_q3": "Blue"}, questions[2:3]) == [{"question": "q3", "value": "Blue"}]


# --- the framed list of services ---------------------------------------------------------------------------------


def test_the_framed_list_and_the_loader_without_a_slug():
	from strings import PACKAGE

	loader = (PACKAGE / "public/js/embed.js").read_text(encoding="utf-8")
	assert (
		"if (slug && !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(slug))" in loader
	)  # an empty slug is the list, a bad one nothing
	assert '"/embed" + (slug ? "/" + slug : "")' in loader
	assert 'link.href = base + (slug ? "/" + slug : "")' in loader


def test_every_link_of_the_framed_list_stays_in_the_frame():
	from strings import PACKAGE

	template = (PACKAGE / "templates/booking/list.html").read_text(encoding="utf-8")
	assert template.count('{% if embed %} target="_self"{% endif %}') == 2
	render = (PACKAGE / "pages/render.py").read_text(encoding="utf-8")
	body = render[render.index("def route_list") : render.index("def _done_view")]
	assert '"/embed" if embed else ""' in body and body.count("logic.EMBED if embed else logic.PAGE") == 2
	assert "and not embed" in body  # the framed list is never indexed
	assert 'if name in ("list", "embed_list")' in render


def test_the_framed_list_has_the_embed_headers():
	headers = logic.response_headers(logic.EMBED, origins=["https://shop.example"], indexable=True)
	assert "X-Frame-Options" not in headers and "noindex" in headers["X-Robots-Tag"]
	assert "frame-ancestors 'self' https://shop.example" in headers["Content-Security-Policy"]
