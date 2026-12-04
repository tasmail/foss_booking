import frappe
from frappe.model.document import Document

from foss_booking.rules import (
	LIMITS,
	MSG_NEEDS_ZONE,
	MSG_ROUTE_RESERVED,
	RuleError,
	check_brand_colour,
	check_default_language,
	check_email_texts,
	check_languages,
	check_limits,
	check_logo,
	check_minutes,
	check_origin,
	check_reminders,
	check_route,
	check_url,
	check_zone,
)
from foss_booking.utils import label, rule_errors

NOT_NEGATIVE = (  # the rest of the counts; the ones in LIMITS have their own ceilings
	"hold_minutes_unpaid",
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
			check_limits({name: self.get(name) for name in LIMITS}, lambda name: label(self, name))
			for name in NOT_NEGATIVE:
				check_minutes(label(self, name), self.get(name))
			check_reminders([row.minutes_before for row in self.reminder_offsets])
			check_email_texts([(row.kind, row.language, row.subject, row.body) for row in self.email_texts])
			check_route(self.public_route)
			if (self.is_new() or self.has_value_changed("public_route")) and site_resolves(self.public_route):
				raise RuleError(MSG_ROUTE_RESERVED, route=self.public_route)
			check_brand_colour(self.brand_colour)
			check_logo(
				self.logo, self.logo and frappe.db.get_value("File", {"file_url": self.logo}, "file_size")
			)
			check_url(self.terms_url)
			check_url(self.privacy_url)
			for row in self.embed_allowed_origins:
				check_origin(row.origin)


def site_resolves(route):
	"""Whether the site already answers the path with a page of its own (a `www` page, a web page, a web form, a
	redirect, a document route): such a route would hide that page, so it is refused. The check runs only when the route
	changes, so it never sees this app's own renderer answering the route it already has."""
	from frappe.website.page_renderers.not_found_page import NotFoundPage
	from frappe.website.path_resolver import PathResolver

	try:
		_endpoint, renderer = PathResolver(route).resolve()
	except Exception:  # noqa: BLE001 - a path that cannot even be resolved is free
		return False
	return not isinstance(renderer, NotFoundPage)
