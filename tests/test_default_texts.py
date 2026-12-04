import re

from foss_booking.default_texts import TEXTS, missing_texts
from foss_booking.rules import KINDS, LANGUAGES, PLACEHOLDERS, check_template

PLACEHOLDER = re.compile(r"\{\{ ([a-z_]+) \}\}")
KNOWN = set(PLACEHOLDERS)


def test_every_language_has_all_kinds_with_a_subject_and_a_body():
	assert set(TEXTS) == set(LANGUAGES)
	for language in LANGUAGES:
		assert set(TEXTS[language]) == set(KINDS) and len(KINDS) == 12
		for subject, body in TEXTS[language].values():
			assert subject.strip() and body.strip()


def test_placeholders_are_known_and_the_links_are_where_they_belong():
	for language in LANGUAGES:
		for kind, (subject, body) in TEXTS[language].items():
			names = set(PLACEHOLDER.findall(subject + body))
			assert names <= KNOWN, (language, kind, names - KNOWN)
			assert "{%" not in body and body.count("{{") == body.count("}}")
		# the designed mail carries the date, the place and the buttons: the shipped texts of the booking kinds are a
		# greeting and one sentence, without an address, a date or a place; only the data links keep their address
		for kind in ("confirmation", "reminder", "cancelled", "rescheduled", "manage_link", "confirm_link"):
			body = TEXTS[language][kind][1]
			assert not {"manage_link", "confirm_link", "start_local", "location"} & set(
				PLACEHOLDER.findall(body)
			)
			# greeting, sentence, signature; the confirmation has no sentence: its headline already says it
			assert body.count("\n") == (2 if kind == "confirmation" else 4)
		for kind in ("export_link", "erase_link"):
			assert "{{ data_link }}" in TEXTS[language][kind][1]


def test_every_default_passes_the_template_check():
	for language in LANGUAGES:
		for subject, body in TEXTS[language].values():
			check_template(subject)
			check_template(body)


def test_texts_carry_no_app_name_zone_abbreviation_or_address():
	for language in LANGUAGES:
		for subject, body in TEXTS[language].values():
			text = subject + body
			assert "@" not in text and "IST" not in text and "foss" not in text.lower()


def test_the_languages_differ_in_their_own_script():
	assert "Ваш запис підтверджено" == TEXTS["uk"]["confirmation"][0]
	assert "Ваша запись подтверждена" == TEXTS["ru"]["confirmation"][0]
	assert "Your booking is confirmed" == TEXTS["en"]["confirmation"][0]


def test_only_the_missing_pairs_are_returned():
	assert len(missing_texts([])) == 36
	have = [(kind, language) for language in LANGUAGES for kind in KINDS]
	assert missing_texts(have) == []
	rest = missing_texts([pair for pair in have if pair != ("reminder", "ru")])
	assert rest == [("reminder", "ru", *TEXTS["ru"]["reminder"])]
