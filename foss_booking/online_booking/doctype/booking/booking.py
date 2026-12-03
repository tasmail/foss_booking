import frappe
from frappe import _
from frappe.model.document import Document

from foss_booking.booking_core.errors import MSG_VIA_CORE
from foss_booking.engine.tokens import new_public_id
from foss_booking.rules import check_booking_times, parse_datetime
from foss_booking.utils import rule_errors


def _when(value):
	return parse_datetime(value) if value else None


class Booking(Document):
	def before_naming(self):
		if not self.public_id:
			self.public_id = new_public_id()

	def before_insert(self):
		"""A booking exists only with its cells: only the booking core inserts one (plan 2.3)."""
		if not self.flags.via_core:
			frappe.throw(_(MSG_VIA_CORE))

	def autoname(self):
		self.name = f"BKG-{self.public_id}"

	def validate(self):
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
