"""Glue between the pure rules (`foss_booking.rules`) and Frappe."""

from contextlib import contextmanager

import frappe
from frappe import _

from foss_booking.rules import RuleError, check_slug, check_slug_unchanged, make_slug


@contextmanager
def rule_errors():
	"""Turn a `RuleError` into a translated validation message (the template is a translatable source string)."""
	try:
		yield
	except RuleError as error:
		params = {
			key: _(value) if key in ("field", "scope") else value for key, value in error.params.items()
		}
		frappe.throw(_(error.template).format(**params))


def prepare_slug(doc):
	"""Fill an empty `slug` from the title and check it; it names the record, so this runs before naming and again
	on every save, where it must still equal the name."""
	with rule_errors():
		if not doc.slug:
			doc.slug = make_slug(doc.title)
		check_slug(doc.slug)
		if not doc.is_new():
			check_slug_unchanged(doc.slug, doc.name)


def label(doc, fieldname):
	"""The translated label of a field of the document, for the messages that name it."""
	return _(doc.meta.get_label(fieldname))
