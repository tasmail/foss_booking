"""The integration scenario of M5: the demo data (`foss_booking/demo.py`): made, idempotent, guarded, silent (no mail),
complete for the reports, and removed completely with the settings put back. Run through `run_all.py` (scenario `da`)."""

import os
import re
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
	R.check(
		"da no mail was queued by the demo, and the no-mail flag does not leak",
		count("Email Queue") == mails and not frappe.flags.get("foss_booking_no_mail"),
	)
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
	demo_events = list(demo.registry()["names"]["Booking Event Type"])
	now = datetime.now(timezone.utc)
	first = service.get_free_slots(demo_events[0], now, now.replace(year=now.year + 1))[0]
	real_demo_use = service.book(
		demo_events[0],
		first["start_utc"],
		{"name": "ZZ Real On Demo", "email": "zz-real-on-demo@example.com", "language": "en"},
		specialist=first["specialists"][0],
		answers=[
			{"question": row.question, "value": "ZZ"}
			for row in frappe.get_doc("Booking Event Type", demo_events[0]).questions
			if row.required
		],
	)
	frappe.db.commit()
	before = {d: frappe.db.count(d) for d in DOCTYPES}
	guarded = demo.remove_demo()
	R.check(
		"da removing is refused while a real booking uses a demo service: nothing is deleted",
		guarded["status"] == "refused"
		and guarded["message"]
		and {d: frappe.db.count(d) for d in DOCTYPES} == before
		and demo.registry(),
		guarded,
	)
	service.cancel_booking(real_demo_use["name"], by="Staff")
	from foss_booking.booking_core import cells

	cells.delete_cells([real_demo_use["name"]])
	frappe.delete_doc(
		"Booking", real_demo_use["name"], force=True, ignore_permissions=True, delete_permanently=True
	)
	_purge_mail_for(
		real_demo_use["name"]
	)  # the mails of that real booking name the demo service: not demo leftovers
	frappe.db.commit()
	# a real booking on a real service whose booker has the name and e-mail of a demo booker is never deleted
	plan_all = demo.demo_plan("en", frappe.utils.getdate())
	twin = plan_all["bookings"][0]
	survivor = service.book(
		N["single"],
		local_slot(3, 10),
		{"name": twin["booker"], "email": twin["email"], "language": "en"},
		specialist=N["anna"],
	)
	frappe.db.commit()
	real_version = frappe.get_doc(  # a later, real edit of the settings: the removal must not touch it
		{"doctype": "Version", "ref_doctype": "Booking Settings", "docname": "Booking Settings", "data": "{}"}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	removed = demo.remove_demo()
	R.check(
		"da a later real Version row of the settings survives the removal",
		frappe.db.exists("Version", real_version.name),
	)
	frappe.delete_doc("Version", real_version.name, force=True, ignore_permissions=True)
	R.check(
		"da the real booking with a demo booker's name survives the removal",
		removed["status"] == "removed" and frappe.db.exists("Booking", survivor["name"]),
		removed,
	)
	service.cancel_booking(survivor["name"], by="Staff")
	cells.delete_cells([survivor["name"]])
	frappe.delete_doc(
		"Booking", survivor["name"], force=True, ignore_permissions=True, delete_permanently=True
	)
	_purge_mail_of(
		twin["email"]
	)  # the test's own booking sent a mail to that address: not a trace of the demo
	_purge_mail_for(survivor["name"])
	frappe.db.commit()
	R.check(
		"da the no-mail flag does not leak after the removal", not frappe.flags.get("foss_booking_no_mail")
	)
	after = {d: frappe.db.count(d) for d in DOCTYPES}
	expected = dict(demo_rows)
	R.check(
		"da removing it deletes every demo record, the cells too",
		after == expected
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
	_scan(R, demo, plan_all, [real_demo_use["name"], survivor["name"], (made_booking or {}).get("name")])
	_same_slug(R, demo, service)
	if made_booking:
		service.cancel_booking(made_booking["name"], by="Staff")
		frappe.db.commit()


def _purge_mail_for(booking):
	"""A real booking of the test leaves its mails and the copy of its calendar Event: not demo leftovers."""
	frappe.db.sql(
		"delete from `tabDeleted Document` where deleted_doctype = 'Event' and data like %s", f"%{booking}%"
	)
	for name in frappe.db.sql_list("select name from `tabEmail Queue` where reference_name = %s", booking):
		frappe.db.sql("delete from `tabEmail Queue Recipient` where parent = %s", name)
		frappe.db.sql("delete from `tabEmail Queue` where name = %s", name)


def _purge_mail_of(address):
	"""What the test's own booking for that address left: its mails and the Lead and Contact made from it."""
	for doctype in ("Lead", "Contact"):
		if frappe.db.exists("DocType", doctype):
			for name in frappe.get_all(doctype, filters={"email_id": address}, pluck="name"):
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True, delete_permanently=True)
	frappe.db.sql("delete from `tabDeleted Document` where data like %s", f"%{address}%")
	queued = frappe.db.sql_list("select parent from `tabEmail Queue Recipient` where recipient = %s", address)
	for name in queued:
		frappe.db.sql("delete from `tabEmail Queue Recipient` where parent = %s", name)
		frappe.db.sql("delete from `tabEmail Queue` where name = %s", name)
	frappe.db.sql("delete from `tabEmail Queue` where message like %s", f"%{address}%")


def _needles(demo, plan_en):
	"""Everything that only the demo writes: the marker, the business names, the specialists, the booker e-mails."""
	needles = {demo.MARK}
	for code in ("en", "uk", "ru"):
		plan = demo.demo_plan(code, frappe.utils.getdate())
		needles.add(plan["texts"]["business"])
		needles.update(person["title"] for person in plan["specialists"])
	needles.update(row["email"] for row in plan_en["bookings"])
	return sorted(needles)


def _scan(R, demo, plan_en, own=()):
	"""No column of any table holds a demo name, a demo e-mail or the marker (whole-database scan)."""
	needles = _needles(demo, plan_en)
	columns = frappe.db.sql(
		"""select table_name, column_name from information_schema.columns
		where table_schema = database() and data_type in ('varchar', 'text', 'mediumtext', 'longtext', 'json')""",
	)
	# a needle counts only as a whole word: `anna@example.com` is not found inside `zz-anna@example.com`
	pattern = "(^|[^A-Za-z0-9._-])(" + "|".join(re.escape(n) for n in needles) + ")"
	found = []
	for table, column in columns:
		hits = frappe.db.sql(f"select count(*) from `{table}` where `{column}` regexp %s", pattern)[0][0]
		if hits:
			found.append((table, column, hits))
	if found:  # name the needles, so that a failure says what was left
		for table, column, _hits in found[:3]:
			left = [
				n
				for n in needles
				if frappe.db.sql(
					f"select count(*) from `{table}` where `{column}` regexp %s",
					"(^|[^A-Za-z0-9._-])(" + re.escape(n) + ")",
				)[0][0]
			]
			label = {
				"tabDeleted Document": "concat(deleted_doctype, ' ', deleted_name)",
				"tabEmail Queue": "concat(name, ' ', coalesce(reference_doctype, ''), ' ', coalesce(reference_name, ''))",
			}.get(table, "name")
			rows = frappe.db.sql(f"select {label} from `{table}` where `{column}` regexp %s limit 2", pattern)
			found.append((table, column, left[:4], [r[0] for r in rows]))
	R.check("da the whole database holds no trace of the demo data", not found, (found[:10], own))


def _same_slug(R, demo, service):
	"""A real service with the slug of a demo one is never touched, and the demo is refused without a partial result."""
	real = N["single"]
	slug = frappe.db.get_value("Booking Event Type", real, "slug")
	frappe.db.set_value("Booking Event Type", real, "slug", "d-consultation")
	frappe.db.commit()
	counts = {d: frappe.db.count(d) for d in DOCTYPES}
	try:
		refused = demo.create_demo(prefix="d-", force=True)
		R.check(
			"da a real service with a demo-like address is refused with a plain message, nothing is created",
			refused["status"] == "refused"
			and refused["reason"] == "exists"
			and "d-consultation" in refused["message"]
			and {d: frappe.db.count(d) for d in DOCTYPES} == counts
			and not demo.registry(),
			refused,
		)
		original = demo._conflicts
		demo._conflicts = lambda plan, prefix: None  # the check is blind: the database stops the duplicate
		try:
			late = demo.create_demo(prefix="d-", force=True)
		finally:
			demo._conflicts = original
		R.check(
			"da a duplicate found by the database is a refusal, not an error, and leaves nothing behind",
			late["status"] == "refused"
			and {d: frappe.db.count(d) for d in DOCTYPES} == counts
			and not demo.registry()
			and not frappe.flags.get("foss_booking_no_mail"),
			late,
		)
		R.check(
			"da removing with no demo leaves the real service",
			demo.remove_demo()["status"] == "removed"
			and frappe.db.get_value("Booking Event Type", real, "slug") == "d-consultation",
		)
		made = demo.create_demo(prefix="e-", force=True)
		demo.remove_demo()
		R.check(
			"da with another prefix the demo is made and removed, the real service stays",
			made["status"] == "created" and frappe.db.exists("Booking Event Type", real),
			made,
		)
	finally:
		frappe.db.set_value("Booking Event Type", real, "slug", slug)
		frappe.db.commit()


def scenario_sr():
	"""Staff reschedule from the Booking form and the delete rule: a booking is deleted only when it is cancelled or
	completed (code that cleans up with `ignore_permissions` is not blocked)."""
	from common import ZONE

	from foss_booking.booking_core import actions, service
	from foss_booking.engine.tz import load_zone

	frappe.set_user("Administrator")
	made = service.book(
		N["single"],
		local_slot(6, 10),
		{"name": "ZZ Staff Move", "email": "zz-staff-move@example.com", "language": "en"},
		specialist=N["anna"],
	)
	frappe.db.commit()
	name = made["name"]
	before = frappe.db.get_value("Booking", name, ["ics_sequence", "start_utc"], as_dict=True)
	mails = count("Email Queue")
	target = local_slot(6, 14).astimezone(load_zone(ZONE)).strftime("%Y-%m-%d %H:%M")
	answer = actions.reschedule(name, target)
	after = frappe.db.get_value("Booking", name, ["ics_sequence", "start_utc", "status"], as_dict=True)
	R.check(
		"sr staff reschedule moves the same booking, bumps the sequence and queues the reschedule mail",
		answer["changed"]
		and after.start_utc != before.start_utc
		and after.ics_sequence == before.ics_sequence + 1
		and after.status == "Confirmed"
		and count("Email Queue") > mails,
		(answer, before, after),
	)
	frappe.set_user("Guest")
	try:
		actions.reschedule(name, target)
		denied = False
	except frappe.PermissionError:
		denied = True
	frappe.set_user("Administrator")
	R.check("sr a user without a role cannot reschedule", denied)
	try:
		frappe.delete_doc("Booking", name, force=True)
		blocked = False
	except frappe.ValidationError:
		blocked = True
	R.check(
		"sr a confirmed booking cannot be deleted by a person", blocked and frappe.db.exists("Booking", name)
	)
	service.cancel_booking(name, by="Staff")
	frappe.db.commit()
	frappe.delete_doc("Booking", name, force=True, delete_permanently=True)
	frappe.db.commit()
	R.check("sr a cancelled booking can be deleted", not frappe.db.exists("Booking", name))
