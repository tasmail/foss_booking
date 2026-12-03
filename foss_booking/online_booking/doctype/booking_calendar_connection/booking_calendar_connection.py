import frappe
from frappe import _
from frappe.model.document import Document

from foss_booking.calendars.netguard import FeedError, check_url, message_for
from foss_booking.calendars.schedule import clamp_cache


class BookingCalendarConnection(Document):
	def validate(self):
		self.cache_minutes = clamp_cache(self.cache_minutes)
		# the form sends the mask `*****` back when the secret address was not changed; the fetcher checks it again anyway
		if self.provider == "ICS feed" and self.ics_url and set(self.ics_url) != {"*"}:
			try:
				check_url(self.ics_url)
			except FeedError as error:
				frappe.throw(_(message_for(error.code)))
		self.next_refresh_at = None  # a saved connection is fetched again at the next run of the job
