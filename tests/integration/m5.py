"""The integration scenario of M5: the demo data (`foss_booking/demo.py`): made, idempotent, guarded, silent (no mail),
complete for the reports, and removed completely with the settings put back. Run through `run_all.py` (scenario `da`)."""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import frappe
from common import count, local_slot

R = None
N = None

DOCTYPES = (
	"Booking",
	"Booking Event Type",
	"Booking Specialist",
	"Booking Question",
	"Booking Availability Schedule",
)


def bind(report, names):
	global R, N
	R, N = report, names


def scenario_da():
	from foss_booking import demo
	from foss_booking.booking_core import service

	frappe.set_user("Administrator")
	made_booking = None
	if not frappe.db.count("Booking"):  # make one real booking so that the guard has something to protect
		made_booking = service.book(
			N["single"],
			local_slot(2, 14),
			{"name": "ZZ Real", "email": "zz-real@example.com", "language": "en"},
			specialist=N["anna"],
		)
		frappe.db.commit()
	demo_rows = {d: frappe.db.count(d) for d in DOCTYPES}
	keep = {
		k: frappe.db.get_single_value("Booking Settings", k)
		for k in ("business_name", "brand_colour", "footer_text_uk")
	}
	mails = count("Email Queue")
	refused = demo.create_demo(prefix="d-")
	R.check(
		"da a site with a real booking refuses the demo data unless forced",
		refused["status"] == "refused" and refused["bookings"] >= 1 and not demo.registry(),
		refused,
	)
	frappe.set_user("Guest")
	try:
		demo.create_demo(prefix="d-", force=True)
		denied = False
	except frappe.PermissionError:
		denied = True
	frappe.set_user("Administrator")
	R.check("da only a System Manager or a Booking Manager may create it", denied and not demo.registry())
	made = demo.create_demo(prefix="d-", force=True)
	frappe.db.rollback()
	plan = demo.demo_plan("en", frappe.utils.getdate())
	R.check(
		"da the demo is created: every planned booking, three services, three specialists",
		made["status"] == "created"
		and made["bookings"] == len(plan["bookings"])
		and frappe.db.count("Booking", {"staff_notes": demo.MARK}) == len(plan["bookings"])
		and frappe.db.count("Booking Event Type") == demo_rows["Booking Event Type"] + 3
		and frappe.db.count("Booking Specialist") == demo_rows["Booking Specialist"] + 3,
		made,
	)
	statuses = {
		s: frappe.db.count("Booking", {"staff_notes": demo.MARK, "status": s})
		for s in ("Completed", "Cancelled", "No-show", "Confirmed", "Needs attention")
	}
	R.check(
		"da every status is there (so the reports and charts are not empty)",
		all(v >= 1 for v in statuses.values()),
		statuses,
	)
	R.check("da no mail was queued by the demo", count("Email Queue") == mails)
	R.check(
		"da the second call does nothing", demo.create_demo(prefix="d-", force=True)["status"] == "exists"
	)
	services = frappe.get_all(
		"Booking Event Type",
		filters={"slug": ["like", "d-%"]},
		fields=["title", "description", "duration_minutes", "assignment"],
	)
	R.check(
		"da the services read well: no markup, no test strings, a collective one",
		{s.title for s in services} == {"Consultation", "Haircut", "Team workshop"}
		and all("<" not in s.description and "ZZ" not in s.description for s in services)
		and any(s.assignment == "Collective" for s in services),
		services,
	)
	slots = service.get_free_slots(
		"d-consultation",
		datetime.now(timezone.utc),
		datetime.now(timezone.utc).replace(year=datetime.now().year + 1),
	)
	R.check("da the demo services offer free times (the pages are bookable)", len(slots) > 10, len(slots))
	R.check(
		"da the demo bookers use example.com",
		all(
			e.endswith("@example.com")
			for e in frappe.get_all("Booking", filters={"staff_notes": demo.MARK}, pluck="booker_email")
		),
	)
	removed = demo.remove_demo()
	frappe.db.rollback()
	after = {d: frappe.db.count(d) for d in DOCTYPES}
	expected = dict(demo_rows)
	R.check(
		"da removing it deletes every demo record, the cells too",
		removed["status"] == "removed"
		and after == expected
		and not demo.registry()
		and frappe.db.count("Booking Slot Cell", {"booking": ["like", "BKG-%"]})
		== frappe.db.count("Booking Slot Cell"),
		(after, expected),
	)
	R.check(
		"da ... and the settings are as before",
		all(frappe.db.get_single_value("Booking Settings", k) == v for k, v in keep.items()),
		keep,
	)
	R.check("da removing it twice is harmless", demo.remove_demo()["status"] == "removed")
	if made_booking:
		service.cancel_booking(made_booking["name"], by="Staff")
		frappe.db.commit()
