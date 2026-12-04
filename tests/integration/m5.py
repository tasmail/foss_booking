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
	target = local_slot(6, 11).astimezone(load_zone(ZONE)).strftime("%Y-%m-%d %H:%M")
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


def scenario_ik():
	"""The kit hooks: the colour default (explicit wins, kit fills an empty one, a broken kit changes nothing), the
	menu entry for the kit, and the website cache that is cleared when the link changes."""
	from common import set_settings

	from foss_booking import integration
	from foss_booking.design import tokens
	from foss_booking.notify import send
	from foss_booking.pages import render

	frappe.set_user("Administrator")
	keep = frappe.db.get_single_value("Booking Settings", "brand_colour")
	was = {
		k: frappe.db.get_single_value("Booking Settings", k)
		for k in ("enabled", "public_route", "allow_indexing")
	}
	real_hooks, real_attr = frappe.get_hooks, frappe.get_attr

	def with_kit(colour, broken=False):
		def hooks(name=None, *args, **kwargs):
			if name == integration.HOOK:
				return ["kit.colour"]
			return real_hooks(name, *args, **kwargs)

		def attr(path):
			if path == "kit.colour":
				if broken:
					raise RuntimeError("no kit settings")
				return lambda: colour
			return real_attr(path)

		frappe.get_hooks, frappe.get_attr = hooks, attr

	def brand():
		frappe.clear_cache(doctype="Booking Settings")
		settings = frappe.get_cached_doc("Booking Settings")
		page = tokens.apply_brand(
			tokens.default_tokens(), integration.effective_colour(settings.brand_colour), None, "X"
		)
		mail, _footer = send._design(settings, "en")
		return page["light"]["band"], mail["light"]["band"]

	try:
		set_settings(brand_colour="")
		R.check("ik no kit: the app's own brand", brand() == (tokens.default_tokens()["light"]["band"],) * 2)
		with_kit("#0a7d5a")
		R.check(
			"ik the kit colour fills an empty brand colour (pages and mails)", brand() == ("#0a7d5a",) * 2
		)
		set_settings(brand_colour="#b4621f")
		R.check("ik an explicit colour wins over the kit", brand() == ("#b4621f",) * 2)
		set_settings(brand_colour="")
		with_kit(None, broken=True)
		R.check("ik a broken kit changes nothing", brand() == (tokens.default_tokens()["light"]["band"],) * 2)
		with_kit("#0a7d5a")
		chrome = render._chrome("en", "page", False, "T")
		R.check("ik the public page chrome carries the kit colour", "#0a7d5a" in str(chrome), None)
	finally:
		frappe.get_hooks, frappe.get_attr = real_hooks, real_attr
		set_settings(brand_colour=keep or "")

	set_settings(enabled=0)
	R.check("ik the menu entry is none while booking is off", integration.kit_contribution("en") is None)
	set_settings(enabled=1, public_route="book", allow_indexing=1)
	entry = integration.kit_contribution("uk")
	R.check(
		"ik the menu entry: label, route path, indexable, embed",
		entry
		and entry["path"] == "/book"
		and entry["indexable"] is True
		and entry["embed"] == "/book/embed.js"
		and entry["label"] == "Запис онлайн",
		entry,
	)
	import frappe.website.utils as website_utils

	calls, real_clear = [], website_utils.clear_website_cache
	website_utils.clear_website_cache = lambda *a, **k: calls.append(1)
	try:
		doc = frappe.get_doc("Booking Settings")
		doc.allow_indexing = 0
		doc.save(ignore_permissions=True)
		doc = frappe.get_doc("Booking Settings")
		doc.contact_email = "zz-ik@example.com"
		doc.save(ignore_permissions=True)
		doc = frappe.get_doc("Booking Settings")
		doc.contact_email = None
		doc.save(ignore_permissions=True)
	finally:
		website_utils.clear_website_cache = real_clear
	R.check(
		"ik the website cache is cleared when the link changes, not for other fields", len(calls) == 1, calls
	)
	set_settings(**was)


def scenario_rc():
	"""Rental core, part 1: a Resource needs no schedule (a Person still does), a rental older than the loader margin
	still blocks a new span, the engine offers nothing inside a long rental, the cell key holds against the staff
	override, and a rental keeps its own length when it is moved."""
	from datetime import timedelta

	from common import insert, local_slot

	from foss_booking.booking_core import cells, logic, service, tzrecheck
	from foss_booking.booking_core.errors import SlotTaken

	frappe.set_user("Administrator")
	made = {}
	crane = insert("Booking Specialist", title="ZZ Crane", kind="Resource", capacity=1)
	made["crane"] = crane.name
	try:
		insert("Booking Specialist", title="ZZ Nobody", kind="Person", capacity=1)
		refused = False
	except frappe.ValidationError:
		refused = True
	R.check("rc a Resource saves with no schedule, a Person without one is refused", refused)
	event = insert(
		"Booking Event Type",
		title="ZZ Rental",
		is_published=1,
		booking_mode="Rental",
		duration_minutes=60,
		slot_step_minutes=60,
		min_notice_minutes=0,
		horizon_days=365,
		specialists=[{"specialist": crane.name}],
	)
	frappe.db.commit()
	booker = {"name": "ZZ Rent", "email": "zz-rent@example.com", "language": "en"}
	start = local_slot(12, 9)
	day_after = lambda moment: (moment, moment + timedelta(days=1))
	try:
		night = service.get_free_slots(event.name, *day_after(local_slot(12, 0)))
		R.check("rc a Resource with no schedule is offered round the clock", len(night) == 24, len(night))
		made["booking"] = service.book(event.name, start, booker)["name"]
		frappe.db.commit()
		# stretch it to a week: what `book(end=)` will write
		end = start + timedelta(days=7)
		cells.delete_cells([made["booking"]])
		cells.insert_cells(made["booking"], [(crane.name, 1)], logic.to_db(start), logic.to_db(end))
		frappe.db.set_value(
			"Booking",
			made["booking"],
			{
				"end_utc": logic.to_db(end),
				"blocked_end_utc": logic.to_db(end),
				"duration_minutes": 7 * 24 * 60,
			},
		)
		frappe.db.commit()
		inside = service.get_free_slots(event.name, *day_after(local_slot(12, 0, weekday=5)))
		R.check(
			"rc the engine offers nothing inside a week-long rental, 5 days after it began (older than the margin)",
			inside == [],
			inside[:2],
		)
		R.check(
			"rc ... and offers the day after it ends",
			len(service.get_free_slots(event.name, *day_after(local_slot(13, 0, weekday=1)))) == 24,
		)
		try:
			service.book(event.name, local_slot(12, 10, weekday=4), booker, override=True)
			held = False
		except SlotTaken:
			held = True
		R.check("rc the staff override cannot book inside a rental (the cell key holds)", held)
		moved = local_slot(14, 9)
		service.reschedule_booking(made["booking"], moved, by="Staff")
		row = frappe.db.get_value(
			"Booking", made["booking"], ["start_utc", "end_utc", "duration_minutes"], as_dict=True
		)
		R.check(
			"rc a moved rental keeps its length (7 days) and its cells cover all of it",
			row.duration_minutes == 7 * 24 * 60
			and row.end_utc - row.start_utc == timedelta(days=7)
			and frappe.db.count("Booking Slot Cell", {"booking": made["booking"]}) == 7 * 24 * 12,
			(row, frappe.db.count("Booking Slot Cell", {"booking": made["booking"]})),
		)
		# the cost of the longest rental (31 days, a day of buffer each side): the insert, and the delete + insert that
		# the confirmation by e-mail does again; the numbers are in the detail of the check (budget: 5 s each)
		import time as clock

		long_start = local_slot(20, 9)
		long_end = long_start + timedelta(hours=744)
		made["long"] = service.book(event.name, long_start, booker)["name"]
		frappe.db.commit()
		cells.delete_cells([made["long"]])
		low, high = logic.to_db(long_start - timedelta(days=1)), logic.to_db(long_end + timedelta(days=1))
		began = clock.perf_counter()
		cells.insert_cells(made["long"], [(crane.name, 1)], low, high)
		frappe.db.commit()
		insert_seconds = clock.perf_counter() - began
		began = clock.perf_counter()
		cells.delete_cells([made["long"]])
		cells.insert_cells(made["long"], [(crane.name, 1)], low, high)
		frappe.db.commit()
		rewrite_seconds = clock.perf_counter() - began
		rows = frappe.db.count("Booking Slot Cell", {"booking": made["long"]})
		R.check(
			f"rc a 31-day rental: {rows} cells, insert {insert_seconds:.2f} s, delete and insert again {rewrite_seconds:.2f} s",
			rows == 33 * 24 * 12 and insert_seconds < 5 and rewrite_seconds < 5,
			(rows, insert_seconds, rewrite_seconds),
		)
		print(
			f"TIMING 31-day rental: {rows} cells, insert {insert_seconds:.3f}s, rewrite {rewrite_seconds:.3f}s"
		)
		tzrecheck.recheck_future_bookings()
		R.check(
			"rc the daily time-zone re-check leaves the length of a rental alone",
			frappe.db.get_value("Booking", made["booking"], "duration_minutes") == 7 * 24 * 60,
		)
	finally:
		for key in ("booking", "long"):
			if made.get(key):
				cells.delete_cells([made[key]])
				frappe.delete_doc(
					"Booking", made[key], force=True, ignore_permissions=True, delete_permanently=True
				)
		frappe.delete_doc("Booking Event Type", event.name, force=True, ignore_permissions=True)
		frappe.delete_doc("Booking Specialist", crane.name, force=True, ignore_permissions=True)
		_purge_mail_of("zz-rent@example.com")
		frappe.db.commit()
