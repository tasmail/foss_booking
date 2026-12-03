"""Glue between the pure rules (`foss_booking.rules`) and Frappe."""

from contextlib import contextmanager

import frappe
from frappe import _

from foss_booking.rules import RuleError, check_slug, make_slug


@contextmanager
def rule_errors():
	"""Turn a `RuleError` into a translated validation message (the template is a translatable source string)."""
	try:
		yield
	except RuleError as error:
		frappe.throw(_(error.template).format(**error.params))


def prepare_slug(doc):
	"""Fill an empty `slug` from the title and check it; it names the record, so this runs before naming."""
	with rule_errors():
		if not doc.slug:
			doc.slug = make_slug(doc.title)
		check_slug(doc.slug)


def label(doc, fieldname):
	"""The translated label of a field of the document, for the messages that name it."""
	return _(doc.meta.get_label(fieldname))
