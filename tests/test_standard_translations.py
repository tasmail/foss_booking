"""The app only fills the gaps of the Ukrainian translation: no row of `uk.csv` gives a word for a source string (with
its context) that Frappe or ERPNext already translate, since a translation applies to the whole site. A word that must
differ on a booking screen carries a context (a DocType label: the DocType name) instead. `standard_uk.csv`, the
standard words the tests of the pages read, must equal the upstream ones.

The upstream catalogues come from the installed apps on a bench, else from `UPSTREAM_UK_PO` (paths separated by
`os.pathsep`, set by CI); without either the test is skipped."""

import os
from pathlib import Path

import pytest
from strings import PACKAGE, STANDARD_UK, csv_table


def upstream_catalogues():
	if os.environ.get("UPSTREAM_UK_PO"):
		return [Path(path) for path in os.environ["UPSTREAM_UK_PO"].split(os.pathsep)]
	try:
		import erpnext
		import frappe
	except ImportError:
		return []
	return [Path(app.__file__).parent / "locale" / "uk.po" for app in (frappe, erpnext)]


def upstream_table():
	babel = pytest.importorskip("babel.messages.pofile")
	paths = upstream_catalogues()
	if not paths:
		pytest.skip("no Frappe or ERPNext catalogue")
	table = {}
	for path in paths:
		with open(path, "rb") as handle:
			for message in babel.read_po(handle):
				if message.id and isinstance(message.id, str) and message.string and not message.fuzzy:
					table[message.id + (f":{message.context}" if message.context else "")] = message.string
	return table


def test_the_app_never_overrides_a_standard_ukrainian_word():
	upstream = upstream_table()
	ours = csv_table(PACKAGE / "translations" / "uk.csv")
	assert sorted(ours.keys() & upstream.keys()) == []
	standard = csv_table(STANDARD_UK)
	assert {key: upstream.get(key) for key in standard} == standard
