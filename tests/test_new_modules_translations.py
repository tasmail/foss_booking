"""M3c: the strings of `calendars` and `privacy` are collected by the same scan as every other module, and the guest
answers exist in the three languages."""

import csv

import strings

from foss_booking.calendars import netguard
from foss_booking.privacy import logic


def translated(language):
	with open(strings.PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
		return {row[0]: row[1] for row in csv.reader(handle)}


def test_the_scan_reaches_the_new_modules_and_their_messages():
	files = {path.relative_to(strings.PACKAGE).as_posix() for path in strings.python_files()}
	assert {
		"calendars/netguard.py",
		"calendars/actions.py",
		"privacy/logic.py",
		"privacy/service.py",
	} <= files
	found = strings.python_strings()
	assert set(netguard.MESSAGES.values()) <= found and netguard.MSG_SKIPPED in found
	assert {
		logic.MSG_REQUEST_SENT,
		logic.MSG_LINK_INVALID,
		logic.MSG_ERASURE_ACCEPTED,
		logic.MSG_REFUND,
	} <= found
	assert "Test connection" in strings.js_strings()


def test_every_failure_text_and_guest_answer_is_translated_into_uk_and_ru():
	needed = set(netguard.MESSAGES.values()) | {
		netguard.MSG_UNEXPECTED,
		netguard.MSG_SKIPPED,
		logic.MSG_REQUEST_SENT,
		logic.MSG_LINK_INVALID,
		logic.MSG_ERASURE_ACCEPTED,
	}
	for language in ("uk", "ru"):
		table = translated(language)
		for text in needed:
			assert table.get(text, "").strip() and table[text] != text, (language, text)
		assert "{count}" in table[netguard.MSG_SKIPPED]


def test_the_guest_answers_keep_the_same_meaning_in_each_language():
	assert (
		"добу" in translated("uk")[logic.MSG_REQUEST_SENT]
		and "сутки" in translated("ru")[logic.MSG_REQUEST_SENT]
	)
