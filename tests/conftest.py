"""A stub of `frappe` for the unit tests: they run without a bench, a site or Redis.

The stub module is made once, so the modules of the app that import `frappe` keep working; the autouse fixture resets its state
for every test. Tests put the data a query would return into `frappe.rows`, `frappe.values` and `frappe.docs`.
"""

import sys
import types

import pytest
from helpers import Meta, Row

TABLES = {
	"weekly",
	"overrides",
	"closed_days",
	"time_off",
	"resources",
	"languages_offered",
	"reminder_offsets",
	"embed_allowed_origins",
	"resource_rows",
	"calendar_connections",
}


class _Document:
	"""The base of the controllers: keyword values become attributes, a missing table is an empty list."""

	meta = Meta()

	def __init__(self, *args, **values):
		self.flags = Row()
		self.__dict__.update(values)

	def __getattr__(self, name):
		return [] if name in TABLES else None

	def get(self, name, default=None):
		return self.__dict__.get(name, default)

	def set(self, name, value):
		self.__dict__[name] = value

	def append(self, table, row):
		self.__dict__.setdefault(table, []).append(Row(row))

	def get_doc_before_save(self):
		return self.__dict__.get("_before")

	def has_value_changed(self, field):
		return bool(self.__dict__.get("_changed", {}).get(field))

	def is_new(self):
		return bool(self.__dict__.get("_new"))

	def save(self, ignore_permissions=False):
		FRAPPE.saved.append(self)


class ValidationError(Exception):
	pass


class _Db:
	def __init__(self, fake):
		self.fake = fake
		self.roles = set()

	def exists(self, doctype, name):
		return name in self.roles

	def get_value(self, doctype, name, field):
		if isinstance(
			field, (list, tuple)
		):  # a tuple of the values, None when none is set (no such document)
			found = tuple(self.fake.values.get((doctype, name, one)) for one in field)
			return found if any(value is not None for value in found) else None
		return self.fake.values.get((doctype, name, field))

	def get_single_value(self, doctype, field):
		return self.fake.values.get((doctype, doctype, field))

	def set_single_value(self, doctype, field, value):
		self.fake.values[(doctype, doctype, field)] = value

	def escape(self, value):
		return "'" + str(value) + "'"

	def sql(self, query, values=None):
		"""Only the named lock of the demo is asked here: it is free (`frappe.locked` says who holds it)."""
		if "get_lock" in query:
			return [[0 if self.fake.locked else 1]]
		return [[1 if self.fake.locked else None]]

	def get_default(self, key):
		return self.fake.defaults.get(key)

	def set_default(self, key, value):
		self.fake.defaults[key] = value


class _Doc:
	def __init__(self, fake, values):
		self.fake, self.values = fake, values

	def insert(self, ignore_permissions=False):
		if "role_name" in self.values:
			self.fake.db.roles.add(self.values["role_name"])
		self.fake.inserted.append(self.values)
		return self


def _make_frappe():
	fake = types.ModuleType("frappe")
	fake.db = _Db(fake)
	fake.PermissionError = type("PermissionError", (Exception,), {})
	fake.ValidationError = ValidationError
	fake.session = types.SimpleNamespace(user="Administrator")
	fake.local = types.SimpleNamespace(lang="en")
	fake.translated = {}
	fake.inserted, fake.saved, fake.rows, fake.values, fake.docs = [], [], {}, {}, {}
	fake.defaults = {}
	fake.locked = False
	fake.roles = []
	fake.apps = []
	fake.get_installed_apps = lambda: fake.apps

	def throw(message, exc=None):
		raise (exc or ValidationError)(message)

	def get_doc(arg, name=None):
		if isinstance(arg, dict):
			return _Doc(fake, arg)
		return fake.docs[(arg, name or arg)]

	def get_all(doctype, **kwargs):
		rows = fake.rows.get(doctype, [])
		return [row[kwargs["pluck"]] for row in rows] if kwargs.get("pluck") else rows

	fake._ = lambda text, lang=None, context=None: fake.translated.get(text, text)
	fake.msgprint = lambda *a, **k: None
	fake.throw = throw
	fake.whitelist = lambda *args, **kwargs: lambda function: function
	fake.get_roles = lambda user=None: fake.roles
	fake.get_doc = get_doc
	fake.get_single = lambda doctype: fake.docs[(doctype, doctype)]
	fake.get_cached_doc = fake.get_single
	fake.get_all = get_all
	model = types.ModuleType("frappe.model")
	document = types.ModuleType("frappe.model.document")
	document.Document = _Document
	model.document = document
	fake.model = model
	sys.modules.update({"frappe": fake, "frappe.model": model, "frappe.model.document": document})
	return fake


FRAPPE = _make_frappe()


@pytest.fixture(autouse=True)
def frappe():
	FRAPPE.db.roles.clear()
	for name in ("inserted", "saved", "roles", "apps"):
		getattr(FRAPPE, name).clear()
	for name in ("rows", "values", "docs", "translated", "defaults"):
		getattr(FRAPPE, name).clear()
	FRAPPE.session.user = "Administrator"
	FRAPPE.local.lang = "en"
	FRAPPE.locked = False
	FRAPPE.db.__dict__.pop("sql", None)  # a test that set its own query answer without monkeypatch
	return FRAPPE
