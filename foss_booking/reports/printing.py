"""The values of the print formats of a booking: a confirmation slip and the day list of a specialist. The Jinja of
a print format gets only what these functions return (a short list of safe fields: no token, no hash, no staff
note, no e-mail address of the customer), so a format cannot print more than this by accident. Both check the read
permission of the user who prints; the day list only lists bookings that user may read. Needs a site: covered by
`tests/integration`."""

import frappe
from frappe import _

from foss_booking.design import tokens as design
from foss_booking.engine.tz import load_zone
from foss_booking.integration import effective_colour
from foss_booking.notify import layout
from foss_booking.reports import data, logic

LANGS = ("uk", "ru", "en")


def _language(doc, settings):
	return doc.booker_language if doc.booker_language in LANGS else settings.default_language or "en"


def _look(settings):
	"""`(logo, accent)`: the owner's logo (an https address or none) and the brand colour made readable on white."""
	tokens = design.apply_brand(
		design.default_tokens(),
		effective_colour(settings.brand_colour),
		settings.logo,
		settings.business_name,
		frappe.utils.get_url(),
	)
	return tokens["logo"], tokens["light"]["brand"]


def _read(doc):
	if not frappe.has_permission("Booking", "read", doc=doc):
		frappe.throw(_("You are not allowed to print this booking."), frappe.PermissionError)


def foss_booking_slip(name):
	"""The safe fields of the confirmation slip of a booking, times in the business zone (and in the customer's zone
	when it differs). `lang` is the customer's language: the print format translates its words with it."""
	doc = frappe.get_doc("Booking", name)
	_read(doc)
	settings = frappe.get_cached_doc("Booking Settings")
	zone = settings.business_time_zone or doc.schedule_zone
	lang = _language(doc, settings)
	start = frappe.utils.get_datetime(doc.start_utc)
	end = frappe.utils.get_datetime(doc.end_utc)
	guest = doc.booker_time_zone
	guest_text = ""
	if guest and guest != zone:  # an unknown zone of the booker is simply not shown
		try:
			load_zone(guest)
			guest_text = layout.format_when(logic.aware(start), guest, zone, lang)
		except ValueError:
			guest_text = ""
	specialists = data.titles(
		"Booking Specialist", [doc.specialist, *[row.specialist for row in doc.get("specialist_rows") or []]]
	)
	event = frappe.get_cached_doc("Booking Event Type", doc.event_type)
	billed = 0
	if (
		event.booking_mode == "Rental" and doc.duration_minutes
	):  # the hours a rental is billed for (no price yet)
		from foss_booking.rental import pricing

		billed = doc.rental_billable_hours or pricing.billable_hours(
			doc.duration_minutes, event.rental_min_hours or 1
		)
	return {
		"billed_hours": billed,
		"rental": event.booking_mode == "Rental",  # the slip calls the specialist of a rental a machine
		"lang": lang,
		"business": settings.business_name or "",
		"contact": settings.contact_email or "",
		"reference": doc.public_id or doc.name,
		"service": data.titles("Booking Event Type", [doc.event_type]).get(doc.event_type, doc.event_type),
		"specialists": ", ".join(dict.fromkeys(specialists.values())),
		"status": _(doc.status, lang),
		"start": layout.format_when(logic.aware(start), zone, "UTC", lang),
		"until": (
			f"{logic.to_local(end, zone):%H:%M}"
			if not logic.runs_over_days(logic.to_local(start, zone), logic.to_local(end, zone))
			else layout.format_when(logic.aware(end), zone, "UTC", lang)  # a rental over days: the date too
		),
		"guest_start": guest_text,
		"duration": layout.duration_phrase(doc.duration_minutes, layout.words(lang))
		if doc.duration_minutes
		else "",
		"logo": _look(settings)[0],
		"accent": _look(settings)[1],
		"place": doc.location_snapshot or "",
		"booker": doc.booker_name or "",
	}


def foss_booking_day_list(name):
	"""The day list for the print format "Booking Day List": the bookings of the day (business zone) of booking
	`name` that the user may read, for its specialist, in time order."""
	doc = frappe.get_doc("Booking", name)
	_read(doc)
	zone = frappe.get_cached_doc("Booking Settings").business_time_zone or doc.schedule_zone
	lang = (frappe.local.lang or "en")[:2]
	lang = lang if lang in LANGS else "en"
	settings = frappe.get_cached_doc("Booking Settings")
	day = logic.to_local(frappe.utils.get_datetime(doc.start_utc), zone).date()
	low, high = logic.day_bounds(zone, day, day)
	rows = data.fetch(
		low,
		high,
		statuses=logic.BOOKED,
		specialist=doc.specialist,
		fields="b.booker_name, b.booker_phone, b.location_snapshot",
	)
	services = data.titles("Booking Event Type", [r.event_type for r in rows])
	title = data.titles("Booking Specialist", [doc.specialist]).get(doc.specialist, doc.specialist)
	return {
		"lang": lang,
		"date": layout.format_day(day, lang),
		"zone": layout.zone_label(load_zone(zone), logic.aware(low)),
		"logo": _look(settings)[0],
		"accent": _look(settings)[1],
		"specialist": title,
		"rows": [
			{
				"time": f"{data.local_text(r.start_utc, zone)[11:]}-{data.local_text(r.end_utc, zone)[11:]}",
				"service": services.get(r.event_type, r.event_type),
				"booker": r.booker_name or "",
				"phone": r.booker_phone or "",
				"place": r.location_snapshot or "",
				"status": _(r.status),
			}
			for r in rows
		],
	}
