from datetime import date, datetime, time, timedelta

import pytest

from foss_booking import rules
from foss_booking.rules import RuleError

LABELS = {"duration": "Duration", "step": "Step", "buffer_before": "Before", "buffer_after": "After"}


def refused(template, function, *args, **kwargs):
	with pytest.raises(RuleError) as caught:
		function(*args, **kwargs)
	assert caught.value.template == template
	return caught.value


def t(text):
	return time.fromisoformat(text)


def test_parse_time_accepts_every_form_frappe_returns():
	assert rules.parse_time(None) is None and rules.parse_time("") is None
	assert rules.parse_time("09:30:00") == time(9, 30)
	assert rules.parse_time(timedelta(hours=17, minutes=5)) == time(17, 5)
	assert rules.parse_time(timedelta(0)) == time(0, 0)
	assert rules.parse_time(time(8, 0)) == time(8, 0)


def test_parse_date_and_datetime():
	assert rules.parse_date("2026-12-07") == date(2026, 12, 7)
	assert rules.parse_date(date(2026, 12, 7)) == date(2026, 12, 7)
	assert rules.parse_date(datetime(2026, 12, 7, 5)) == date(2026, 12, 7)
	assert rules.parse_datetime("2026-12-07 09:30:00") == datetime(2026, 12, 7, 9, 30)
	assert rules.parse_datetime(datetime(2026, 1, 1)) == datetime(2026, 1, 1)


@pytest.mark.parametrize("value", [5, 30, 90, 1440])
def test_cell_multiples_pass(value):
	rules.check_minutes("Field", value, positive=True, cell=True)


@pytest.mark.parametrize("value", [1, 7, 33, 61])
def test_a_value_off_the_cell_grid_is_refused(value):
	error = refused(rules.MSG_CELL, rules.check_minutes, "Field", value, cell=True)
	assert error.params == {"field": "Field", "cell": 5}


def test_zero_and_negative_minutes():
	rules.check_minutes("Field", 0)
	rules.check_minutes("Field", None, cell=True)
	refused(rules.MSG_POSITIVE, rules.check_minutes, "Field", 0, positive=True)
	refused(rules.MSG_NEGATIVE, rules.check_minutes, "Field", -5)


def test_service_rules_need_cell_multiples_and_a_day_that_fits():
	rules.check_service_rules(30, 30, 10, 10, LABELS)
	for args in [(33, 30, 0, 0), (30, 33, 0, 0), (30, 30, 7, 0), (30, 30, 0, 7)]:
		refused(rules.MSG_CELL, rules.check_service_rules, *args, LABELS)
	refused(rules.MSG_POSITIVE, rules.check_service_rules, 0, 30, 0, 0, LABELS)
	refused(rules.MSG_POSITIVE, rules.check_service_rules, 30, 0, 0, 0, LABELS)
	refused(rules.MSG_NEGATIVE, rules.check_service_rules, 30, 30, -5, 0, LABELS)
	refused(rules.MSG_FIT_IN_DAY, rules.check_service_rules, 1400, 30, 30, 30, LABELS)
	rules.check_service_rules(1380, 30, 30, 30, LABELS)  # exactly one day


def test_windows_may_touch_but_not_overlap():
	rules.check_windows([("Mon", t("09:00"), t("12:00")), ("Mon", t("12:00"), t("17:00"))])
	rules.check_windows([("Mon", t("09:00"), t("12:00")), ("Tue", t("11:00"), t("17:00"))])
	error = refused(
		rules.MSG_WINDOW_OVERLAP,
		rules.check_windows,
		[("Mon", t("13:00"), t("17:00")), ("Mon", t("09:00"), t("13:30"))],
	)
	assert error.params == {"first": "09:00-13:30", "second": "13:00-17:00", "day": "Mon"}


def test_the_day_label_is_translated_by_the_caller():
	error = refused(
		rules.MSG_WINDOW_OVERLAP,
		rules.check_windows,
		[("Mon", t("09:00"), t("12:00")), ("Mon", t("11:00"), t("13:00"))],
		day_label=str.upper,
	)
	assert error.params["day"] == "MON"


@pytest.mark.parametrize(
	("start", "end"), [("22:00", "02:00"), ("09:00", "09:00"), ("17:00", "09:00"), ("00:00", "00:00")]
)
def test_midnight_crossing_and_empty_windows_are_refused(start, end):
	refused(rules.MSG_WINDOW_ORDER, rules.check_windows, [("Mon", t(start), t(end))])


def test_a_window_may_end_at_midnight_of_its_day():
	rules.check_windows([("Mon", t("18:00"), t("00:00"))])
	refused(
		rules.MSG_WINDOW_OVERLAP,
		rules.check_windows,
		[("Mon", t("18:00"), t("00:00")), ("Mon", t("23:00"), t("23:30"))],
	)


def test_overrides_are_unavailable_or_windows_never_both():
	rules.check_overrides([])
	rules.check_overrides([("2027-01-04", True, None, None), ("2027-01-05", False, t("09:00"), t("12:00"))])
	rules.check_overrides([("2027-01-04", True, t("11:22"), t("11:22"))])  # times of a closed day are ignored
	refused(
		rules.MSG_UNAVAILABLE_CONFLICT,
		rules.check_overrides,
		[("2027-01-04", True, None, None), ("2027-01-04", False, t("09:00"), t("10:00"))],
	)
	refused(rules.MSG_WINDOW_TIMES, rules.check_overrides, [("2027-01-04", False, t("09:00"), None)])
	refused(
		rules.MSG_WINDOW_OVERLAP,
		rules.check_overrides,
		[("2027-01-04", False, t("09:00"), t("11:00")), ("2027-01-04", False, t("10:00"), t("12:00"))],
	)
	refused(rules.MSG_WINDOW_ORDER, rules.check_overrides, [("2027-01-04", False, t("22:00"), t("02:00"))])
	refused(rules.MSG_WINDOW_TIMES, rules.check_overrides, [("2027-01-04", False, None, None)])
	refused(rules.MSG_WINDOW_TIMES, rules.check_windows, [("Mon", None, None)])


def test_zones_are_iana_names():
	rules.check_zone("Europe/Kyiv")
	rules.check_zone("UTC")
	for name in ("Mars/Olympus", "", None, "../etc/passwd"):
		refused(rules.MSG_ZONE, rules.check_zone, name)


def test_languages_are_uk_ru_en():
	rules.check_languages(["uk", "ru", "en"])
	refused(rules.MSG_NO_LANGUAGE, rules.check_languages, [])
	refused(rules.MSG_LANGUAGE, rules.check_languages, ["uk", "de"])
	rules.check_default_language("ru", ["uk", "ru"])
	refused(rules.MSG_DEFAULT_LANGUAGE, rules.check_default_language, "en", ["uk", "ru"])
	refused(rules.MSG_LANGUAGE, rules.check_default_language, "de", ["de"])
	refused(rules.MSG_LANGUAGE, rules.check_default_language, None, ["uk"])


def test_a_collective_service_needs_two_specialists_with_one_seat_each():
	team = [("anna", 1), ("boris", 1)]
	rules.check_team(rules.COLLECTIVE, team)
	rules.check_team(rules.COLLECTIVE, [("anna", None), ("boris", 1)])  # an empty capacity counts as one
	refused(rules.MSG_TEAM_MIN, rules.check_team, rules.COLLECTIVE, [("anna", 1)])
	refused(rules.MSG_TEAM_MIN, rules.check_team, rules.COLLECTIVE, [])
	error = refused(rules.MSG_TEAM_CAPACITY, rules.check_team, rules.COLLECTIVE, [("anna", 1), ("room", 2)])
	assert error.params == {"specialist": "room", "seats": 2}


def test_other_assignments_take_any_team_and_never_the_same_specialist_twice():
	rules.check_team(rules.ROUND_ROBIN, [("anna", 1), ("room", 3)])
	rules.check_team(rules.CUSTOMER_CHOOSES, [("anna", 1)])
	rules.check_team(rules.CUSTOMER_CHOOSES, [])
	refused(rules.MSG_DUPLICATE_SPECIALIST, rules.check_team, rules.ROUND_ROBIN, [("anna", 1), ("anna", 1)])


def test_a_published_service_has_a_specialist():
	rules.check_team(rules.CUSTOMER_CHOOSES, [("anna", 1)], published=True)
	refused(rules.MSG_NO_SPECIALIST, rules.check_team, rules.CUSTOMER_CHOOSES, [], published=True)


def test_a_specialist_has_one_schedule():
	rules.check_schedule_chosen("Weekdays")
	refused(rules.MSG_NO_SCHEDULE, rules.check_schedule_chosen, None)
	refused(rules.MSG_NO_SCHEDULE, rules.check_schedule_chosen, "")


def test_time_off_ends_after_it_starts():
	start = datetime(2027, 1, 5, 10)
	rules.check_time_off([(start, start + timedelta(hours=1))])
	refused(rules.MSG_TIME_OFF_ORDER, rules.check_time_off, [(start, start)])
	refused(rules.MSG_TIME_OFF_ORDER, rules.check_time_off, [(start, start - timedelta(hours=1))])


def test_reminders_are_positive_and_unique():
	rules.check_reminders([1440, 120])
	rules.check_reminders([])
	for offsets in ([0, 120], [-5], [120, 120], [None]):
		refused(rules.MSG_REMINDER, rules.check_reminders, offsets)


def test_email_texts_have_a_known_kind_and_language_once():
	rules.check_email_texts(
		[("reminder", "uk", "S", "B"), ("reminder", "ru", "S", "B"), ("cancelled", "uk", None, None)]
	)
	refused(rules.MSG_EMAIL_KIND, rules.check_email_texts, [("welcome", "uk", "S", "B")])
	refused(rules.MSG_LANGUAGE, rules.check_email_texts, [("reminder", "de", "S", "B")])
	duplicate = [("reminder", "uk", "S", "B"), ("reminder", "uk", "S", "B")]
	error = refused(rules.MSG_EMAIL_DUPLICATE, rules.check_email_texts, duplicate)
	assert error.params == {"kind": "reminder", "language": "uk"}


def test_the_text_of_a_data_mail_must_hold_its_link():
	for kind in ("export_link", "erase_link"):
		good = ("Click {{ data_link }} now", "Hello {{ booker_name }}, open {{ data_link }}")
		rules.check_email_texts([(kind, "uk", *good)])
		for body in ("Hello", "Hello {{ confirm_link }}", "", None):
			error = refused(rules.MSG_DATA_LINK_REQUIRED, rules.check_email_texts, [(kind, "uk", "S", body)])
			assert error.params == {"kind": kind, "placeholder": "{{ data_link }}"}
	rules.check_email_texts([("reminder", "uk", "S", "no link needed")])  # the other kinds are free


@pytest.mark.parametrize(
	"origin", ["https://example.com", "http://localhost:8000", "https://a-b.example.org"]
)
def test_embed_origins_are_scheme_host_port(origin):
	rules.check_origin(origin)


@pytest.mark.parametrize(
	"origin",
	[
		"example.com",
		"https://a.example/path",
		"javascript:alert(1)",
		"https://",
		"",
		None,
		"ftp://x.org",
		"https://a.com\n",
	],
)
def test_other_origins_are_refused(origin):
	refused(rules.MSG_ORIGIN, rules.check_origin, origin)


def test_slugs_come_from_the_title():
	assert rules.make_slug("Consultation") == "consultation"
	assert rules.make_slug("Консультація 30 хв") == "konsultatsiia-30-khv"
	assert rules.make_slug("Привіт, світе!") == "pryvit-svite"
	assert rules.make_slug("Объём и ёмкость") == "obem-y-emkost"
	assert rules.make_slug("???") == "" and rules.make_slug(None) == ""


def test_slugs_are_checked():
	rules.check_slug("anna")
	rules.check_slug("deep-tissue-60")
	refused(rules.MSG_SLUG_EMPTY, rules.check_slug, "")
	for slug in ("Anna", "a b", "-a", "a--b", "a-", "a/b", "abc\n"):
		refused(rules.MSG_SLUG, rules.check_slug, slug)


def test_a_booking_ends_after_it_starts_inside_its_blocked_range():
	start = datetime(2027, 1, 4, 8)
	end = start + timedelta(minutes=30)
	rules.check_booking_times(start, end, start - timedelta(minutes=10), end + timedelta(minutes=10), 1)
	rules.check_booking_times(None, None)
	refused(rules.MSG_BOOKING_ORDER, rules.check_booking_times, start, start)
	refused(rules.MSG_BLOCKED_RANGE, rules.check_booking_times, start, end, start + timedelta(minutes=5), end)
	refused(rules.MSG_BLOCKED_RANGE, rules.check_booking_times, start, end, start, end - timedelta(minutes=5))
	refused(rules.MSG_SEAT, rules.check_booking_times, start, end, seat=0)


def test_the_engine_modes_match_the_assignments():
	assert rules.ENGINE_MODES == {
		"Customer chooses": "single",
		"Round robin": "round_robin",
		"Collective": "collective",
	}
	assert len(rules.KINDS) == 12 and rules.LANGUAGES == ("uk", "ru", "en")


def test_the_error_message_is_the_formatted_template():
	error = RuleError(rules.MSG_CELL, field="Step", cell=5)
	assert str(error) == "Step must be a multiple of 5 minutes."


PROBES = [
	"{{ frappe.db.sql('select 1') }}",
	"{{ booker_name.__class__ }}",
	"{{ booker_name|upper }}",
	"{{ booker_name() }}",
	"{{ unknown }}",
	"{% if 1 %}x{% endif %}",
	"{# note #}",
	"{{ booker_name",
	"booker_name }}",
	"{{ 7*7 }}",
	"{{ manage_link }} {{",
	"{%",
	"{{ cycler.__init__.__globals__ }}",
]


@pytest.mark.parametrize("text", PROBES)
def test_a_text_with_anything_but_the_placeholders_is_refused(text):
	refused(rules.MSG_TEMPLATE, rules.check_template, text)
	refused(rules.MSG_TEMPLATE, rules.check_email_texts, [("reminder", "uk", "Subject", text)])
	refused(rules.MSG_TEMPLATE, rules.check_email_texts, [("reminder", "uk", text, "Body")])


def test_plain_text_and_the_documented_placeholders_pass():
	rules.check_template("")
	rules.check_template(None)
	rules.check_template("Hello {{ booker_name }}, {{event_title}} at {{ start_local }}.\n{ single } is text")
	for name in rules.PLACEHOLDERS:
		rules.check_template("{{ " + name + " }}")


def test_render_text_substitutes_plain_values_in_one_pass():
	values = {"booker_name": "Anna", "event_title": "{{ manage_link }}", "manage_link": "https://x.test/m"}
	assert rules.render_text("Hi {{ booker_name }}: {{event_title}}", values) == "Hi Anna: {{ manage_link }}"
	assert rules.render_text("{{ location }}|{{ unknown }}", values) == "|{{ unknown }}"
	assert rules.render_text(None, values) == ""


def test_render_text_escapes_values_for_an_html_body_only():
	values = {"booker_name": "<b>A&B</b>"}
	assert rules.render_text("{{ booker_name }}", values, html=True) == "&lt;b&gt;A&amp;B&lt;/b&gt;"
	assert rules.render_text("{{ booker_name }}", values) == "<b>A&B</b>"


def test_times_must_be_whole_minutes():
	for value in ("09:00:30", timedelta(hours=9, seconds=5), time(9, 0, 0, 5), "11:52:53.315425"):
		with pytest.raises(RuleError) as caught:
			rules.parse_time(value)
		assert caught.value.template == rules.MSG_TIME_MINUTES


def test_counts_have_ceilings():
	refused(rules.MSG_TOO_BIG, rules.check_minutes, "F", 10**12, maximum=rules.MAX_HORIZON_DAYS)
	refused(rules.MSG_TOO_BIG, rules.check_minutes, "F", rules.MAX_NUMBER + 1)
	rules.check_minutes("F", rules.MAX_NUMBER)
	rules.check_limits({"horizon_days": 3650, "daily_limit": None}, str)
	for field, value in (("horizon_days", 10**12), ("min_notice_minutes", 10**9), ("daily_limit", 10**4)):
		refused(rules.MSG_TOO_BIG, rules.check_limits, {field: value}, str)
	for field in rules.LIMITS:
		refused(rules.MSG_NEGATIVE, rules.check_limits, {field: -1}, str)
	refused(rules.MSG_TOO_BIG, rules.check_reminders, [10**9])
	rules.check_reminders([rules.MAX_REMINDER_MINUTES])


def test_money():
	rules.check_money(None, None)
	rules.check_money(100, 100)
	rules.check_money(100, 30)
	refused(rules.MSG_NEGATIVE, rules.check_money, -1, 0)
	refused(rules.MSG_NEGATIVE, rules.check_money, 10, -1)
	refused(rules.MSG_DEPOSIT, rules.check_money, 100, 101)
	refused(rules.MSG_DEPOSIT, rules.check_money, 0, 5)


def test_the_public_address_is_one_free_slug():
	rules.check_route("book")
	rules.check_route("appointments")
	refused(rules.MSG_ROUTE_EMPTY, rules.check_route, "")
	refused(rules.MSG_SLUG, rules.check_route, "Bad Route")
	for name in ("desk", "app", "api", "assets", "files", "login", "private"):
		refused(rules.MSG_ROUTE_RESERVED, rules.check_route, name)


def test_urls_are_http_or_https():
	rules.check_url("")
	rules.check_url(None)
	rules.check_url("https://meet.example.com/room?x=1")
	rules.check_url("http://example.com")
	for url in (
		"javascript:alert(1)",
		"ftp://x.org",
		"https://",
		"https://a b.com",
		"//x.org",
		"https://a.com\n",
	):
		refused(rules.MSG_URL, rules.check_url, url)


def test_the_slug_cannot_change_after_the_first_save():
	rules.check_slug_unchanged("anna", None)
	rules.check_slug_unchanged("anna", "anna")
	refused(rules.MSG_SLUG_CHANGED, rules.check_slug_unchanged, "boris", "anna")


def test_a_specialist_of_a_collective_service_keeps_one_seat():
	rules.check_specialist_seats("anna", 3, [])
	rules.check_specialist_seats("anna", 1, ["team"])
	rules.check_specialist_seats("anna", None, ["team"])
	error = refused(rules.MSG_SPECIALIST_COLLECTIVE, rules.check_specialist_seats, "anna", 2, ["team"])
	assert error.params == {"specialist": "anna", "service": "team"}


def test_the_preview_date_stays_inside_a_safe_range():
	rules.check_preview_date(date(2026, 12, 7))
	for day in (date(9999, 12, 31), date(1, 1, 1), date(1999, 12, 31), date(2101, 1, 1)):
		refused(rules.MSG_DATE_RANGE, rules.check_preview_date, day)


def test_a_timed_status_needs_times_and_the_duration_is_not_negative():
	start = datetime(2027, 1, 4, 8)
	end = start + timedelta(minutes=30)
	for status in ("Confirmed", "Completed", "No-show"):
		refused(rules.MSG_BOOKING_TIMES, rules.check_booking_times, None, None, status=status)
		refused(rules.MSG_BOOKING_TIMES, rules.check_booking_times, start, None, status=status)
		rules.check_booking_times(start, end, status=status)
	rules.check_booking_times(None, None, status="Pending confirmation")
	rules.check_booking_times(start, end, duration=30)
	refused(rules.MSG_NEGATIVE, rules.check_booking_times, start, end, duration=-5)


def test_the_template_message_shows_the_placeholder_syntax():
	with pytest.raises(RuleError) as caught:
		rules.check_template("{{ x }}")
	assert "written like {{ name }}: booker_name," in str(caught.value)


def test_the_brand_colour_must_be_a_hex_colour_or_empty():
	rules.check_brand_colour("")
	rules.check_brand_colour(None)
	rules.check_brand_colour("#b3261e")
	rules.check_brand_colour("#ABC")
	for bad in ("red", "b3261e", "#12", "#b3261e;x", "url(x)"):
		refused(rules.MSG_COLOUR, rules.check_brand_colour, bad)


def test_the_logo_must_be_a_public_https_or_site_image_or_empty():
	rules.check_logo("")
	rules.check_logo("/files/logo.png")
	rules.check_logo("https://cdn.example.com/logo.png")
	for bad in (
		"/private/files/logo.png",
		"http://x.test/a.png",
		"javascript:alert(1)",
		"data:image/png;base64,AA",
	):
		refused(rules.MSG_LOGO, rules.check_logo, bad)


def test_a_svg_or_other_type_of_logo_and_a_big_file_are_refused_with_their_own_message():
	for bad in ("/files/logo.svg", "https://cdn.example.com/logo.svg", "/files/logo", "/files/logo.bmp"):
		refused(rules.MSG_LOGO_TYPE, rules.check_logo, bad)
	refused(rules.MSG_LOGO, rules.check_logo, "http://x.test/logo.png")
	refused(rules.MSG_LOGO_SIZE, rules.check_logo, "/files/logo.png", rules.MAX_LOGO_BYTES + 1)
	rules.check_logo("/files/logo.png", rules.MAX_LOGO_BYTES)
	rules.check_logo("/files/logo.webp", None)
