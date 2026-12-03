from frappe import _
from frappe.model.document import Document

from foss_booking.rules import check_overrides, check_windows, check_zone, parse_time
from foss_booking.utils import rule_errors


class BookingAvailabilitySchedule(Document):
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		# Frappe fills an empty Time with the current time before validate; note the rows that came in blank.
		self.flags.blank_times = {
			(table, index)
			for table in ("weekly", "overrides")
			for index, row in enumerate(self.get(table) or [])
			if not row.get("from_time") or not row.get("to_time")
		}

	def times(self, table, index, row):
		"""The (start, end) of a row, None for a row that came in blank."""
		if (table, index) in self.flags.blank_times:
			return None, None
		return parse_time(row.from_time), parse_time(row.to_time)

	def validate(self):
		for row in self.overrides:
			if row.unavailable:  # Frappe fills an empty Time with the current time; a closed day has none
				row.from_time = row.to_time = None
		with rule_errors():
			check_zone(self.time_zone)
			check_windows(
				[(row.weekday, *self.times("weekly", i, row)) for i, row in enumerate(self.weekly)],
				day_label=_,
			)
			check_overrides(
				[
					(str(row.date), row.unavailable, *self.times("overrides", i, row))
					for i, row in enumerate(self.overrides)
				]
			)
