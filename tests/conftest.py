"""A stub of `frappe` for the unit tests: they run without a bench, a site or Redis.

The stub module is made once, so the modules of the app that import `frappe` keep working; the autouse fixture resets its state
for every test.
"""

import sys
import types

import pytest


class _Document:
	pass


class _Db:
	def __init__(self):
		self.roles = set()

	def exists(self, doctype, name):
		return name in self.roles


class _Doc:
	def __init__(self, fake, values):
		self.fake, self.values = fake, values

	def insert(self, ignore_permissions=False):
		self.fake.db.roles.add(self.values["role_name"])
		self.fake.inserted.append(self.values)
		return self


def _make_frappe():
	fake = types.ModuleType("frappe")
	fake.db = _Db()
	fake.inserted = []
	fake.get_doc = lambda values: _Doc(fake, values)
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
	FRAPPE.inserted.clear()
	return FRAPPE
