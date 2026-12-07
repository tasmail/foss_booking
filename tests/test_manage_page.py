"""The manage page of a booking link (no site): it offers cancel and reschedule, and the 24 h sentence, only when the
server would let the booker do it (`booking_view` on a stub of Frappe, and the page's template rendered on its view).
A confirmed booking that cannot be changed here says what to do instead."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from engine.conftest import needs_tzdata
from test_pictures import base, env
from test_rental_days_endpoint import pages  # noqa: F401 - the fixture

from foss_booking.booking_core import logic
from foss_booking.engine.tz import UTC

pytestmark = needs_tzdata
NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
CONTACT = {
	"en": "Please contact the business to change or cancel this booking.",
	"uk": "Щоб змінити або скасувати цей запис, зверніться до організації.",
	"ru": "Чтобы изменить или отменить эту запись, обратитесь в организацию.",
}
POLICY = {"en": "You can cancel or reschedule up to 24 h before the start."}


def view_of(monkeypatch, pages, mode="Appointment", status="Confirmed", days=10, snapshot="", **doc_values):  # noqa: F811
	"""`booking_view` of a booking that starts in `days` days, of an Offer with a 24 h cutoff."""
	service = pages.service
	offer = SimpleNamespace(
		booking_mode=mode,
		cancel_cutoff_hours=24,
		reschedule_cutoff_hours=24,
		title="Offer",
		location_type="In person",
		location_text="Studio",
	)
	monkeypatch.setattr(service.frappe, "get_cached_doc", lambda doctype, name=None: offer)
	monkeypatch.setattr(service, "get_datetime", lambda value: value)
	monkeypatch.setattr(service, "_now_db", lambda: logic.to_db(NOW))
	monkeypatch.setattr(service, "translated", lambda doctype, name, field, lang: name)
	monkeypatch.setattr(service.send, "_translated", lambda doctype, name, field, lang: "Студія")
	monkeypatch.setattr(service, "resource_photo", lambda name: "")
	monkeypatch.setattr(service.core, "participants", lambda name: [])
	monkeypatch.setattr(service.send, "_organizer", lambda s: ("Owner", "owner@example.com"))
	monkeypatch.setattr(
		service,
		"settings",
		lambda: SimpleNamespace(business_time_zone="Europe/Kyiv", email_confirmation_hold_minutes=15),
	)
	start = logic.to_db(NOW + timedelta(days=days))
	doc = SimpleNamespace(
		name="BKG-1",
		public_id="abcd",
		status=status,
		offer="OFFER",
		start_utc=start,
		end_utc=start + timedelta(hours=3),
		duration_minutes=180,
		hold_expires_at=None,
		owner_pending_since=None,
		schedule_zone="Europe/Kyiv",
		booker_time_zone="Europe/Kyiv",
		location_snapshot=snapshot,
		resource=None,
		get=lambda name, default=None: doc_values.get(name, default),
	)
	return service.booking_view(doc, "en", token="tok")


def test_the_place_is_the_translated_place_text_until_the_owner_changes_it(monkeypatch, pages):  # noqa: F811
	assert view_of(monkeypatch, pages, snapshot="Studio")["place"] == "Студія"
	assert view_of(monkeypatch, pages, snapshot="Old office")["place"] == "Old office"


def flags(view):
	return view["can_cancel"], view["can_move"], bool(view["policy"]), view["contact"]


def test_an_appointment_far_ahead_can_be_cancelled_and_moved_and_shows_the_sentence(monkeypatch, pages):  # noqa: F811
	view = view_of(monkeypatch, pages)
	assert flags(view) == (True, True, True, False)
	assert view["policy"] == POLICY["en"]


def test_a_confirmed_rental_that_a_sales_order_took_cannot_be_changed_and_says_to_contact(monkeypatch, pages):  # noqa: F811
	view = view_of(monkeypatch, pages, mode="Rental", sales_order="SO-1", quotation="QTN-1")
	assert flags(view) == (False, False, False, True)


def test_a_confirmed_booking_of_an_order_line_cannot_be_changed_either(monkeypatch, pages):  # noqa: F811
	view = view_of(monkeypatch, pages, sales_order="SO-1")
	assert (view["can_cancel"], view["can_move"], view["contact"]) == (False, False, True)


def test_a_booking_of_a_request_can_be_cancelled_but_not_moved(monkeypatch, pages):  # noqa: F811
	view = view_of(monkeypatch, pages, quotation="QTN-1")
	assert (view["can_cancel"], view["can_move"], view["contact"]) == (True, False, False)


def test_inside_the_cutoff_nothing_can_be_changed_and_the_page_says_to_contact(monkeypatch, pages):  # noqa: F811
	view = view_of(monkeypatch, pages, days=0)
	assert (view["can_cancel"], view["can_move"], view["contact"]) == (False, False, True)


def test_a_rental_request_has_no_sentence_about_rescheduling(monkeypatch, pages):  # noqa: F811
	view = view_of(monkeypatch, pages, mode="Rental", status="Pending confirmation", quotation="QTN-1")
	assert (view["can_cancel"], view["can_move"], view["policy"], view["contact"]) == (True, False, "", False)


def test_a_cancelled_booking_has_no_contact_line(monkeypatch, pages):  # noqa: F811
	view = view_of(monkeypatch, pages, status="Cancelled")
	assert flags(view) == (False, False, True, False)


def test_the_server_and_the_page_use_the_one_rule_of_the_order():
	assert logic.order_keeps_booking("SO-1", None, False) and logic.order_keeps_booking("SO-1", "Q", True)
	assert logic.order_keeps_booking(None, "Q", True) and not logic.order_keeps_booking(None, "Q", False)
	assert not logic.order_keeps_booking(None, None, True)
	from strings import PACKAGE

	core = (PACKAGE / "booking_core" / "service.py").read_text(encoding="utf-8")
	page = (PACKAGE / "pages" / "service.py").read_text(encoding="utf-8")
	assert 'logic.order_keeps_booking(\n\t\tdoc.get("sales_order"), doc.get("quotation")' in core
	assert page.count("booking_logic.order_keeps_booking(") == 2


def manage(language, **view):
	values = {
		"public_id": "abcd",
		"token": "tok",
		"status": "Confirmed",
		"service": "Crane",
		"resource_names": [],
		"people": [],
		"rental": True,
		"until": "",
		"when": "Mon 7 Dec, 10:00",
		"when_business": "",
		"duration": "3 h",
		"number": "",
		"place": "",
		"badge": "ok",
		"status_text": "Confirmed",
		"can_cancel": False,
		"can_move": False,
		"can_calendar": True,
		"policy": "",
		"contact": False,
		"slug": "crane",
		**view,
	}
	context = {**base(language), "mode": "manage", "view": values, "action": "", "values": {}}
	return env(language).get_template("booking/token.html").render(**context)


@pytest.mark.parametrize("language", ["en", "uk", "ru"])
def test_the_page_of_a_booking_that_cannot_be_changed_has_no_buttons_and_the_contact_line(language):
	html = manage(language, contact=True)
	assert CONTACT[language] in html
	assert 'value="cancel"' not in html and 'value="reschedule"' not in html and "fb-note" in html


@pytest.mark.parametrize("language", ["en", "uk", "ru"])
def test_the_page_of_a_booking_that_can_be_cancelled_has_the_button_and_no_contact_line(language):
	html = manage(language, can_cancel=True, can_move=True, policy="You can cancel or reschedule.")
	assert 'value="cancel"' in html and 'value="reschedule"' in html
	assert CONTACT[language] not in html and "You can cancel or reschedule." in html
	no_sentence = manage(language, can_cancel=False, can_move=False, policy="You can cancel or reschedule.")
	assert "You can cancel or reschedule." not in no_sentence
