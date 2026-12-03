"""Collect every user-visible source string of the app: DocType labels, descriptions and Select options, `_()` and
`__()` strings of the Python and JavaScript files, and the `MSG_*` templates of `foss_booking/rules.py`."""

import ast
import json
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "foss_booking"
CODES = {"uk", "ru", "en"}  # language codes are shown as they are
EXTRA = {"Online Booking", "Booking Manager", "Booking Specialist"}  # the module and the roles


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


def all_strings():
	return doctype_strings() | python_strings() | js_strings() | EXTRA
