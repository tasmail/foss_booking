from datetime import datetime

import frappe
from frappe import _
from frappe.model.document import Document

from foss_booking.booking_core import logic
from foss_booking.booking_core.errors import MSG_CORE_ONLY, MSG_DELETE, MSG_VIA_CORE
from foss_booking.engine.tokens import new_public_id
from foss_booking.notify.content import display_id
from foss_booking.rental.pricing import billable_hours
from foss_booking.rules import check_booking_times, parse_datetime
from foss_booking.utils import rule_errors


def _when(value):
	return parse_datetime(value) if value else None


class Booking(Document):
	@property
	def billed_hours(self):
		"""The hours a rental is billed for (rounded up, at least the minimum of the service); None for anything else."""
		if self.rental_billable_hours:
			return self.rental_billable_hours  # what the price was made of at the request
		if not (self.duration_minutes and self.offer):
			return None
		mode, minimum = frappe.db.get_value(
			"Booking Offer", self.offer, ["booking_mode", "rental_min_hours"]
		) or (None, None)
		if mode != "Rental":
			return None
		return billable_hours(self.duration_minutes, minimum or 1)

	@billed_hours.setter
	def billed_hours(self, value):
		pass  # virtual: computed from the duration

	@property
	def booking_number(self):
		"""The customer-facing number (`abcd-efgh-ijkl`), the readable form of `public_id`."""
		return display_id(self.public_id)

	@booking_number.setter
	def booking_number(self, value):
		pass  # virtual: computed from `public_id`

	def before_naming(self):
		if not self.public_id:
			self.public_id = new_public_id()

	def before_insert(self):
		"""A booking exists only with its cells: only the booking core inserts one (plan 2.3)."""
		if not self.flags.via_core:
			frappe.throw(_(MSG_VIA_CORE))
		self.created_utc = logic.to_db(
			datetime.now(logic.UTC)
		)  # `creation` is in the system zone; this is UTC

	def autoname(self):
		self.name = f"BKG-{self.public_id}"

	def on_trash(self):
		"""A person deletes only a cancelled or completed booking; code that cleans up (demo data, erasure, the
		tests) passes `ignore_permissions` and is not blocked."""
		if not self.flags.ignore_permissions and self.status not in (logic.CANCELLED, logic.COMPLETED):
			frappe.throw(_(MSG_DELETE))

	def check_core_only(self):
		"""Status, times, resource, seat and participants decide the cells, so they change only through the core
		(`flags.via_core`), never by editing the document in the Desk or through the API."""
		before = self.get_doc_before_save()
		if self.is_new() or self.flags.via_core or before is None:
			return

		def values(doc):
			rows = [(r.resource, r.seat or 1) for r in doc.get("resource_rows") or []]
			return {**{f: doc.get(f) for f in logic.PROTECTED_FIELDS}, "resource_rows": rows}

		if logic.protected_changes(values(before), values(self)):
			frappe.throw(_(MSG_CORE_ONLY))

	def fill_links(self):
		"""`item` from the Offer and `employee` from the Resource: real Links, so the Connections of an Item and of an
		Employee count the booking (a Dynamic Link through the Offer or the Resource is not counted)."""
		self.item = (frappe.db.get_value("Booking Offer", self.offer, "item") if self.offer else None) or None
		self.employee = (
			frappe.db.get_value("Booking Resource", self.resource, "employee") if self.resource else None
		) or None

	def validate(self):
		self.fill_links()
		with rule_errors():
			check_booking_times(
				_when(self.start_utc),
				_when(self.end_utc),
				_when(self.blocked_start_utc),
				_when(self.blocked_end_utc),
				self.seat,
				self.status,
				self.duration_minutes,
			)
		self.check_core_only()
