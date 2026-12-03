from frappe import _
from frappe.model.document import Document

from foss_booking.rules import check_overrides, check_windows, check_zone, parse_time
from foss_booking.utils import rule_errors


class BookingAvailabilitySchedule(Document):
	def validate(self):
		for row in self.overrides:
			if row.unavailable:  # Frappe fills an empty Time with the current time; a closed day has none
				row.from_time = row.to_time = None
		with rule_errors():
			check_zone(self.time_zone)
			check_windows(
				[(row.weekday, parse_time(row.from_time), parse_time(row.to_time)) for row in self.weekly],
				day_label=_,
			)
			check_overrides(
				[
					(str(row.date), row.unavailable, parse_time(row.from_time), parse_time(row.to_time))
					for row in self.overrides
				]
			)
