from frappe.model.document import Document

from foss_booking.rules import (
	MSG_NEEDS_ZONE,
	RuleError,
	check_default_language,
	check_email_texts,
	check_languages,
	check_minutes,
	check_origin,
	check_reminders,
	check_zone,
)
from foss_booking.utils import label, rule_errors

NOT_NEGATIVE = (
	"min_notice_minutes",
	"horizon_days",
	"daily_limit",
	"hold_minutes_unpaid",
	"cancel_cutoff_hours",
	"reschedule_cutoff_hours",
	"email_confirmation_hold_minutes",
	"max_bookings_per_email_per_day",
	"max_open_bookings_per_email",
	"retention_months",
	"mail_body_retention_days",
	"max_mails_per_recipient_per_day",
	"data_mail_limit_per_day",
)


class BookingSettings(Document):
	def validate(self):
		with rule_errors():
			if self.business_time_zone:
				check_zone(self.business_time_zone)
			elif self.enabled:
				raise RuleError(MSG_NEEDS_ZONE)
			offered = [row.language for row in self.languages_offered]
			check_languages(offered)
			check_default_language(self.default_language, offered)
			check_minutes(label(self, "slot_step_minutes"), self.slot_step_minutes, positive=True, cell=True)
			for name in ("buffer_before", "buffer_after"):
				check_minutes(label(self, name), self.get(name), cell=True)
			for name in NOT_NEGATIVE:
				check_minutes(label(self, name), self.get(name))
			check_reminders([row.minutes_before for row in self.reminder_offsets])
			check_email_texts([(row.kind, row.language) for row in self.email_texts])
			for row in self.embed_allowed_origins:
				check_origin(row.origin)
