"""The Number Card "Needs Attention Count" is now called "Needs Attention": drop the old one, the model sync has
created the new one."""

import frappe


def execute():
	frappe.delete_doc(
		"Number Card", "Needs Attention Count", force=True, ignore_missing=True, ignore_permissions=True
	)
