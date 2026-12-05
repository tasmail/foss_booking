"""The look fields of Booking Settings are gone (redo PR2: the pages take the site theme, the mails the Email Account):
remove their stored values, which a Single keeps as rows of `tabSingles`."""

import frappe

FIELDS = ("brand_colour", "logo", "footer_text_uk", "footer_text_ru", "footer_text_en")


def execute():
	frappe.db.delete("Singles", {"doctype": "Booking Settings", "field": ("in", FIELDS)})
