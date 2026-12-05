import re

from foss_booking.default_texts import TEXTS
from foss_booking.rules import KINDS, LANGUAGES, PLACEHOLDERS

PLACEHOLDER = re.compile(r"\{\{ ([a-z_]+) \}\}")
KNOWN = set(PLACEHOLDERS)


def test_every_language_has_all_kinds_with_a_subject_and_a_body():
	assert set(TEXTS) == set(LANGUAGES)
	for language in LANGUAGES:
		assert set(TEXTS[language]) == set(KINDS) and len(KINDS) == 16
		for subject, body in TEXTS[language].values():
			assert subject.strip() and body.strip()


def test_placeholders_are_known_and_the_links_are_where_they_belong():
	for language in LANGUAGES:
		for kind, (subject, body) in TEXTS[language].items():
			names = set(PLACEHOLDER.findall(subject + body))
			assert names <= KNOWN, (language, kind, names - KNOWN)
			assert "{%" not in body and body.count("{{") == body.count("}}")
		# the template carries the date, the place and the buttons: the shipped texts of the booking kinds are a
		# greeting and one sentence, without an address, a date or a place; only the data links keep their address
		for kind in ("confirmation", "reminder", "cancelled", "rescheduled", "manage_link", "confirm_link"):
			body = TEXTS[language][kind][1]
			assert not {"manage_link", "confirm_link", "start_local", "location"} & set(
				PLACEHOLDER.findall(body)
			)
			# greeting, sentence, signature; the confirmation has no sentence: its subject (the header) says it
			assert body.count("\n") == (2 if kind == "confirmation" else 4)
		for kind in ("export_link", "erase_link"):
			assert "{{ data_link }}" in TEXTS[language][kind][1]


def test_every_default_uses_only_plain_placeholders():
	"""The shipped texts are the seed of the Email Templates: plain words and `{{ name }}` values, no Jinja logic."""
	for language in LANGUAGES:
		for subject, body in TEXTS[language].values():
			rest = PLACEHOLDER.sub("", subject + body)
			assert not any(mark in rest for mark in ("{{", "}}", "{%", "%}", "{#", "#}"))


def test_texts_carry_no_app_name_zone_abbreviation_or_address():
	for language in LANGUAGES:
		for subject, body in TEXTS[language].values():
			text = subject + body
			assert "@" not in text and "IST" not in text and "foss" not in text.lower()


def test_the_languages_differ_in_their_own_script():
	assert "Ваш запис підтверджено" == TEXTS["uk"]["confirmation"][0]
	assert "Ваша запись подтверждена" == TEXTS["ru"]["confirmation"][0]
	assert "Your booking is confirmed" == TEXTS["en"]["confirmation"][0]
