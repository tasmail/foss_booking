from frappe.model.document import Document

from foss_booking.engine.tokens import new_public_id
from foss_booking.rules import check_booking_times, parse_datetime
from foss_booking.utils import rule_errors


def _when(value):
	return parse_datetime(value) if value else None


class Booking(Document):
	def before_naming(self):
		if not self.public_id:
			self.public_id = new_public_id()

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
