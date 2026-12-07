"""The mail texts as Email Template records (`notify/templates.py`): the golden HTML of every kind in uk, ru and en
(the content Frappe puts into its standard wrapper), the names, the buttons, the escaping of every value, the edited
texts of the earlier table and the shipped fallback of a data mail. No Frappe: the template is rendered like Frappe
renders it (sandboxed Jinja, no autoescape). Set UPDATE_GOLDEN=1 to rewrite the golden files after a wanted change."""

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from mail_sample import mail, render_template, sample_context, sample_mail

from foss_booking.default_texts import TEXTS
from foss_booking.notify import templates, wording
from foss_booking.rules import KINDS, LANGUAGES

GOLDEN = Path(__file__).parent / "golden" / "mail"
CASES = [(kind, language) for kind in KINDS for language in LANGUAGES]


@pytest.mark.parametrize(("kind", "language"), CASES)
def test_the_rendered_template_of_every_kind_and_language_is_the_golden_file(kind, language):
	subject, html = sample_mail(kind, language)
	text = f"Subject: {subject}\n\n{html}"
	path = GOLDEN / f"{kind}.{language}.html"
	if os.environ.get("UPDATE_GOLDEN"):
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(text, encoding="utf-8")
	assert text == path.read_text(encoding="utf-8")
	assert "{{" not in text and "{%" not in text  # every value of the shipped template is filled


def test_there_are_48_templates_named_by_kind_and_language():
	made = templates.missing_templates([])
	names = [name for name, _subject, _html in made]
	assert len(made) == 48 == len(set(names)) and len(KINDS) == 16
	assert names[0] == "Booking: confirmation (uk)" and "Booking: rental_expired (en)" in names
	assert all(name == templates.template_name(*name[9:-1].split(" (")) for name in names)
	assert templates.missing_templates(names) == []
	rest = templates.missing_templates([n for n in names if n != "Booking: reminder (ru)"])
	assert rest == [("Booking: reminder (ru)", *templates.default_template("reminder", "ru"))]


def test_an_unknown_kind_is_refused_and_an_unknown_language_falls_back_to_english():
	with pytest.raises(ValueError, match="unknown kind"):
		templates.build("newsletter", "en", "S", "B")
	assert templates.default_template("reminder", "de") == templates.default_template("reminder", "en")


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_buttons_of_each_kind(language):
	label = wording.STRINGS[language]["button"]
	assert mail("confirm_link", language).buttons == {
		label["confirm"]: sample_context("confirm_link", language)["confirm_link"]
	}
	full = {label["manage"], label["cancel"], label["reschedule"]}
	for kind in ("confirmation", "reminder", "rescheduled", "manage_link"):
		assert set(mail(kind, language).buttons) == full, kind
	assert set(mail("rental_received", language).buttons) == {label["manage"], label["cancel"]}
	assert set(mail("export_link", language).buttons) == {label["export"]}
	assert set(mail("erase_link", language).buttons) == {label["erase"]}
	assert set(mail("owner_rental_new", language).buttons) == {label["desk"]}
	for kind in (
		"owner_new",
		"owner_cancelled",
		"owner_update",
		"owner_attention",
		"cancelled",
		"rental_declined",
	):
		assert not mail(kind, language).buttons, kind


def test_a_reminder_without_a_token_has_only_the_manage_button():
	built = mail("reminder", token=None)
	assert set(built.buttons) == {"Manage booking"} and "t=" not in built.buttons["Manage booking"]


def test_the_staff_mails_carry_no_link_of_the_booker():
	for kind in ("owner_new", "owner_cancelled", "owner_update", "owner_rental_new"):
		assert "manage#id" not in mail(kind).html and "confirm#id" not in mail(kind).html


def test_the_data_mails_have_no_summary_and_the_booking_mails_have_one():
	assert not mail("export_link").rows and not mail("erase_link").rows
	for kind in set(KINDS) - templates.DATA_KINDS:
		assert mail(kind).rows["Booking number"] == "x7k2-m9qa-4wzd", kind


def test_the_policy_line_only_in_the_customer_mails_of_an_appointment():
	assert "You can cancel or reschedule up to 24 h before the start." in mail("confirmation").text
	assert "You can cancel" not in mail("confirmation", rental=True).text
	assert "You can cancel" not in mail("owner_new").text and "You can cancel" not in mail("cancelled").text


def test_the_summary_shows_the_business_zone_only_when_the_wall_time_differs():
	start = datetime(2027, 3, 1, 8, 0, tzinfo=timezone.utc)
	common = {"service": "S", "resources": ("R",), "start": start, "end": start + timedelta(hours=1)}
	differs = {
		r[0]: r[1]
		for r in wording.summary_rows(
			"en", booker_zone="Europe/London", business_zone="Europe/Kyiv", **common
		)
	}
	same = {
		r[0]: r[1]
		for r in wording.summary_rows("en", booker_zone="Europe/Kyiv", business_zone="Europe/Kyiv", **common)
	}
	assert differs["Time in our zone"].endswith("10:00 (Kyiv, UTC+2)") and differs["Date and time"].endswith(
		"08:00 (London, UTC+0)"
	)
	assert "Time in our zone" not in same and same["Date and time"].endswith("(Kyiv, UTC+2)")
	two = wording.summary_rows(
		"en", booker_zone="", business_zone="", **{**common, "resources": ("A", "B", "")}
	)
	assert ("Resources", "A, B", "") in two


def test_only_an_https_video_room_is_a_link():
	start = datetime(2027, 3, 1, 8, 0, tzinfo=timezone.utc)
	common = {
		"service": "S",
		"resources": (),
		"start": start,
		"end": start,
		"booker_zone": "UTC",
		"business_zone": "UTC",
	}
	room = "https://meet.example/x"
	rows = wording.summary_rows("en", place=room, video_link=room, **common)
	assert ("Place", room, room) in rows
	plain = wording.summary_rows("en", place="http://x", video_link="http://x", **common)
	assert ("Place", "http://x", "") in plain


HOSTILE = '{{ 7*7 }} {% if 1 %}x{% endif %} <script>alert(1)</script> "><img src=x onerror=alert(2)>'


def test_a_value_is_never_markup_and_never_evaluated():
	subject, html = sample_mail(
		"confirmation", "en", template=("Hi {{ booker_name }}", "<p>{{ booker_name }}</p>"), booker=HOSTILE
	)
	assert "<script" not in html and "<img" not in html and "&lt;script&gt;" in html
	assert "49" not in html and "{{ 7*7 }}" in html and "{% if 1 %}" in html
	assert subject == "Hi " + HOSTILE  # the subject is the plain text, one line


def test_a_typed_address_in_a_value_is_never_a_link():
	built = mail("confirmation", booker="Pay now https://evil.example/pay?a=1&b=2")
	assert 'href="https://evil' not in built.html and "https://evil.example/pay?a=1&amp;b=2" in built.html


def test_a_subject_cannot_carry_a_line_end_from_a_value_or_the_owner():
	name = "Anna\r\nBcc: evil@x.test"
	subject, _html = sample_mail(
		"confirmation", template=("Hello {{ booker_name }}\r\nX: y", "b"), booker=name
	)
	assert "\r" not in subject and "\n" not in subject and subject == "Hello Anna Bcc: evil@x.test X: y"


def test_the_escaping_keeps_numbers_and_markup_as_they_are():
	from markupsafe import Markup

	assert templates.escaped(3) == 3 and templates.escaped(None) is None
	assert templates.escaped(Markup("<b>x</b>")) == "<b>x</b>"
	assert templates.escaped(("<", ["&"])) == ("&lt;", ["&amp;"])


def test_the_context_of_a_rental_has_no_reschedule_link_and_no_policy_and_only_the_owner_gets_the_desk():
	links = {"cancel_link": "c", "reschedule_link": "r"}
	rental = templates.context("confirmation", {}, links, rental=True, policy="P", desk_link="d")
	assert rental["reschedule_link"] == "" and rental["cancel_link"] == "c" and rental["policy"] == ""
	assert (
		rental["desk_link"] == ""
		and templates.context("owner_rental_new", {}, desk_link="d")["desk_link"] == "d"
	)
	assert templates.context("confirmation", {}, links, policy="P")["reschedule_link"] == "r"


def test_an_edited_text_of_the_earlier_table_keeps_its_words():
	body = "Hi {{ booker_name }} <b>&</b>,\nyour {{ specialist }} waits.\n\nOpen {{ manage_link }}\n\n{{ business_name }}"
	subject, html = templates.build("confirmation", "en", " Mine {{ event_title }} ", body)
	assert subject == "Mine {{ event_title }}"
	assert "<p>Hi {{ booker_name }} &lt;b&gt;&amp;&lt;/b&gt;,<br>\nyour {{ specialist }} waits.</p>" in html
	assert '<a href="{{ manage_link }}">{{ manage_link }}</a>' in html
	assert html.rstrip().endswith("<p>{{ business_name }}</p>")  # the signature stays last
	assert "{% for label, value, href in summary %}" in html and "btn btn-primary" in html
	_s, out = templates.render(subject, html, sample_context("confirmation", "en"), render_template)
	assert "your Sam Carter waits." in out and "{{" not in out


@pytest.mark.parametrize(
	("subject", "body", "edited"),
	[
		(*TEXTS["uk"]["reminder"], False),
		(
			TEXTS["uk"]["reminder"][0],
			TEXTS["uk"]["reminder"][1].replace("\n\n", "\n\n  "),
			False,
		),  # spaces only
		("", "x", False),  # never used: the shipped text was sent
		("S", " ", False),
		("Mine", TEXTS["uk"]["reminder"][1], True),
		(TEXTS["uk"]["reminder"][0], "Mine", True),
	],
)
def test_only_an_edited_row_counts_as_edited(subject, body, edited):
	assert templates.is_edited("reminder", "uk", subject, body) is edited


def test_a_row_of_an_unknown_language_counts_as_edited():
	assert templates.is_edited("reminder", "de", "S", "B")


def test_a_data_mail_whose_edited_text_lost_the_link_falls_back_to_the_shipped_one():
	subject, html = sample_mail("export_link", "en", template=("Data", "<p>No link here</p>"))
	assert subject == TEXTS["en"]["export_link"][0] and "my-data/download/preview" in html
	kept = sample_mail("export_link", "en", template=("Data", "<p>{{ data_link }}</p>"))
	assert kept[0] == "Data"


def test_the_header_colour_follows_the_kind():
	assert templates.indicator("confirmation") == "green" and templates.indicator("cancelled") == "red"
	assert templates.indicator("owner_attention") == "orange" and templates.indicator("reminder") == "blue"


def test_the_calendar_description_is_the_subject_and_the_summary():
	assert templates.plain_summary("S", [("A", "1", ""), ("B", "2", "h")]) == "S\nA: 1\nB: 2"


def test_text_to_html_skips_empty_paragraphs():
	assert templates.text_to_html("a\r\n\r\n\n\nb\nc") == "<p>a</p>\n<p>b<br>\nc</p>\n"
	assert templates.text_to_html(None) == ""


@pytest.mark.parametrize(
	("cancel", "move", "expected"),
	[
		(24, 24, "You can cancel or reschedule up to 24 h before the start."),
		(0, 0, "You can cancel or reschedule until the booking starts."),
		(48, 0, "You can cancel up to 48 h before the start and reschedule until the booking starts."),
		(0, 6, "You can cancel until the booking starts and reschedule up to 6 h before the start."),
		(None, 5, ""),
	],
)
def test_the_policy_line_from_the_cutoffs(cancel, move, expected):
	assert wording.policy_line("en", cancel, move) == expected


def test_the_address_of_the_main_button_is_also_text_for_the_plain_part():
	"""Frappe derives the text part from the HTML and keeps only the words of a link: the address is shown as text."""
	for kind, variable in (("confirm_link", "confirm_link"), ("confirmation", "manage_link")):
		_subject, html = sample_mail(kind, "uk")
		link = sample_context(kind, "uk")[variable].replace("&", "&amp;")
		assert f"Якщо кнопка не працює, відкрийте цю адресу: {link}</p>" in html, kind
	assert mail("cancelled").html.count('text-muted">If the button') == 0


def test_a_data_mail_shows_its_link_as_text_once_and_has_its_button():
	built = mail("export_link")
	link = sample_context("export_link", "en")["data_link"]
	assert "If the button" not in built.html and built.buttons == {"Download my data": link}
	assert built.text.count(link) == 1  # the sentence of the shipped text; the button's address is not text


def test_a_template_that_fails_to_render_is_replaced_by_the_shipped_one_and_reported():
	errors = []
	broken = ("Mine", "<p>{{ manage_link.nope() }}</p>")
	subject, html = sample_mail("confirmation", "en", template=broken, on_error=errors.append)
	assert subject == TEXTS["en"]["confirmation"][0] and "Manage booking" in html
	assert len(errors) == 1
	assert (
		sample_mail("confirmation", "en", template=broken)[0] == subject
	)  # no reporter: still the shipped mail


def test_every_shipped_template_names_its_values_in_a_comment_that_is_not_rendered():
	for _name, _subject, html in templates.missing_templates([]):
		assert html.startswith(templates.HELP)
		for name in ("booker_name", "manage_link", "summary", "policy"):
			assert name in templates.HELP
	assert (
		"{#" not in sample_mail("confirmation", "en")[1]
		and "Values of this mail" not in sample_mail("reminder")[1]
	)


def test_a_failed_template_leaves_no_message_for_the_guest_and_the_log_names_the_document(
	frappe, monkeypatch
):
	"""`frappe.render_template` throws: the message (the template source and a traceback) would go back to the guest in
	the JSON answer of the booking page. The sender removes it and writes the Error Log row with the Booking name."""
	from foss_booking.notify import send

	frappe.local.message_log = []
	logged = []

	def throwing(source, context):
		if "nope" in source:
			frappe.local.message_log.append({"message": "<pre>template source and traceback</pre>"})
			raise frappe.ValidationError("Jinja Template Error")
		return render_template(source, context)

	monkeypatch.setattr(frappe, "render_template", throwing, raising=False)
	monkeypatch.setattr(frappe, "clear_last_message", lambda: frappe.local.message_log.pop(), raising=False)
	monkeypatch.setattr(frappe, "log_error", lambda **kwargs: logged.append(kwargs), raising=False)
	monkeypatch.setattr(send, "_template", lambda kind, language: ("Mine", "<p>{{ manage_link.nope() }}</p>"))
	subject, html = send.render("confirmation", "en", sample_context("confirmation", "en"), "BKG-1")
	assert subject == TEXTS["en"]["confirmation"][0] and "Manage booking" in html
	assert frappe.local.message_log == []
	assert len(logged) == 1 and "Booking: confirmation (en) BKG-1" in logged[0]["message"]


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("kind", sorted(templates.MANAGE_KINDS - {"reminder", "manage_link"}))
def test_the_manage_button_of_every_mail_with_a_token_opens_the_booking(kind, language):
	"""The confirmation after an approval was sent with `/manage#id=..` only and opened "send me a new link": every
	kind with a manage button carries `&t=<token>` in its link when the sender holds a token."""
	label = wording.words(language)["button"]["manage"]
	built = mail(kind, language, token="tok-1")
	assert built.buttons[label].endswith("/book/manage#id=x7k2m9qa4wzd&t=tok-1")
	assert "&t=tok-1" in built.html.replace("&amp;", "&")


def test_a_confirmation_without_a_token_gets_a_new_one_and_no_other_mail_does():
	from foss_booking.engine.tokens import verify_token
	from foss_booking.notify import content, send

	doc = SimpleNamespace(name="BKG-1")
	fresh, token_hash = send._booker_token(doc, "confirmation", content.BOOKER, None)
	assert verify_token(fresh, token_hash)
	for kind in ("reminder", "cancelled", "rental_declined", "owner_new"):  # no new token for these
		assert send._booker_token(doc, kind, content.BOOKER, None) == (None, None)
	assert send._booker_token(doc, "confirmation", content.STAFF, None) == (
		None,
		None,
	)  # no link in a staff mail
	assert send._booker_token(doc, "confirmation", content.BOOKER, "held") == (
		"held",
		None,
	)  # a held one is kept


def sent_confirmation(frappe, monkeypatch, queued):
	"""Runs `_send_audience` of a confirmation to the booker without a token, the queue answering `queued` (a row or
	None); returns the result, the `set_value` calls, the tokens of the links and the `live_link` flags of the queued mails."""
	from foss_booking.notify import content, send

	writes, links, live = [], [], []
	monkeypatch.setattr(
		frappe.db, "set_value", lambda *args, **kwargs: writes.append((args, kwargs)), raising=False
	)
	monkeypatch.setattr(
		frappe,
		"utils",
		SimpleNamespace(get_url=lambda: "https://example.com", get_datetime=lambda value: value),
		raising=False,
	)
	offer = SimpleNamespace(
		booking_mode="Appointment", cancel_cutoff_hours=24, reschedule_cutoff_hours=24, contact_email=None
	)
	monkeypatch.setattr(frappe, "get_cached_doc", lambda doctype, name=None: offer, raising=False)
	monkeypatch.setattr(send, "_participants", lambda name, only=None: [])
	monkeypatch.setattr(send, "_within_rate_limit", lambda doc, settings: True)
	monkeypatch.setattr(send, "_translated", lambda doctype, name, field, language: "Title")
	monkeypatch.setattr(send, "business_name", lambda settings: "Acme")
	monkeypatch.setattr(send, "_summary", lambda *args: [])
	monkeypatch.setattr(send, "_calendar_file", lambda *args: None)
	monkeypatch.setattr(send, "render", lambda kind, lang, context, reference="": ("Subject", "<p>x</p>"))
	monkeypatch.setattr(send, "_queue", lambda *args: live.append(args[-1]) or queued)
	real = content.build_links
	monkeypatch.setattr(content, "build_links", lambda *args: links.append(args[-1]) or real(*args))
	start = datetime(2027, 3, 1, 8, 0)
	doc = SimpleNamespace(
		name="BKG-1",
		offer="OFF-1",
		public_id="x7k2m9qa4wzd",
		erasure_status=None,
		booker_email="anna@example.com",
		booker_name="Anna",
		booker_language="en",
		booker_time_zone="UTC",
		booker_email_hash=None,
		schedule_zone="UTC",
		status="Confirmed",
		hold_expires_at=None,
		owner_pending_since=None,
		start_utc=start,
		end_utc=start + timedelta(minutes=30),
		location_snapshot="",
		get=lambda name: None,
	)
	settings = SimpleNamespace(
		languages_offered=[],
		default_language="en",
		business_time_zone="UTC",
		public_route="book",
		contact_email="",
	)
	result = send._send_audience(doc, settings, "confirmation", content.BOOKER, None)
	return result, writes, links, live


def test_the_new_token_of_a_confirmation_is_stored_once_the_mail_is_queued(frappe, monkeypatch):
	from foss_booking.engine.tokens import verify_token

	result, writes, links, live = sent_confirmation(frappe, monkeypatch, SimpleNamespace(name="EQ-1"))
	assert result == ["EQ-1"] and live == [True]  # a mail with a live link is redacted after it is sent
	((args, kwargs),) = writes
	assert args[:3] == ("Booking", "BKG-1", "token_hash") and kwargs == {"update_modified": False}
	assert links[0] and verify_token(links[0], args[3])  # the mail carries the token whose hash is stored


def test_a_confirmation_that_queues_nothing_leaves_the_old_link_alive(frappe, monkeypatch):
	result, writes, _links, _live = sent_confirmation(frappe, monkeypatch, None)
	assert result == [] and writes == []
