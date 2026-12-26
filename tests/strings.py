"""Collect every user-visible source string of the app: DocType labels, descriptions and Select options, `_()` and
`__()` strings of the Python and JavaScript files, and the `MSG_*` templates of `foss_booking/rules.py`."""

import ast
import json
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "foss_booking"
CODES = {"uk", "ru", "en"}  # language codes are shown as they are
EXTRA = {"Online Booking", "Booking Manager", "Booking Resource"}  # the module and the roles


def doctype_files():
	return sorted(PACKAGE.glob("online_booking/doctype/*/*.json"))


def doctype_strings():
	found = set()
	for path in doctype_files():
		meta = json.loads(path.read_text(encoding="utf-8"))
		found.add(meta["name"])
		for field in meta["fields"]:
			if field.get("hidden"):
				continue  # never shown (the DocType name that a Dynamic Link points at, internal hashes)
			found |= {field.get("label", ""), field.get("description", "")}
			if field["fieldtype"] == "Select":
				found |= {option for option in field.get("options", "").split("\n")} - CODES
	return found - {""}


def python_files():
	return sorted(PACKAGE.rglob("*.py"))


def _is_call(node, name):
	return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name


def python_strings():
	"""The first string argument of every `_()` call and the value of every `MSG_*` constant."""
	found = set()
	for path in python_files():
		for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
			if _is_call(node, "_") and node.args and isinstance(node.args[0], ast.Constant):
				found.add(node.args[0].value)
			if isinstance(node, ast.Assign) and any(
				isinstance(t, ast.Name) and t.id.startswith("MSG_") for t in node.targets
			):
				found.add(ast.literal_eval(node.value))
	return found


def js_strings():
	"""The first string argument of every `__("...")` call in the JavaScript files."""
	found = set()
	pattern = re.compile(r"""__\(\s*(["'])((?:(?!\1)[^\\]|\\.)*)\1""")
	for path in sorted(PACKAGE.rglob("*.js")):
		found |= {m.group(2) for m in pattern.finditer(path.read_text(encoding="utf-8"))}
	return found


def template_strings():
	"""The first string argument of every `_("...")` or `_('...')` in the Jinja templates of the public pages."""
	found = set()
	pattern = re.compile(r"""\b_\(\s*(["'])((?:(?!\1)[^\\]|\\.)*)\1""")
	for path in sorted(PACKAGE.glob("templates/**/*.html")):
		found |= {m.group(2) for m in pattern.finditer(path.read_text(encoding="utf-8"))}
	return found


def _load(path):
	return json.loads(path.read_text(encoding="utf-8"))


def metadata_strings():
	"""The visible words of the reports, number cards, charts, the workspace and the print formats: report names,
	card labels, chart names, workspace title, shortcut, block and header labels, and every `_("...")` of a print
	format (its words are translated into the customer's language)."""
	module = PACKAGE / "online_booking"
	found = set()
	for path in module.glob("report/*/*.json"):
		found.add(_load(path)["report_name"])
	for path in module.glob("number_card/*/*.json"):
		found.add(_load(path)["label"])
	for path in module.glob("dashboard_chart/*/*.json"):
		found.add(_load(path)["chart_name"])
	for path in module.glob("workspace/*/*.json"):
		meta = _load(path)
		found |= {meta["label"], meta["title"]}
		found |= {row["label"] for key in ("shortcuts", "number_cards", "charts") for row in meta[key]}
		for block in json.loads(meta["content"]):
			if block["type"] == "header":
				found.add(re.sub(r"<[^>]+>", "", block["data"]["text"]))
	for path in module.glob("print_format/*/*.json"):
		meta = _load(path)
		found.add(meta["name"])
		found |= {m.group(1) for m in re.finditer(r"""_\(\s*"((?:[^"\\]|\\.)*)\"""", meta["html"])}
	return found


def all_strings():
	return (
		doctype_strings() | python_strings() | js_strings() | template_strings() | metadata_strings() | EXTRA
	)


STANDARD_UK = Path(__file__).resolve().parent / "standard_uk.csv"


def csv_table(path):
	"""`{key: translation}` of a translation file with the keys of Frappe: `source`, or `source:context` for a row
	with a context."""
	import csv

	with open(path, encoding="utf-8", newline="") as handle:
		return {
			":".join(filter(None, row[:1] + row[2:3])): row[1] for row in csv.reader(handle) if len(row) > 1
		}


def translations(language):
	"""The words a site shows in `language`, as Frappe merges them: the app's file over the standard words. The app
	never repeats a word Frappe or ERPNext already translate (`test_standard_translations.py`), so the Ukrainian
	pages here need those words from `standard_uk.csv`, the Frappe 16 and ERPNext 16 values of the ones the app uses."""
	table = csv_table(STANDARD_UK) if language == "uk" else {}
	table.update(csv_table(PACKAGE / "translations" / f"{language}.csv"))
	return table


def translate(table, text, context=None):
	"""Frappe's `_()` on `table`: the row with the context first, else the plain one, else the text itself."""
	return table.get(f"{text}:{context}") or table.get(text) or text


def word(table, text):
	"""The translation of `text` in `table`: its plain row, else its first row with a context."""
	return table.get(text) or next((value for key, value in table.items() if key.startswith(f"{text}:")), "")
