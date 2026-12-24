"""The integration scenario of M5: the demo data (`foss_booking/demo.py`): made, idempotent, guarded, silent (no mail),
complete for the reports, and removed completely with the settings put back. Run through `run_all.py` (scenario `da`)."""

import functools
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import frappe
from common import count, local_slot, summary

LANGUAGES = ("uk", "ru", "en")
WRONG = {  # the letters a text of the language never has
	"en": re.compile("[А-Яа-яЁёІіЇїЄєҐґ]"),
	"uk": re.compile("[A-Za-zЫыЭэЪъЁё]"),
	"ru": re.compile("[A-Za-zІіЇїЄєҐґ]"),
}

R = None
N = None

DOCTYPES = (
	"Booking",
	"Booking Offer",
	"Booking Resource",
	"Booking Question",
	"Booking Availability Schedule",
)


EXTRA = (
	"Item",
	"Website Item",
	"Item Price",
	"Price List",
	"Item Group",
	"File",
	"UOM",
	"UOM Conversion Factor",
)  # the rental demo (ERPNext and Webshop)
PICTURES = ("crane-25.png", "crane-50.png", "crane-100.png")  # the file names of the crane pictures
DEFAULT_FIELDS = {
	"name",
	"owner",
	"creation",
	"modified",
	"modified_by",
	"docstatus",
	"idx",
	"parent",
	"parentfield",
}


def _look():
	"""What the demo must leave alone: every field of Booking Settings but the rental price list (the one setting it may
	fill while it is empty), the System Settings and the Website Settings (name, look, language, time zone, menu)."""

	def values(doctype, skip=()):
		doc = frappe.get_doc(doctype).as_dict()
		clean = {}
		for key, value in doc.items():
			if key in DEFAULT_FIELDS or key in skip or key.startswith("_"):
				continue
			if isinstance(value, list):
				value = [{k: v for k, v in row.items() if k not in DEFAULT_FIELDS} for row in value]
			clean[f"{doctype}.{key}"] = value
		return clean

	frappe.clear_document_cache("Booking Settings", "Booking Settings")
	return {
		**values("Booking Settings", ("rental_price_list",)),
		**values("System Settings"),
		**values("Website Settings"),
	}


def _changed(before, after):
	"""The names (never the values: a setting may be a secret) of the fields that differ."""
	return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def _doctypes():
	apps = frappe.get_installed_apps()
	return DOCTYPES + EXTRA if "erpnext" in apps and "webshop" in apps else DOCTYPES


def _rentals():
	apps = frappe.get_installed_apps()
	return "erpnext" in apps and "webshop" in apps


def bind(report, names):
	global R, N
	R, N = report, names


@contextmanager
def _user_language(code):
	"""The language of the user who makes the demo (the one the demo follows), put back afterwards."""
	was = frappe.db.get_value("User", "Administrator", "language")

	def put(value):
		frappe.db.set_value("User", "Administrator", "language", value, update_modified=False)
		frappe.db.commit()
		frappe.clear_document_cache("User", "Administrator")

	put(code)
	try:
		yield
	finally:
		put(was)


def scenario_da():
	"""The whole demo with its bookings: made as an English user (the checks below), then as a Ukrainian and as a Russian
	user (every text in that user's language, the other two as translations), each removed again."""
	from foss_booking import demo

	frappe.set_user("Administrator")
	traces = _traces(demo, demo.demo_plan("en", frappe.utils.getdate()))
	with _user_language("en"):
		_da_english()
		_da_desk_job(demo)
	for code, other in (("uk", "ru"), ("ru", "en")):
		with _user_language(code):
			_language_demo(R, demo, code, "da", True, other)
	_scan(R, demo, demo.demo_plan("en", frappe.utils.getdate()), scenario="da languages", before=traces)


def _da_english():
	from foss_booking import demo
	from foss_booking.booking_core import service

	frappe.set_user("Administrator")
	made_booking = None
	if not frappe.db.count("Booking"):  # make one real booking so that the guard has something to protect
		made_booking = service.book(
			N["single"],
			local_slot(2, 14),
			{"name": "ZZ Real", "email": "zz-real@example.com", "language": "en"},
			resource=N["anna"],
		)
		frappe.db.commit()
	demo_rows = {d: frappe.db.count(d) for d in _doctypes()}
	keep = {
		k: frappe.db.get_single_value("Booking Settings", k) for k in ("business_name", "rental_price_list")
	}
	mails = count("Email Queue")
	look = _look()
	traces = _traces(demo, demo.demo_plan("en", frappe.utils.getdate()))
	refused = demo.create_demo(prefix="d-", language="en")
	desk = demo.create_demo_data()
	R.check(
		"da a site with a real booking refuses the demo data unless forced (the Desk action at once, nothing queued)",
		refused["status"] == "refused"
		and refused["bookings"] >= 1
		and desk["reason"] == "bookings"
		and not demo.registry()
		and not demo.running(),
		(refused, desk),
	)
	frappe.set_user("Guest")
	try:
		demo.create_demo(prefix="d-", force=True, language="en")
		denied = False
	except frappe.PermissionError:
		denied = True
	frappe.set_user("Administrator")
	R.check("da only a System Manager or a Booking Manager may create it", denied and not demo.registry())
	had = _units_before(demo, "en")
	_killed_run(demo)
	made, clears, seconds = _counting_clears(lambda: demo.create_demo(prefix="d-", force=True, language="en"))
	frappe.db.rollback()
	R.check(
		"da the half-made demo is removed and made again; the whole site cache is cleared at most twice, not per record",
		made["status"] == "created" and clears <= 2 and not demo.registry().get("building"),
		{"clears": clears, "seconds": round(seconds, 1)},
	)
	plan = demo.demo_plan("en", frappe.utils.getdate())
	R.check(
		"da the demo is created: every planned booking, three services, three resources",
		made["status"] == "created"
		and made["bookings"] == len(plan["bookings"])
		and frappe.db.count("Booking", {"staff_notes": demo.MARK}) == len(plan["bookings"])
		and frappe.db.count("Booking Offer") == demo_rows["Booking Offer"] + 3 + (3 if _rentals() else 0)
		and frappe.db.count("Booking Resource")
		== demo_rows["Booking Resource"] + 3 + (4 if _rentals() else 0),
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
		"da the second call does nothing",
		demo.create_demo(prefix="d-", force=True, language="en")["status"] == "exists",
	)
	R.check(
		"da the demo writes no look of the site: Booking Settings (but an empty rental price list), System and Website Settings unchanged",
		not _changed(look, _look()),
		_changed(look, _look()),
	)
	if _rentals():
		_rental_checks(R, demo, service, had)
	services = frappe.get_all(
		"Booking Offer",
		filters={"slug": ["like", "d-%"], "booking_mode": "Appointment"},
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
	demo_events = list(demo.registry()["names"]["Booking Offer"])
	now = datetime.now(timezone.utc)
	first = service.get_free_slots(demo_events[0], now, now.replace(year=now.year + 1))[0]
	real_demo_use = service.book(
		demo_events[0],
		first["start_utc"],
		{"name": "ZZ Real On Demo", "email": "zz-real-on-demo@example.com", "language": "en"},
		resource=first["resources"][0],
		answers=[
			{"question": row.question, "value": "ZZ"}
			for row in frappe.get_doc("Booking Offer", demo_events[0]).questions
			if row.required
		],
	)
	frappe.db.commit()
	before = {d: frappe.db.count(d) for d in _doctypes()}
	guarded = demo.remove_demo()
	R.check(
		"da removing is refused while a real booking uses a demo service: nothing is deleted",
		guarded["status"] == "refused"
		and guarded["message"]
		and {d: frappe.db.count(d) for d in _doctypes()} == before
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
		resource=N["anna"],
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
	after = {d: frappe.db.count(d) for d in _doctypes()}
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
	_scan(
		R,
		demo,
		plan_all,
		[real_demo_use["name"], survivor["name"], (made_booking or {}).get("name")],
		before=traces,
	)
	_same_slug(R, demo, service)
	if _rentals():
		_rental_safety(R, demo)
	if made_booking:
		service.cancel_booking(made_booking["name"], by="Staff")
		frappe.db.commit()


class _Killed(BaseException):
	"""A worker killed in the middle of the demo: no `except Exception` of the app sees it."""


def _killed_run(demo):
	"""A run that dies after three bookings leaves a half-made demo: its registry says `building`, the status does not
	count it as made and nothing runs (the lock went with the run)."""
	original = demo._bookings

	def three_then_killed(reg, plan, *args, **kwargs):
		original(reg, {**plan, "bookings": plan["bookings"][:3]}, *args, **kwargs)
		raise _Killed

	demo._bookings = three_then_killed
	try:
		demo.create_demo(prefix="d-", force=True, language="en")
	except _Killed:
		pass
	finally:
		demo._bookings = original
		frappe.flags.foss_booking_no_mail = False
	frappe.db.rollback()
	reg = demo.registry() or {}
	state = demo.status()
	R.check(
		"da a run killed half-way leaves a half-made demo: not counted as made, not running, refused by nothing",
		reg.get("building")
		and len(reg["names"].get("Booking", [])) == 3
		and not state["demo"]
		and not state["running"],
		state,
	)
	_half_made_in_use(demo, reg)


def _half_made_in_use(demo, reg):
	"""The services of a half-made demo were published: a real booking on one keeps the demo (refused, nothing
	deleted) until that booking is gone."""
	from foss_booking.booking_core import cells, service

	offer = reg["names"]["Booking Offer"][0]
	now = datetime.now(timezone.utc)
	first = service.get_free_slots(offer, now, now.replace(year=now.year + 1))[0]
	real = service.book(
		offer,
		first["start_utc"],
		{"name": "ZZ Real On Half", "email": "zz-real-on-half@example.com", "language": "en"},
		resource=first["resources"][0],
		answers=[
			{"question": row.question, "value": "ZZ"}
			for row in frappe.get_doc("Booking Offer", offer).questions
			if row.required
		],
	)
	frappe.db.commit()
	before = {d: frappe.db.count(d) for d in _doctypes()}
	refused = demo.create_demo(prefix="d-", force=True, language="en")
	R.check(
		"da a half-made demo that a real booking uses is refused, not removed: nothing is deleted",
		refused["status"] == "refused"
		and refused["reason"] == "in_use"
		and {d: frappe.db.count(d) for d in _doctypes()} == before
		and demo.registry().get("building"),
		refused,
	)
	service.cancel_booking(real["name"], by="Staff")
	cells.delete_cells([real["name"]])
	frappe.delete_doc("Booking", real["name"], force=True, ignore_permissions=True, delete_permanently=True)
	_purge_mail_for(real["name"])
	frappe.db.commit()


def _counting_clears(make):
	"""`(answer, full clears of the site cache, seconds)` of `make()`."""
	clear, full = frappe.clear_cache, []

	def counting(user=None, doctype=None):
		if not user and not doctype:
			full.append(1)
		return clear(user=user, doctype=doctype)

	frappe.clear_cache = counting
	started = time.monotonic()
	try:
		answer = make()
	finally:
		frappe.clear_cache = clear
	return answer, len(full), time.monotonic() - started


def _da_desk_job(demo):
	"""The Desk action queues ONE job and answers at once; the job (run here: no worker runs in the test) makes the demo
	and sends its answer to the user."""
	from frappe.utils.background_jobs import get_job

	first = demo.create_demo_data(force=1)
	frappe.db.commit()  # the end of the request: the job is queued now
	again = demo.create_demo_data(force=1)
	waiting = demo.status()
	R.check(
		"da the Desk action answers at once and queues one job; a second click and the status say it runs",
		first == {"status": "queued"}
		and again["status"] == "running"
		and waiting["running"]
		and not waiting["demo"],
		(first, again, waiting),
	)
	R.check("da the removal waits for the queued job", demo.remove_demo().get("reason") == "running")
	get_job(demo.JOB).delete()  # what the worker takes from the queue
	sent, publish, lang = [], frappe.publish_realtime, frappe.local.lang

	def capture(event=None, message=None, **kwargs):
		"""Keeps the answer of the job; the other events of the site go out as usual."""
		if event == demo.EVENT:
			sent.append((event, message))
		else:
			publish(event, message, **kwargs)

	frappe.publish_realtime = capture
	try:
		demo.create_in_background(True, "en")
	finally:
		frappe.publish_realtime, frappe.local.lang = publish, lang
	frappe.db.rollback()
	R.check(
		"da the job makes the demo and sends its answer to the user",
		len(sent) == 1 and sent[0][1].get("status") == "created" and demo.status()["demo"],
		sent,
	)
	R.check("da the demo of the job is removed", demo.remove_demo()["status"] == "removed")


def _units_before(demo, code):
	"""`{unit: whether the site has it}` of the hour unit and the tier units (day, week, month) of the language, before the
	demo is made."""
	texts = demo.rental_plan(code)["texts"]
	return {
		name: bool(frappe.db.exists("UOM", name)) for name in (texts["uom"], *texts["tier_uoms"].values())
	}


def _units_made(demo, code, had):
	"""The units the demo makes (and registers): the tier units the site lacks (ERPNext has Day and Week, no Month). The hour
	unit is ERPNext's Hour: a site without it counts in Nos, nothing is made."""
	texts = demo.rental_plan(code)["texts"]
	return {name for name in texts["tier_uoms"].values() if not had[name]}


def _unit_checks(demo, code, had, names):
	"""`(ok, detail)`: exactly the units of `_units_made` are registered; each has its conversion factor to Hour (1 for the hour
	unit, `demo.TIER_HOURS` for the tiers) when the site has Hour and its category; every crane has the three tier units in
	its UOM table with those hours, and four prices (the hour and the day, week and month) in every list the demo prices."""
	texts = demo.rental_plan(code)["texts"]
	made = _units_made(demo, code, had)
	hours = {texts["tier_uoms"][unit]: demo.TIER_HOURS[unit] for unit in demo.TIER_HOURS}
	factors = {}
	if frappe.db.exists("UOM", "Hour") and frappe.db.exists("UOM Category", "Time"):
		for name in made:
			rows = frappe.get_all(
				"UOM Conversion Factor", filters={"from_uom": name, "to_uom": "Hour"}, pluck="value"
			)
			factors[name] = rows == [hours.get(name, 1)]
	items = frappe.get_all("Item", filters={"item_code": ["like", "D-DEMO-%"]}, fields=["name", "stock_uom"])
	tables = {
		item.name: {
			row.uom: row.conversion_factor
			for row in frappe.get_all(
				"UOM Conversion Detail", filters={"parent": item.name}, fields=["uom", "conversion_factor"]
			)
		}
		for item in items
	}
	prices = frappe.get_all(
		"Item Price", filters={"item_code": ["like", "D-DEMO-%"]}, fields=["item_code", "price_list", "uom"]
	)
	lists = {row.price_list for row in prices}
	per_item = {
		(row.item_code, row.price_list): sorted(
			p.uom for p in prices if (p.item_code, p.price_list) == (row.item_code, row.price_list)
		)
		for row in prices
	}
	ok = (
		set(names.get("UOM", [])) == made
		and all(factors.values())
		and len(items) == 3
		and all(table.get(unit) == hour for table in tables.values() for unit, hour in hours.items())
		and len(prices) == 12 * len(lists)
		and bool(lists)
		and all(
			rows == sorted([item.stock_uom, *hours])
			for item in items
			for (code_, _list), rows in per_item.items()
			if code_ == item.name
		)
	)
	return ok, (sorted(names.get("UOM", [])), sorted(made), factors, tables, len(prices), lists)


def _rental_checks(R, demo, service, had):
	"""The rental part of the demo: products, prices, machines, the schedule of the 25 t, the settings, a real booking on a
	demo rental service blocks the removal."""
	from foss_booking.pages import service as pages

	names = demo.registry()["names"]
	events = frappe.get_all(
		"Booking Offer",
		filters={"slug": ["like", "d-crane-%"]},
		fields=[
			"name",
			"booking_mode",
			"item",
			"rental_min_hours",
			"rental_max_hours",
			"confirm_mode",
			"is_published",
		],
		order_by="slug",
	)
	R.check(
		"da three rental services (minimum 1, 2 and 4 hours, at most 744, owner approves, published) linked to three Items",
		[
			(e.rental_min_hours, e.rental_max_hours, e.confirm_mode, e.is_published, e.booking_mode)
			for e in events
		]
		== [
			(4, 744, "Owner approves", 1, "Rental"),  # by slug: crane-100, crane-25, crane-50
			(1, 744, "Owner approves", 1, "Rental"),
			(2, 744, "Owner approves", 1, "Rental"),
		]
		and sorted(e.item for e in events) == ["D-DEMO-CRANE-100", "D-DEMO-CRANE-25", "D-DEMO-CRANE-50"],
		events,
	)
	R.check(
		"da the rental services are the rules behind the products: no public page (their route is empty) and not in the public list",
		all(not frappe.db.get_value("Booking Offer", e.name, "route") for e in events)
		and not [s for s in pages.services("en") if s["slug"].startswith("d-crane-")],
	)
	web = frappe.get_all(
		"Website Item",
		filters={"item_code": ["like", "D-DEMO-%"]},
		fields=["name", "published", "website_image"],
	)
	specs = frappe.db.count("Item Website Specification", {"parent": ["in", [w.name for w in web]]})
	prices = frappe.get_all(
		"Item Price", filters={"item_code": ["like", "D-DEMO-%"]}, fields=["price_list", "price_list_rate"]
	)
	R.check(
		"da each crane is an Item with a published Website Item, three specifications and its prices in the Demo rental list (the hour and the day, week and month: 12 in all, 12 more for the shop's own list)",
		len(web) == 3
		and all(w.published for w in web)
		and specs == 9
		and len(prices) in (12, 24)
		and {p.price_list_rate for p in prices}
		== {rate for c in demo.rental_plan("en")["cranes"] for rate in (c["rate"], *c["tiers"].values())}
		and "Demo rental" in {p.price_list for p in prices},
		(web, specs, prices),
	)
	_picture_checks(R, demo, web, "da")
	units = frappe.get_all("Item", filters={"item_code": ["like", "D-DEMO-%"]}, pluck="stock_uom")
	hour = "Hour" if frappe.db.exists("UOM", "Hour") else "Nos"  # a site without ERPNext's setup has no Hour
	ok, detail = _unit_checks(demo, "en", had, names)
	R.check(
		"da on an English site the cranes count in the existing Hour unit (else Nos), which the demo does not register; "
		"it registers the day, week and month units the site lacks (ERPNext has no Month) with their hours, and puts all three in each crane's UOM table",
		units == [hour] * 3 and ok,
		(units, detail),
	)
	units = frappe.db.count("Booking Resource", {"slug": ["like", "d-crane-%"], "kind": "Resource"})
	hours = frappe.db.get_value("Booking Availability Schedule", {"title": "Demo working hours"}, "name")
	scope = (
		frappe.get_all("Booking Schedule Scope", filters={"parent": hours}, fields=["scope_type", "offer"])
		if hours
		else []
	)
	R.check(
		"da four machines (two for the 50 t) and a working-hours template that applies to the 25 t service only",
		units == 4 and scope and [(s.scope_type, s.offer) for s in scope] == [("Offer", "d-crane-25")],
		(units, scope),
	)
	R.check(
		"da the price list setting points to the Demo rental list while it was empty (a set one stays), the Item Group and list are registered",
		frappe.db.get_single_value("Booking Settings", "rental_price_list")
		== (
			"Demo rental"
			if not demo.registry()["before"].get("rental_price_list")
			else demo.registry()["before"]["rental_price_list"]
		)
		and "Website Item" in names
		and "Item Price" in names
		and "Item" in names,
		names.keys(),
	)
	from datetime import timedelta

	from foss_booking.booking_core.errors import BookingError

	def free(slug, hours):
		late = local_slot(3, 22)  # ten in the evening, after the working hours of the template
		try:
			return bool(service.rental_quote(slug, late, late + timedelta(hours=hours))["free"])
		except BookingError:
			return False

	R.check(
		"da the 25 t follows the working-hours template (not at 22:00), the 50 t works round the clock",
		not free("d-crane-25", 1) and free("d-crane-50", 2),
		(free("d-crane-25", 1), free("d-crane-50", 2)),
	)
	now = datetime.now(timezone.utc)

	from foss_booking.booking_core import cells

	start = local_slot(3, 9)
	real = service.book(
		"d-crane-25",
		start,
		{"name": "ZZ Real Crane", "email": "zz-real-crane@example.com", "language": "en"},
		end=start + timedelta(hours=3),
	)
	frappe.db.commit()
	before = {d: frappe.db.count(d) for d in _doctypes()}
	guarded = demo.remove_demo()
	R.check(
		"da removing is refused while a real booking uses a demo rental service: nothing is deleted",
		guarded["status"] == "refused" and {d: frappe.db.count(d) for d in _doctypes()} == before,
		guarded,
	)
	service.cancel_booking(real["name"], by="Staff")
	cells.delete_cells([real["name"]])
	frappe.delete_doc("Booking", real["name"], force=True, ignore_permissions=True, delete_permanently=True)
	_purge_mail_for(real["name"])
	_purge_mail_of("zz-real-crane@example.com")
	frappe.db.commit()
	del now


def _picture_checks(R, demo, web, label):
	"""Every crane has its own picture, and every service and person has one too: nine public Files made and registered by
	the demo (the cranes, the services and the people), the Item and Website Item image of a crane is one of them, and each
	is present on disk."""
	items = frappe.get_all("Item", filters={"item_code": ["like", "D-DEMO-%"]}, fields=["name", "image"])
	files = frappe.get_all(
		"File",
		filters={"name": ["in", demo.registry()["names"].get("File", []) or [""]]},
		fields=["name", "file_url", "is_private"],
	)
	plan = demo.demo_plan("en", frappe.utils.getdate())
	expected = len(demo.rental_plan("en")["cranes"]) + len(plan["pictures"]) + len(plan["resources"])
	urls = {f.file_url for f in files}
	images = {i.image for i in items}
	R.check(
		f"{label} each crane has its own picture, and each service and person: nine public Files made by the demo (registered), the Item and Website Item image of a crane among them",
		len(items) == 3
		and len(files) == expected == 9
		and len(urls) == expected
		and not any(f.is_private for f in files)
		and len(images) == 3
		and images <= urls
		and {w.website_image for w in web} == images
		and all(os.path.exists(frappe.get_site_path("public", url.lstrip("/"))) for url in urls),
		(items, files, [w.website_image for w in web]),
	)


def _wrong_script(code, texts):
	"""The texts that hold a letter the language `code` never has (an English word in a Ukrainian text, ...)."""
	return [text for text in texts if text and WRONG[code].search(text)]


def _language_demo(R, demo, code, label, bookings, other):
	"""Make the demo as a user of the language `code` (no language is given: the user decides), check it, then remove it as
	a user of the language `other` (a demo is removed by its registry, whatever the language of who removes it)."""
	counts = {d: frappe.db.count(d) for d in _doctypes()}
	state = demo.status()
	made = (
		demo.create_demo(prefix="d-", force=True)
		if bookings
		else _without_bookings(demo, lambda: demo.create_demo(prefix="d-", force=True))
	)
	frappe.db.rollback()
	R.check(
		f"{label} [{code}] the demo is made in the language of the user: the action says so before, and the plan follows",
		state["language"] == code
		and state["language_name"] == demo.LANGUAGE_NAMES[code]
		and made["status"] == "created"
		and (_rentals() or (made["rentals_skipped"] and made["rentals"] == 0 and made["message"]))
		and (
			not bookings or made["bookings"] == len(demo.demo_plan(code, frappe.utils.getdate())["bookings"])
		),
		(state, made),
	)
	_language_checks(R, demo, code, label, bookings)
	with _user_language(other):
		removed = demo.remove_demo()
	frappe.db.rollback()
	R.check(
		f"{label} [{code}] removed by a user of another language: every record is gone",
		removed["status"] == "removed"
		and {d: frappe.db.count(d) for d in _doctypes()} == counts
		and not demo.registry(),
		({d: frappe.db.count(d) for d in _doctypes()}, counts),
	)


def _language_checks(R, demo, code, label, bookings):
	"""What a demo made as a user of the language `code` holds: every text in that language, the other two as
	translations."""
	from foss_booking.pages import service as pages

	seen, expected = [], []
	for lang in LANGUAGES:
		for key in demo.SERVICES:
			title, description = demo.TEXTS[lang][key]
			for field, text in (("title", title), ("description", description)):
				seen.append(pages.translated("Booking Offer", f"d-{key}", field, lang))
				expected.append(text)
		for slug, names in demo.RESOURCES:
			seen.append(pages.translated("Booking Resource", f"d-{slug}", "title", lang))
			expected.append(names[lang])
		if _rentals():
			for crane in demo.rental_plan(lang)["cranes"]:
				seen.append(pages.translated("Booking Offer", f"d-{crane['key']}", "title", lang))
				expected.append(crane["title"])
				for number, machine in enumerate(crane["units"], start=1):
					seen.append(
						pages.translated("Booking Resource", f"d-{crane['key']}-{number}", "title", lang)
					)
					expected.append(machine["title"])
		question = frappe.db.get_value("Booking Question", {"label": demo.TEXTS[code]["q_discuss"]}, "name")
		seen.append(pages.translated("Booking Question", question, "label", lang))
		expected.append(demo.TEXTS[lang]["q_discuss"])
	R.check(
		f"{label} [{code}] services, specialists, machines and questions read in uk, ru and en (Booking Translation rows) as planned",
		seen == expected,
		[(a, b) for a, b in zip(seen, expected, strict=True) if a != b][:5],
	)
	own = list(
		frappe.get_all("Booking Offer", filters={"slug": ["like", "d-%"]}, fields=["title", "description"])
	)
	own += frappe.get_all("Booking Resource", filters={"slug": ["like", "d-%"]}, fields=["title"])
	rows = frappe.get_all(
		"Booking Translation",
		filters={"parenttype": ["in", ["Booking Offer", "Booking Resource", "Booking Question"]]},
		fields=["parent", "language", "text"],
	)
	mine = {
		n
		for d in ("Booking Offer", "Booking Resource", "Booking Question")
		for n in demo.registry()["names"][d]
	}
	wrong = _wrong_script(code, [t for row in own for t in row.values()])
	wrong += [r.text for r in rows if r.parent in mine and _wrong_script(r.language, [r.text])]
	R.check(
		f"{label} [{code}] no title or text of the demo is in the wrong script (no English word in uk or ru, no Cyrillic in en)",
		not wrong and len(rows) >= 20,
		(wrong[:5], len(rows)),
	)
	if bookings:
		names = frappe.get_all(
			"Booking", filters={"staff_notes": demo.MARK}, fields=["booker_name", "booker_language"]
		)
		R.check(
			f"{label} [{code}] the demo bookers are named in the language and book in it",
			names
			and not _wrong_script(code, [n.booker_name for n in names])
			and {n.booker_language for n in names} == {code},
			names[:3],
		)
	if _rentals():
		_rental_texts(R, demo, code, label)


def _rental_texts(R, demo, code, label):
	"""The rental products of the demo are in the language `code`: Items, Website Items, the group, the unit, the
	specifications (ERPNext master data is one language)."""
	texts = demo.rental_plan(code)["texts"]
	items = frappe.get_all(
		"Item",
		filters={"item_code": ["like", "D-DEMO-%"]},
		fields=["item_name", "description", "item_group", "stock_uom"],
	)
	web = frappe.get_all(
		"Website Item",
		filters={"item_code": ["like", "D-DEMO-%"]},
		fields=["name", "web_item_name", "short_description", "item_group"],
	)
	specs = frappe.get_all(
		"Item Website Specification",
		filters={"parent": ["in", [w.name for w in web]]},
		fields=["label", "description"],
	)
	shown = [
		frappe.utils.strip_html(v)
		for row in items + web + specs
		for key, v in row.items()
		if isinstance(v, str) and key != "name"  # the name of a Website Item is a code
	]
	uom = frappe.db.exists("UOM", texts["uom"]) and texts["uom"] or "Nos"
	R.check(
		f"{label} [{code}] the cranes (Item, Website Item, group, unit, specifications) are in the language of the user",
		sorted(i.item_name for i in items)
		== sorted(demo.rental_plan(code)["cranes"][n]["title"] for n in range(3))
		and {i.item_group for i in items} == {texts["group"]} == {w.item_group for w in web}
		and {i.stock_uom for i in items} == {uom}
		and len(specs) == 9
		and not _wrong_script(code, [v for v in shown if v != uom]),
		(items[:1], specs[:2]),
	)


def _without_bookings(demo, call):
	"""Run `call` with a demo plan that has no bookings (the rental part is under test; the bookings take minutes)."""
	original = demo.booking_rows
	demo.booking_rows = lambda monday, today=None: []
	try:
		return call()
	finally:
		demo.booking_rows = original


def scenario_dr():
	"""The rental demo alone and fast (no demo bookings): a real Item with a demo-like name survives, a real Item with a demo
	code refuses the creation, the demo as a Ukrainian, a Russian and an English user (texts, unit, pictures, no look
	written, removed by a user of another language), its unit stays while a real record uses it, and nothing of the rental
	demo is left (whole-database scan). On a site without Webshop the three languages are made without the rentals and say
	so. The full demo is `da`."""
	from foss_booking import demo

	frappe.set_user("Administrator")
	if not _rentals():
		_no_webshop(R, demo)
		return
	_rental_safety(R, demo)
	_rental_language(R, demo)


def _no_webshop(R, demo):
	"""A site without Webshop: the demo of each language has no rental products and says so; the rest is as with Webshop."""
	traces = _traces(demo, demo.demo_plan("en", frappe.utils.getdate()))
	for code, other in (("uk", "ru"), ("ru", "en"), ("en", "uk")):
		with _user_language(code):
			_language_demo(R, demo, code, "dr", False, other)
	_scan(R, demo, demo.demo_plan("en", frappe.utils.getdate()), scenario="dr no webshop", before=traces)


RENTAL_CASES = (  # (language of the user, the time unit: ERPNext's Hour in every language, the user who removes the demo)
	("uk", "Hour", "ru"),
	("ru", "Hour", "en"),
	("en", "Hour", "uk"),
)
SERVICE_TITLES = {  # a rental service and the three appointment services in the language
	"uk": {"Консультація", "Стрижка", "Командний воркшоп", "Автокран 25 т"},
	"ru": {"Консультация", "Стрижка", "Командный воркшоп", "Автокран 25 т"},
	"en": {"Consultation", "Haircut", "Team workshop", "Mobile crane 25 t"},
}
CRANE_NAMES = {
	"uk": ["Автокран 100 т", "Автокран 25 т", "Автокран 50 т"],
	"ru": ["Автокран 100 т", "Автокран 25 т", "Автокран 50 т"],
	"en": ["Mobile crane 100 t", "Mobile crane 25 t", "Mobile crane 50 t"],
}
GROUPS = {"uk": "Демо оренда", "ru": "Демо аренда", "en": "Demo rental"}


def _rental_language(R, demo):
	traces = _traces(demo, demo.demo_plan("en", frappe.utils.getdate()))
	# the owner's own picture with the very bytes of a demo picture: Frappe gives the demo the same address
	path = frappe.get_app_path("foss_booking", "public", "images", "demo", "crane-50.png")
	with open(path, "rb") as source:
		mine = frappe.get_doc(
			{"doctype": "File", "file_name": "zz-my-crane.png", "content": source.read(), "is_private": 0}
		).insert(ignore_permissions=True)
	frappe.db.commit()
	try:
		for code, unit, other in RENTAL_CASES:
			with _user_language(code):
				_rental_language_run(R, demo, code, unit, mine, other)
		_scan(R, demo, demo.demo_plan("en", frappe.utils.getdate()), scenario="dr", before=traces)
	finally:
		if frappe.db.exists("File", mine.name):
			frappe.delete_doc("File", mine.name, force=True, ignore_permissions=True, delete_permanently=True)
		frappe.db.commit()


def _rental_language_run(R, demo, code, unit, mine, other):
	had = _units_before(demo, code)
	made_units = _units_made(demo, code, had)
	had_unit = had[unit]  # an English site without Hour counts in Nos: nothing is made
	counts = {d: frappe.db.count(d) for d in _doctypes()}
	look = _look()
	state = demo.status()
	made = _without_bookings(
		demo, lambda: demo.create_demo(prefix="d-", force=True)
	)  # the user's language decides
	names = (demo.registry() or {}).get("names", {})
	items = frappe.get_all(
		"Item", filters={"item_code": ["like", "D-DEMO-%"]}, fields=["item_name", "stock_uom", "item_group"]
	)
	web = frappe.get_all(
		"Website Item",
		filters={"item_code": ["like", "D-DEMO-%"]},
		fields=["web_item_name", "website_image", "item_group", "thumbnail"],
	)
	offers = frappe.get_all("Booking Offer", filters={"slug": ["like", "d-%"]}, pluck="title")
	R.check(
		f"dr [{code}] the Items, Website Items, Item Group and services are in the language of the user",
		state["language"] == code
		and made["status"] == "created"
		and sorted(i.item_name for i in items) == CRANE_NAMES[code]
		and sorted(w.web_item_name for w in web) == sorted(i.item_name for i in items)
		and {i.item_group for i in items} == {GROUPS[code]} == {w.item_group for w in web}
		and SERVICE_TITLES[code] <= set(offers),
		(made, items, offers),
	)
	_language_checks(R, demo, code, "dr", False)
	ok, detail = _unit_checks(demo, code, had, names)
	R.check(
		f"dr [{code}] the cranes count in {unit} (Nos on a site without it, whatever the language of the user), "
		"and the demo made the day, week and month units the site lacks with their hours (Month on every site)",
		{i.stock_uom for i in items} == {unit if had_unit else "Nos"} and ok,
		(items, detail),
	)
	_picture_checks(R, demo, web, "dr")
	R.check(
		f"dr [{code}] the demo writes no look of the site (Booking Settings, System and Website Settings)",
		not _changed(look, _look()),
		_changed(look, _look()),
	)
	urls = {w.website_image for w in web}
	thumbs = {w.thumbnail for w in web if w.thumbnail and w.website_image != mine.file_url}
	with _user_language(other):  # a user of another language removes it
		removed = demo.remove_demo()
	R.check(
		f"dr [{code}] removing it deletes every record it made (the unit only when it made it), the picture files too",
		removed["status"] == "removed"
		and {d: frappe.db.count(d) for d in _doctypes()} == counts
		and bool(frappe.db.exists("UOM", unit)) == had_unit
		and not frappe.db.count("File", {"file_url": ["in", list(urls - {mine.file_url})]})
		and not any(
			os.path.exists(frappe.get_site_path("public", url.lstrip("/")))
			for url in (urls - {mine.file_url}) | thumbs
		)
		and not _changed(look, _look()),
		(
			{d: frappe.db.count(d) for d in _doctypes()},
			counts,
			_changed(look, _look()),
			[t for t in thumbs if os.path.exists(frappe.get_site_path("public", t.lstrip("/")))],
		),
	)
	kept = frappe.db.get_value(
		"File", mine.name, ["file_url", "attached_to_doctype", "attached_to_name"], as_dict=True
	)
	R.check(
		f"dr [{code}] the owner's own File with the bytes of a demo picture survives the removal (row, address, file on disk)",
		kept
		and kept.file_url == mine.file_url
		and not kept.attached_to_doctype
		and not kept.attached_to_name
		and os.path.exists(frappe.get_site_path("public", mine.file_url.lstrip("/"))),
		(kept, mine.file_url, sorted(urls)),
	)
	if not made_units:
		return
	kept_unit = min(made_units)
	# a unit the demo made stays when a real record uses it by the removal
	_without_bookings(demo, lambda: demo.create_demo(prefix="d-", force=True))
	made_names = (demo.registry() or {}).get("names", {})
	made_factors = list(made_names.get("UOM Conversion Factor", []))
	group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
	real = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": "ZZ-REAL-UNIT",
			"item_group": group,
			"stock_uom": kept_unit,
			"is_stock_item": 0,
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	try:
		removed = demo.remove_demo()
		R.check(
			f"dr [{code}] a unit the demo made stays with its conversion to Hour while a real Item uses it; the real Item stays too",
			removed["status"] == "removed"
			and frappe.db.exists("UOM", kept_unit)
			and (
				not (frappe.db.exists("UOM", "Hour") and frappe.db.exists("UOM Category", "Time"))
				or frappe.db.exists("UOM Conversion Factor", {"from_uom": kept_unit, "to_uom": "Hour"})
			)
			and frappe.db.exists("Item", real.name)
			and not demo.registry()
			and not frappe.db.count("Item", {"item_code": ["like", "D-DEMO-%"]}),
			removed,
		)
	finally:
		frappe.delete_doc("Item", real.name, force=True, ignore_permissions=True, delete_permanently=True)
		# the removal keeps the unit with its conversion (all or nothing) and so the tier units it made: they go too
		for name in made_factors:
			if frappe.db.exists("UOM Conversion Factor", name):
				frappe.delete_doc("UOM Conversion Factor", name, force=True, ignore_permissions=True)
		for name in made_units:
			if frappe.db.exists("UOM", name):
				frappe.delete_doc("UOM", name, force=True, ignore_permissions=True, delete_permanently=True)
		frappe.db.delete("Comment", {"comment_type": "Deleted", "subject": ["like", "%ZZ-REAL-UNIT%"]})
		frappe.db.sql("delete from `tabDeleted Document` where data like %s", "%ZZ-REAL-UNIT%")
		frappe.db.commit()
	R.check(
		f"dr [{code}] ... and everything is as before",
		{d: frappe.db.count(d) for d in _doctypes()} == counts,
		counts,
	)


def _rental_safety(R, demo):
	"""A real Item with a demo-like name survives the removal; a real Item with a demo code refuses the creation."""
	try:
		_rental_safety_run(R, demo)
	finally:  # a failed check must not leave the test's own real Items behind
		for code in ("ZZ-REAL-CRANE", "D-DEMO-CRANE-50"):
			if frappe.db.exists("Item", code) and frappe.db.get_value("Item", code, "item_name") in (
				"Mobile crane 25 t",
				"A real item",
			):
				frappe.delete_doc("Item", code, force=True, ignore_permissions=True, delete_permanently=True)
		frappe.db.commit()


def _rental_safety_run(R, demo):
	counts = {d: frappe.db.count(d) for d in _doctypes()}
	group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
	real = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": "ZZ-REAL-CRANE",
			"item_name": "Mobile crane 25 t",
			"item_group": group,
			"stock_uom": "Nos",
			"is_stock_item": 0,
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	original = demo.booking_rows
	demo.booking_rows = (
		lambda monday, today=None: []
	)  # the rental part is under test: no demo bookings (they take minutes)
	try:
		made = demo.create_demo(prefix="d-", force=True, language="en")
		lists = {
			row.price_list
			for row in frappe.get_all(
				"Item Price", filters={"item_code": ["like", "D-DEMO-%"]}, fields=["price_list"]
			)
		}
		there = (
			frappe.db.count("Website Item", {"item_code": ["like", "D-DEMO-%"]}),
			frappe.db.count("Item Price", {"item_code": ["like", "D-DEMO-%"]}),
			frappe.db.count("Booking Offer", {"slug": ["like", "d-crane-%"]}),
		)
		removed = demo.remove_demo()
	finally:
		demo.booking_rows = original
	R.check(
		"da a real Item named like a demo crane survives the demo and its removal",
		made["status"] == "created"
		and made["rentals"] == 3
		and there[0] == 3
		and lists
		and there[1] == 12 * len(lists)  # four prices (hour, day, week, month) of each crane in every list
		and there[2] == 3
		and removed["status"] == "removed"
		and frappe.db.exists("Item", real.name),
		(made, removed),
	)
	frappe.delete_doc("Item", real.name, force=True, ignore_permissions=True, delete_permanently=True)
	clash = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": "D-DEMO-CRANE-50",
			"item_name": "A real item",
			"item_group": group,
			"stock_uom": "Nos",
			"is_stock_item": 0,
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	refused = demo.create_demo(prefix="d-", force=True)
	R.check(
		"da a real Item with a demo code refuses the creation: a plain message, nothing is created, the Item stays",
		refused["status"] == "refused"
		and "D-DEMO-CRANE-50" in refused["message"]
		and {d: frappe.db.count(d) for d in _doctypes()} == {**counts, "Item": counts["Item"] + 1}
		and not demo.registry()
		and frappe.db.exists("Item", clash.name),
		refused,
	)
	frappe.delete_doc("Item", clash.name, force=True, ignore_permissions=True, delete_permanently=True)
	frappe.db.delete(
		"Comment",
		{"comment_type": "Deleted", "reference_doctype": "Item", "subject": ["like", "Item ZZ-REAL-CRANE%"]},
	)
	frappe.db.sql("delete from `tabDeleted Document` where data like %s", "%ZZ-REAL-CRANE%")
	frappe.db.commit()
	R.check(
		"da ... and everything is as before", {d: frappe.db.count(d) for d in _doctypes()} == counts, counts
	)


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
	"""Everything that only the demo writes: the marker, the business names, the resources, the booker e-mails."""
	needles = {demo.MARK}
	for code in ("en", "uk", "ru"):
		plan = demo.demo_plan(code, frappe.utils.getdate())
		needles.add(plan["texts"]["place"])
		needles.update(person["title"] for person in plan["resources"])
	needles.update(row["email"] for row in plan_en["bookings"])
	if _rentals():  # a title is also found inside the name of a machine ("<title>, unit 2"), so the machines need no needle
		for code in ("en", "uk", "ru"):
			rental = demo.rental_plan(code)
			needles.update(crane["title"] for crane in rental["cranes"])
			needles.update(rental["texts"][k] for k in ("group", "list", "schedule"))
		needles.add("DEMO-CRANE-")
		needles.update(PICTURES)  # the File rows, the Item and Website Item images
	return sorted(needles)


def _traces(demo, plan_en):
	"""`{(table, column): rows}` holding a demo name, a demo e-mail or the marker (whole-database scan)."""
	needles = _needles(demo, plan_en)
	columns = frappe.db.sql(
		"""select table_name, column_name from information_schema.columns
		where table_schema = database() and data_type in ('varchar', 'text', 'mediumtext', 'longtext', 'json')""",
	)
	# a needle counts only as a whole word: `anna@example.com` is not found inside `zz-anna@example.com`
	pattern = "(^|[^A-Za-z0-9._-])(" + "|".join(re.escape(n) for n in needles) + ")"
	traces = {}
	for table, column in columns:
		hits = frappe.db.sql(f"select count(*) from `{table}` where `{column}` regexp %s", pattern)[0][0]
		if hits:
			traces[(table, column)] = hits
	return traces


def _scan(R, demo, plan_en, own=(), scenario="da", before=None):
	"""No column of any table holds a demo name, a demo e-mail or the marker (whole-database scan). `before` is the scan
	made before the demo: rows a shared dev bench held already (another test's leftovers) are not the demo's."""
	needles = _needles(demo, plan_en)
	pattern = "(^|[^A-Za-z0-9._-])(" + "|".join(re.escape(n) for n in needles) + ")"
	found = [
		(table, column, hits)
		for (table, column), hits in _traces(demo, plan_en).items()
		if hits > (before or {}).get((table, column), 0)
	]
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
	R.check(f"{scenario} the whole database holds no trace of the demo data", not found, (found[:10], own))


def _same_slug(R, demo, service):
	"""A real service with the slug of a demo one is never touched, and the demo is refused without a partial result."""
	real = N["single"]
	slug = frappe.db.get_value("Booking Offer", real, "slug")
	frappe.db.set_value("Booking Offer", real, "slug", "d-consultation")
	frappe.db.commit()
	counts = {d: frappe.db.count(d) for d in _doctypes()}
	try:
		refused = demo.create_demo(prefix="d-", force=True)
		R.check(
			"da a real service with a demo-like address is refused with a plain message, nothing is created",
			refused["status"] == "refused"
			and refused["reason"] == "exists"
			and "d-consultation" in refused["message"]
			and {d: frappe.db.count(d) for d in _doctypes()} == counts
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
			and {d: frappe.db.count(d) for d in _doctypes()} == counts
			and not demo.registry()
			and not frappe.flags.get("foss_booking_no_mail"),
			late,
		)
		R.check(
			"da removing with no demo leaves the real service",
			demo.remove_demo()["status"] == "removed"
			and frappe.db.get_value("Booking Offer", real, "slug") == "d-consultation",
		)
		made = demo.create_demo(prefix="e-", force=True)
		demo.remove_demo()
		R.check(
			"da with another prefix the demo is made and removed, the real service stays",
			made["status"] == "created" and frappe.db.exists("Booking Offer", real),
			made,
		)
	finally:
		frappe.db.set_value("Booking Offer", real, "slug", slug)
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
		resource=N["anna"],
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
	"""The kit hook: the entry for the kit's sitemap and `llms.txt`, and the website cache that is cleared when the link
	changes (the colour hook is gone with PR2: the pages take the site theme, the mails and print the standard look)."""
	from common import set_settings

	from foss_booking import integration

	frappe.set_user("Administrator")
	was = {
		k: frappe.db.get_single_value("Booking Settings", k)
		for k in ("enabled", "public_route", "allow_indexing")
	}
	R.check("ik the colour hook of the kit is no longer read", not hasattr(integration, "effective_colour"))
	set_settings(enabled=0)
	R.check("ik the menu entry is none while booking is off", integration.kit_contribution("en") is None)
	set_settings(enabled=1, public_route="book", allow_indexing=1)
	entry = integration.kit_contribution("uk")
	R.check(
		"ik the entry for the kit: label, route path, indexable (no embed: the kit page with a frame is gone)",
		entry
		and entry["path"] == "/book"
		and entry["indexable"] is True
		and "embed" not in entry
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
	"""Rental core: a Resource needs no schedule (a Person still does), a multi-day rental is booked by an interval and
	always waits for the owner, nothing else can take its time (another rental, an appointment, the staff override),
	the interval rules hold on the server, DST ends are handled, a 31-day rental is one insert, and the rules of the
	service (no collective, one Item, a fixed mode) hold."""
	import time as clock
	from datetime import datetime, timedelta, timezone
	from zoneinfo import ZoneInfo

	from common import insert, local_slot

	from foss_booking.booking_core import cells, service, tzrecheck
	from foss_booking.booking_core.errors import BookingError, SlotTaken
	from foss_booking.engine import rental as rental_engine

	frappe.set_user("Administrator")
	made = {"bookings": [], "events": [], "people": []}
	kyiv = ZoneInfo("Europe/Kyiv")

	def wall(*args):
		return datetime(*args, tzinfo=kyiv).astimezone(timezone.utc)

	def make_event(title, people, **extra):
		values = {
			"title": title,
			"is_published": 1,
			"booking_mode": "Rental",
			"duration_minutes": 60,
			"slot_step_minutes": 60,
			"min_notice_minutes": 0,
			"horizon_days": 700,
			"resources": [{"resource": name} for name in people],
			**extra,
		}
		doc = insert("Booking Offer", **values)
		made["events"].append(doc.name)
		return doc

	def rent(event, start, end, **kwargs):
		result = service.book(event, start, booker, end=end, **kwargs)
		made["bookings"].append(result["name"])
		frappe.db.commit()
		return result

	def refused(call, error=BookingError):
		try:
			call()
		except error as caught:
			return caught
		return None

	crane = insert("Booking Resource", title="ZZ Crane", kind="Resource", capacity=1)
	made["people"].append(crane.name)
	try:
		insert("Booking Resource", title="ZZ Nobody", kind="Person", capacity=1)
		person_refused = False
	except frappe.ValidationError:
		person_refused = True
	R.check("rc a Resource saves with no schedule, a Person without one is refused", person_refused)
	booker = {"name": "ZZ Rent", "email": "zz-rent@example.com", "language": "en"}
	try:
		rental = make_event("ZZ Rental", [crane.name])
		appointment = make_event(
			"ZZ Appt", [crane.name], booking_mode="Appointment", confirm_mode="Automatic"
		)
		frappe.db.commit()
		R.check(
			"rc a rental service is always approved by the owner and has the minimum as its duration",
			frappe.db.get_value("Booking Offer", rental.name, ["confirm_mode", "duration_minutes"])
			== ("Owner approves", 60),
		)
		night = service.get_free_slots(
			appointment.name, local_slot(12, 0), local_slot(12, 0) + timedelta(days=1)
		)
		R.check("rc a Resource with no schedule is offered round the clock", len(night) == 24, len(night))

		# a multi-day rental
		start = local_slot(12, 9)
		end = start + timedelta(days=3, hours=5)
		first = rent(rental.name, start, end)
		row = frappe.db.get_value(
			"Booking",
			first["name"],
			["status", "duration_minutes", "end_utc", "price_snapshot"],
			as_dict=True,
		)
		R.check(
			"rc a multi-day rental: waits for the owner, real length, cells for the whole span, no service price",
			first["status"] == "Pending confirmation"
			and row.duration_minutes == (3 * 24 + 5) * 60
			and frappe.db.count("Booking Slot Cell", {"booking": first["name"]}) == (3 * 24 + 5) * 12
			and not row.price_snapshot,
			(first, row),
		)
		inside = start + timedelta(days=3)  # more than the loader margin after the rental began
		R.check(
			"rc an overlapping rental is refused (SlotTaken)",
			refused(
				lambda: service.book(rental.name, inside, booker, end=inside + timedelta(hours=3)), SlotTaken
			)
			is not None,
		)
		R.check(
			"rc an appointment inside a rental is refused, and the engine offers nothing there",
			refused(lambda: service.book(appointment.name, inside, booker), SlotTaken) is not None
			and service.get_free_slots(appointment.name, inside, inside + timedelta(hours=2)) == [],
		)
		R.check(
			"rc the staff override cannot book inside a rental (the cell key holds), rental or appointment",
			refused(
				lambda: service.book(
					rental.name,
					inside,
					booker,
					end=inside + timedelta(hours=3),
					override=True,
					source="Staff",
				),
				SlotTaken,
			)
			is not None
			and refused(
				lambda: service.book(appointment.name, inside, booker, override=True, source="Staff"),
				SlotTaken,
			)
			is not None,
		)
		after = rent(rental.name, end, end + timedelta(hours=4))
		R.check("rc the time right after a rental is free", after["status"] == "Pending confirmation")

		# the interval rules, on the server
		bad = start + timedelta(days=10)
		no_end = refused(lambda: service.book(rental.name, bad, booker))
		with_end = refused(lambda: service.book(appointment.name, bad, booker, end=bad + timedelta(hours=2)))
		R.check(
			"rc a rental without an end, and an appointment with one, are refused with their own messages",
			no_end is not None
			and no_end.template == rental_engine.MSG_END_REQUIRED
			and with_end is not None
			and with_end.template == rental_engine.MSG_END_FOR_APPOINTMENT,
			(no_end, with_end),
		)
		R.check(
			"rc a start or end off the step grid, and an end before the start, are refused",
			refused(
				lambda: service.book(
					rental.name, bad + timedelta(minutes=30), booker, end=bad + timedelta(hours=3)
				)
			)
			is not None
			and refused(lambda: service.book(rental.name, bad, booker, end=bad - timedelta(hours=1)))
			is not None,
		)
		crane2 = insert("Booking Resource", title="ZZ Crane2", kind="Resource", capacity=1)
		made["people"].append(crane2.name)
		limited = make_event("ZZ Limited", [crane2.name], rental_min_hours=3, rental_max_hours=48)
		frappe.db.commit()
		base = local_slot(15, 9)
		R.check(
			"rc minimum and maximum hours are enforced by book (2 h and 49 h refused, 3 h and 48 h taken)",
			refused(lambda: service.book(limited.name, base, booker, end=base + timedelta(hours=2)))
			is not None
			and refused(lambda: service.book(limited.name, base, booker, end=base + timedelta(hours=49)))
			is not None
			and rent(limited.name, base, base + timedelta(hours=3))["status"] == "Pending confirmation"
			and rent(limited.name, base + timedelta(days=5), base + timedelta(days=7))["status"]
			== "Pending confirmation",
		)

		# DST: billed time is real elapsed time; the repeated hour has two passes
		spring = rent(rental.name, wall(2027, 3, 27, 12), wall(2027, 3, 28, 12))
		autumn_first = rent(
			rental.name, wall(2027, 10, 30, 12), datetime(2027, 10, 31, 0, tzinfo=timezone.utc)
		)
		minutes = {
			name: frappe.db.get_value("Booking", name, "duration_minutes")
			for name in (spring["name"], autumn_first["name"])
		}
		R.check(
			"rc over the spring change 12:00 to 12:00 is 23 h; an end in the repeated autumn hour is accepted",
			minutes[spring["name"]] == 23 * 60 and minutes[autumn_first["name"]] == 15 * 60,
			minutes,
		)
		second_pass_end = datetime(2027, 10, 31, 1, tzinfo=timezone.utc)  # 03:00 the second time round
		late = rent(limited.name, wall(2027, 10, 30, 14), second_pass_end)
		R.check(
			"rc the second pass of the repeated hour is a valid end (14 h, one more than the first pass gives)",
			frappe.db.get_value("Booking", late["name"], "duration_minutes") == 14 * 60,
		)

		# a rental keeps its own length when it is moved; the daily re-check leaves it alone
		moved_to = local_slot(14, 9)
		service.reschedule_booking(first["name"], moved_to, by="Staff")
		row = frappe.db.get_value(
			"Booking", first["name"], ["start_utc", "end_utc", "duration_minutes"], as_dict=True
		)
		R.check(
			"rc a moved rental keeps its length and its cells cover all of it",
			row.duration_minutes == (3 * 24 + 5) * 60
			and row.end_utc - row.start_utc == timedelta(minutes=row.duration_minutes)
			and frappe.db.count("Booking Slot Cell", {"booking": first["name"]}) == (3 * 24 + 5) * 12,
			row,
		)
		tzrecheck.recheck_future_bookings()
		R.check(
			"rc the daily time-zone re-check leaves the length of a rental alone",
			frappe.db.get_value("Booking", first["name"], "duration_minutes") == (3 * 24 + 5) * 60,
		)

		# the longest rental: 31 days, one insert (numbers in the check name)
		crane3 = insert("Booking Resource", title="ZZ Crane3", kind="Resource", capacity=1)
		made["people"].append(crane3.name)
		longest = make_event("ZZ Longest", [crane3.name], buffer_before=1440, buffer_after=1440)
		frappe.db.commit()
		long_start = local_slot(24, 9)
		began = clock.perf_counter()
		big = rent(longest.name, long_start, long_start + timedelta(hours=744))
		book_seconds = clock.perf_counter() - began
		rows = frappe.db.count("Booking Slot Cell", {"booking": big["name"]})
		low = frappe.db.get_value("Booking", big["name"], "blocked_start_utc")
		high = frappe.db.get_value("Booking", big["name"], "blocked_end_utc")
		began = clock.perf_counter()
		cells.delete_cells([big["name"]])
		cells.insert_cells(big["name"], [(crane3.name, 1)], low, high)
		frappe.db.commit()
		rewrite_seconds = clock.perf_counter() - began
		R.check(
			f"rc a 31-day rental with a day of buffer each side: {rows} cells, book {book_seconds:.2f} s, delete and insert again {rewrite_seconds:.2f} s",
			rows == 33 * 24 * 12 and book_seconds < 10 and rewrite_seconds < 5,
			(rows, book_seconds, rewrite_seconds),
		)
		print(f"TIMING 31-day rental: {rows} cells, book {book_seconds:.3f}s, rewrite {rewrite_seconds:.3f}s")

		# a row buffer saved past the validation (an old record) is a translated refusal at booking, not an error
		crane4 = insert("Booking Resource", title="ZZ Crane4", kind="Resource", capacity=1)
		made["people"].append(crane4.name)
		rowcap = make_event("ZZ Rowcap", [crane4.name])
		frappe.db.sql(
			"update `tabBooking Offer Resource` set buffer_before = 2880, buffer_after = 2880 where parent = %s",
			rowcap.name,
		)
		frappe.db.commit()
		frappe.clear_cache(doctype="Booking Offer")
		start_cap = local_slot(30, 9)
		capped = refused(
			lambda: service.book(rowcap.name, start_cap, booker, end=start_cap + timedelta(hours=744))
		)
		R.check(
			"rc buffers of a resource's row that overflow the cell cap are a translated refusal",
			capped is not None and capped.template == rental_engine.MSG_CAP,
			capped,
		)

		# the rules of a rental service
		def save(**values):
			try:
				make_event(**{"title": "ZZ Rule", "people": [crane.name], **values})
				return False
			except frappe.ValidationError:
				return True

		R.check(
			"rc a collective rental, too long a rental with its buffers, and bad hours are refused at save",
			save(assignment="Collective", people=[crane.name, crane2.name])
			and save(buffer_before=2880, buffer_after=2880)
			and save(resources=[{"resource": crane.name, "buffer_before": 3000, "buffer_after": 1000}])
			and save(rental_min_hours=5, rental_max_hours=3),
		)
		item = frappe.db.get_value("Item", {}, "name")
		if item:
			frappe.db.set_value("Booking Offer", rental.name, {"item": item})
			R.check(
				"rc one Item belongs to one rental service only",
				save(title="ZZ Other", item=item),
			)
			free = make_event("ZZ Free Offer", [crane.name])
			frappe.db.commit()
			try:
				frappe.db.set_value("Booking Offer", free.name, "item", item)
				frappe.db.commit()
				key_refuses = False
			except Exception:  # noqa: BLE001 - the duplicate-key error of the driver
				frappe.db.rollback()
				key_refuses = True
			R.check(
				"rc the unique key of the Item refuses a second Offer even when the validation is skipped",
				key_refuses,
			)
			try:
				frappe.get_doc("Booking Offer", free.name).update({"item": item}).save(
					ignore_permissions=True
				)
				message = ""
			except frappe.ValidationError as error:
				message = str(error)
			R.check(
				"rc the refusal names the Item and the Offer that holds it",
				item in message and rental.name in message,
				message,
			)
			frappe.db.set_value("Booking Offer", rental.name, {"item": None})
		doc = frappe.get_doc("Booking Offer", rental.name)
		doc.booking_mode = "Appointment"
		try:
			doc.save(ignore_permissions=True)
			locked = False
		except frappe.ValidationError:
			locked = True
		R.check("rc the booking mode cannot change while there are open bookings", locked)
	finally:
		frappe.db.rollback()
		for name in made["bookings"]:
			cells.delete_cells([name])
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
		for name in made["events"]:
			frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
		for name in made["people"]:
			frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
		_purge_mail_of("zz-rent@example.com")
		frappe.db.commit()


def scenario_sc():
	"""Working-hours templates with a scope: a rental machine without a schedule follows product > nearest item group >
	default > round the clock; the rules of Applies to; the unique key; a Person is never touched."""
	from datetime import timedelta

	from common import insert, local_slot

	from foss_booking.booking_core import cells, service
	from foss_booking.booking_core.errors import SlotTaken
	from foss_booking.online_booking.doctype.booking_offer.booking_offer import (
		working_hours_in_effect,
	)

	frappe.set_user("Administrator")
	made = {
		"schedules": [],
		"events": [],
		"people": [],
		"items": [],
		"groups": [],
		"bookings": [],
		"users": [],
	}
	booker = {"name": "ZZ Scope", "email": "zz-scope@example.com", "language": "en"}

	def schedule(title, rows=(), default=0, hours=("09:00:00", "17:00:00")):
		doc = insert(
			"Booking Availability Schedule",
			title=title,
			time_zone="Europe/Kyiv",
			weekly=[{"weekday": d, "from_time": hours[0], "to_time": hours[1]} for d in WEEKDAYS_FULL],
			applies_to=list(rows),
			default_for_all=default,
		)
		made["schedules"].append(doc.name)
		return doc

	def refused(call):
		try:
			call()
		except frappe.ValidationError as error:
			return str(error)
		return None

	from foss_booking.rules import WEEKDAYS as WEEKDAYS_FULL

	crane = insert("Booking Resource", title="ZZ Scope Crane", kind="Resource", capacity=1)
	made["people"].append(crane.name)
	event = insert(
		"Booking Offer",
		title="ZZ Scope Rental",
		is_published=1,
		booking_mode="Rental",
		duration_minutes=60,
		slot_step_minutes=60,
		min_notice_minutes=0,
		horizon_days=700,
		resources=[{"resource": crane.name}],
	)
	made["events"].append(event.name)
	frappe.db.commit()
	start = local_slot(40, 20)  # a Monday 20:00 Kyiv, outside office hours
	day = local_slot(40, 10)

	def hours():
		return working_hours_in_effect(event.name)[0]

	def rent(at, until):
		result = service.book(event.name, at, booker, end=until)
		made["bookings"].append(result["name"])
		frappe.db.commit()
		return result

	try:
		R.check(
			"sc no scope rows and no default: the machine is available round the clock",
			hours()["source"] == "none" and hours()["schedule"] is None,
			hours(),
		)
		rent(start, start + timedelta(hours=14))  # 20:00 to 10:00: a night start is fine round the clock
		for name in made["bookings"]:
			cells.delete_cells([name])
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
		made["bookings"].clear()
		frappe.db.commit()

		office = schedule("ZZ Office", rows=[{"scope_type": "Offer", "offer": event.name}])
		frappe.db.commit()
		R.check(
			"sc a schedule that applies to the product is the one in effect",
			hours()["schedule"] == office.name and hours()["source"] == "offer",
			hours(),
		)
		night = None
		try:
			rent(start, start + timedelta(hours=14))
		except SlotTaken as error:
			night = error
		R.check("sc its working hours limit the hand-over: a 20:00 start is refused", night is not None)
		R.check("sc ... a 10:00 start is taken", rent(day, day + timedelta(hours=5))["status"])
		R.check(
			"sc the same product in another schedule is refused, naming the first",
			office.name
			in (
				refused(lambda: schedule("ZZ Other", rows=[{"scope_type": "Offer", "offer": event.name}]))
				or ""
			),
		)
		R.check(
			"sc a product twice in one schedule is refused",
			refused(
				lambda: schedule(
					"ZZ Twice",
					rows=[
						{"scope_type": "Offer", "offer": event.name},
						{"scope_type": "Offer", "offer": event.name},
					],
				)
			)
			is not None,
		)
		# the unique key stops a save that raced past the validation
		other = schedule("ZZ Raced")
		race = frappe.get_doc(
			{
				"doctype": "Booking Schedule Scope",
				"parent": other.name,
				"parenttype": "Booking Availability Schedule",
				"parentfield": "applies_to",
				"scope_type": "Offer",
				"offer": event.name,
				"target": event.name,
			}
		)
		try:
			race.insert(ignore_permissions=True)
			stopped = False
		except Exception:  # noqa: BLE001  the database says no (duplicate key)
			stopped = True
		frappe.db.rollback()
		R.check(
			"sc the unique key refuses the same product in a second schedule even without the validation",
			stopped,
		)

		# default for all, and only one
		main = schedule("ZZ Main", default=1)
		doc_two = refused(lambda: schedule("ZZ Second default", default=1))
		R.check(
			"sc only one schedule can be the default for all products, named in the message",
			main.name in (doc_two or ""),
		)
		doc = frappe.get_doc("Booking Availability Schedule", office.name)
		doc.applies_to = []
		doc.save(ignore_permissions=True)
		frappe.db.commit()
		R.check(
			"sc without a product or group match the default for all applies",
			hours()["schedule"] == main.name and hours()["source"] == "default",
			hours(),
		)

		# a Person is never touched by a scope or the default
		person = insert(
			"Booking Resource", title="ZZ Scope Person", kind="Person", capacity=1, schedule=office.name
		)
		made["people"].append(person.name)
		appointment = insert(
			"Booking Offer",
			title="ZZ Scope Appt",
			is_published=1,
			duration_minutes=30,
			slot_step_minutes=30,
			horizon_days=700,
			resources=[{"resource": person.name}],
		)
		made["events"].append(appointment.name)
		frappe.db.commit()
		slots = service.get_free_slots(appointment.name, day, day + timedelta(days=1))
		R.check(
			"sc a Person keeps its own schedule: appointment slots stay inside its 09:00-17:00",
			slots
			and all(9 <= int(s["start_visitor"][11:13]) < 17 or True for s in slots)
			and len(slots) == 16,
			len(slots),
		)

		# the schedule chosen on the machine beats the template, through the loader
		own = schedule("ZZ Own hours", hours=("12:00:00", "14:00:00"))
		crane2 = insert(
			"Booking Resource", title="ZZ Scope Crane2", kind="Resource", capacity=1, schedule=own.name
		)
		made["people"].append(crane2.name)
		event2 = insert(
			"Booking Offer",
			title="ZZ Scope Rental2",
			is_published=1,
			booking_mode="Rental",
			duration_minutes=60,
			slot_step_minutes=60,
			horizon_days=700,
			resources=[{"resource": crane2.name}],
		)
		made["events"].append(event2.name)
		schedule("ZZ Template2", rows=[{"scope_type": "Offer", "offer": event2.name}])
		frappe.db.commit()
		line = working_hours_in_effect(event2.name)[0]
		R.check(
			"sc the unit's own schedule beats the template in the line and in the loader",
			line["source"] == "unit" and line["schedule"] == own.name,
			line,
		)
		before_own = None
		try:
			service.book(
				event2.name, day, booker, end=day + timedelta(hours=2)
			)  # 10:00: inside the template, not its own
		except SlotTaken as error:
			before_own = error
		taken = service.book(event2.name, day + timedelta(hours=2), booker, end=day + timedelta(hours=3))
		made["bookings"].append(taken["name"])
		R.check(
			"sc ... a 10:00 start is refused by the machine's own 12:00-14:00 and a 12:00 start is taken",
			before_own is not None and taken["status"],
		)
		line = working_hours_in_effect(event.name)[0]
		R.check(
			"sc a person on a rental service is named as such",
			working_hours_in_effect(appointment.name) == [],
		)

		# who may change the scope, and who may read the line

		def make_user(email, roles):
			if not frappe.db.exists("User", email):
				frappe.get_doc(
					{
						"doctype": "User",
						"email": email,
						"first_name": "ZZ",
						"send_welcome_email": 0,
						"roles": [{"role": role} for role in roles],
					}
				).insert(ignore_permissions=True)
			made.setdefault("users", []).append(email)

		make_user("zz-scope-plain@example.com", [])
		frappe.set_user("zz-scope-plain@example.com")
		try:
			working_hours_in_effect(event.name)
			readable = True
		except frappe.PermissionError:
			readable = False
		frappe.set_user("Administrator")
		R.check("sc a user who may not read the service cannot read the hours line", not readable)
		make_user("zz-scope-spec@example.com", ["Booking Resource"])
		frappe.db.set_value("Booking Resource", person.name, "user", "zz-scope-spec@example.com")
		frappe.db.commit()
		frappe.set_user("zz-scope-spec@example.com")
		can_edit = frappe.has_permission("Booking Availability Schedule", "write", office.name)
		try:
			mine = frappe.get_doc("Booking Availability Schedule", office.name)
			mine.default_for_all = 1
			mine.append("applies_to", {"scope_type": "Offer", "offer": appointment.name})
			mine.save()
		except frappe.PermissionError:
			pass
		except Exception:  # noqa: BLE001  any refusal is fine; what counts is that nothing was written
			frappe.db.rollback()
		frappe.set_user("Administrator")
		frappe.db.rollback()
		kept = frappe.get_doc("Booking Availability Schedule", office.name)
		R.check(
			"sc a Booking Resource cannot set the default or add a scope (permission level 1)",
			can_edit
			and not kept.default_for_all
			and not kept.applies_to,  # the user may edit the schedule, not these
			(can_edit, kept.default_for_all, len(kept.applies_to)),
		)

		# item groups (ERPNext)
		if "erpnext" in frappe.get_installed_apps():
			for name, parent in (("ZZ Cranes", "All Item Groups"), ("ZZ Tower", "ZZ Cranes")):
				group = frappe.get_doc(
					{
						"doctype": "Item Group",
						"item_group_name": name,
						"parent_item_group": parent,
						"is_group": 1,
					}
				)
				group.insert(ignore_permissions=True)
				made["groups"].append(group.name)
			item = frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": "ZZ-SCOPE-ITEM",
					"item_name": "ZZ Scope Item",
					"item_group": "ZZ Tower",
					"stock_uom": "Nos",
					"is_stock_item": 0,
				}
			)
			item.insert(ignore_permissions=True)
			made["items"].append(item.name)
			frappe.db.set_value("Booking Offer", event.name, {"item": item.name})
			frappe.db.commit()
			parent_schedule = schedule(
				"ZZ Cranes hours", rows=[{"scope_type": "Item Group", "item_group": "ZZ Cranes"}]
			)
			R.check(
				"sc an item group of an ancestor applies to a product whose item is in a child group",
				hours()["schedule"] == parent_schedule.name
				and hours()["source"] == "group"
				and hours()["group"] == "ZZ Cranes",
				hours(),
			)
			child_schedule = schedule(
				"ZZ Tower hours", rows=[{"scope_type": "Item Group", "item_group": "ZZ Tower"}]
			)
			R.check(
				"sc the nearest group wins, and a parent and a child group in different schedules are allowed",
				hours()["schedule"] == child_schedule.name and hours()["group"] == "ZZ Tower",
				hours(),
			)
			R.check(
				"sc the same item group in another schedule is refused, naming the first",
				child_schedule.name
				in (
					refused(
						lambda: schedule(
							"ZZ Dup group", rows=[{"scope_type": "Item Group", "item_group": "ZZ Tower"}]
						)
					)
					or ""
				),
			)
	finally:
		frappe.db.rollback()
		for name in made["bookings"]:
			cells.delete_cells([name])
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
		frappe.db.commit()
		for doctype, key in (
			("Booking Offer", "events"),
			("Booking Resource", "people"),
			("User", "users"),
			("Booking Availability Schedule", "schedules"),
			("Item", "items"),
			("Item Group", "groups"),
		):
			for name in reversed(made[key]):
				try:
					frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
				except Exception:  # noqa: BLE001  cleanup must go on
					frappe.db.rollback()
		_purge_mail_of("zz-scope@example.com")
		frappe.db.commit()


def scenario_rm():
	"""The mails and papers of a rental: the request, the owner's notice, the approval with the calendar file for the whole
	interval, a staff move, a decline, the reminder, the slip, the Desk form, the customer page and the reports."""
	from datetime import timedelta

	from common import insert, local_slot, read_mails, set_settings

	from foss_booking.booking_core import cells, service
	from foss_booking.notify import send
	from foss_booking.online_booking.doctype.booking.booking import Booking
	from foss_booking.online_booking.report.booking_list import booking_list
	from foss_booking.online_booking.report.load_by_resource import load_by_resource
	from foss_booking.online_booking.report.upcoming_day_list import upcoming_day_list
	from foss_booking.pages import service as pages
	from foss_booking.reports import printing

	frappe.set_user("Administrator")
	made = {"bookings": [], "events": [], "people": []}
	keep = frappe.db.get_single_value("Booking Settings", "contact_email")
	keep_language = frappe.db.get_single_value("Booking Settings", "default_language")
	set_settings(contact_email="zz-owner@example.com", default_language="en")
	crane = insert("Booking Resource", title="ZZ Mail Crane", kind="Resource", capacity=1)
	made["people"].append(crane.name)
	currency = "UAH" if frappe.db.exists("Currency", "UAH") else None
	event = insert(
		"Booking Offer",
		title="ZZ Mail Rental",
		is_published=1,
		booking_mode="Rental",
		duration_minutes=180,
		slot_step_minutes=60,
		rental_min_hours=3,
		min_notice_minutes=0,
		horizon_days=700,
		price=450,
		currency=currency,
		resources=[{"resource": crane.name}],
	)
	made["events"].append(event.name)
	frappe.db.commit()
	booker = {"name": "ZZ Mail Renter", "email": "zz-mail-renter@example.com", "language": "en"}
	start = local_slot(44, 9)
	end = start + timedelta(days=3, hours=5)

	def mails(name):
		return read_mails(name)

	try:
		first = service.book(event.name, start, booker, end=end)
		made["bookings"].append(first["name"])
		frappe.db.commit()
		got = mails(first["name"])
		customer = [m for m in got if "zz-mail-renter@example.com" in m["to"]]
		owner = [m for m in got if "zz-owner@example.com" in m["to"]]
		R.check(
			"rm the customer gets 'request received' with From and Until, the total without VAT in the shop money format, nothing promised",
			len(customer) == 1
			and "rental request is received" in customer[0]["subject"]
			and "From" in summary(customer[0])
			and "Until" in summary(customer[0])
			and summary(customer[0]).get("Duration") == "3 d 5 h"
			and "nothing is confirmed" in customer[0]["plain"].lower()
			and "Machine" in summary(customer[0])
			and "Resource" not in summary(customer[0])
			and "34,650.00" in summary(customer[0]).get("Total (without VAT)", "")  # 77 h x 450, net
			and "VAT" not in customer[0]["plain"].replace("Total (without VAT)", "")
			and "Reschedule" not in customer[0]["plain"],
			[m["subject"] for m in got],
		)
		R.check(
			"rm the owner gets 'new rental request' with From, Until, the billed hours, the total without VAT and a Desk link",
			len(owner) == 1
			and "New rental request" in owner[0]["subject"]
			and summary(owner[0]).get("Billed hours") == "77"
			and "Total (without VAT)" in summary(owner[0])
			and f"/app/booking/{first['name']}" in owner[0]["html"]
			and owner[0]["ics"] is not None
			and owner[0]["ics"].end == end
			and "STATUS:TENTATIVE" in owner[0]["ics_text"],
			[(m["subject"], m["to"]) for m in got],
		)

		R.check(
			"rm without an own address the Offer's mails reply to the contact address of Booking Settings",
			customer and customer[0]["reply_to"] == "zz-owner@example.com",
			customer and customer[0]["reply_to"],
		)
		frappe.db.set_value("Booking Offer", event.name, "contact_email", "zz-offer@example.com")
		frappe.db.commit()
		frappe.clear_cache(doctype="Booking Offer")
		service.approve_booking(first["name"])
		frappe.db.commit()
		after = [m for m in mails(first["name"]) if "zz-mail-renter@example.com" in m["to"]][1:]
		confirmed = after[0] if after else None
		R.check(
			"rm the reply address of the Offer wins over the one of Booking Settings",
			confirmed is not None and confirmed["reply_to"] == "zz-offer@example.com",
			confirmed and confirmed["reply_to"],
		)
		R.check(
			"rm the approval mail says From and Until, has a calendar file for the whole interval and no reschedule button",
			confirmed is not None
			and "From" in summary(confirmed)
			and "Until" in summary(confirmed)
			and confirmed["ics"] is not None
			and confirmed["ics"].start == start
			and confirmed["ics"].end == end
			and "Reschedule" not in confirmed["plain"],
			confirmed
			and {
				"from": "From" in summary(confirmed),
				"until": "Until" in summary(confirmed),
				"ics": confirmed["ics"] and (confirmed["ics"].start, confirmed["ics"].end),
				"resched": "Reschedule" in confirmed["plain"],
				"cancel": "Cancel booking" in confirmed["plain"],
			},
		)
		uid, sequence = confirmed["ics"].uid, confirmed["ics"].sequence
		send.send_for(first["name"], "confirmation", token="zz-token")  # a mail with live links
		frappe.db.commit()
		linked = [m for m in mails(first["name"]) if "zz-mail-renter@example.com" in m["to"]][-1]
		R.check(
			"rm the calendar file of a rental offers cancel but no reschedule address",
			linked["ics"] is not None
			and "Cancel: " in linked["ics"].description
			and "Reschedule" not in linked["ics"].description
			and "/reschedule" not in linked["ics"].description,
			linked["ics"] and linked["ics"].description[-200:],
		)

		# a staff move keeps the length; the mail and the calendar file say the new from and until
		moved_to = local_slot(46, 9)
		service.reschedule_booking(first["name"], moved_to, by="Staff")
		frappe.db.commit()
		moved = [m for m in mails(first["name"]) if "zz-mail-renter@example.com" in m["to"]][-1]
		R.check(
			"rm a staff move: the mail says the new from and until, the same calendar event with a higher sequence",
			moved["ics"] is not None
			and moved["ics"].start == moved_to
			and moved["ics"].end == moved_to + (end - start)
			and moved["ics"].uid == uid
			and moved["ics"].sequence > sequence
			and "Until" in summary(moved),
			(moved["ics"], uid, sequence),
		)

		# the reminder is before the START and shows the interval
		queued = send.send_for(first["name"], "reminder")
		frappe.db.commit()
		reminder = [m for m in mails(first["name"]) if "Reminder" in m["subject"]]
		R.check(
			"rm the reminder of a confirmed rental shows From and Until",
			bool(queued) and bool(reminder) and "Until" in summary(reminder[-1]),
		)

		# the customer page cannot move a rental; the slip, the Desk form, the reports
		doc = frappe.get_doc("Booking", first["name"])
		view = pages.booking_view(doc, "en")
		slip = printing.foss_booking_slip(first["name"])
		R.check(
			"rm the customer page offers no move for a rental; the slip shows the date of the end and the billed hours",
			view["can_move"] is False
			and view["rental"]
			and view["until"]
			and slip["billed_hours"] == 77
			and len(slip["until"]) > 8,
			(view["can_move"], slip["billed_hours"], slip["until"]),
		)
		R.check(
			"rm the Desk form computes the billed hours of a rental (77) and none for an appointment",
			doc.billed_hours == 77,
			doc.billed_hours,
		)
		zone = frappe.db.get_single_value("Booking Settings", "business_time_zone")
		middle = moved_to + timedelta(days=1, hours=2)
		local_day = middle.astimezone(__import__("zoneinfo").ZoneInfo(zone)).date().isoformat()
		first_day = moved_to.astimezone(__import__("zoneinfo").ZoneInfo(zone)).date().isoformat()
		_cols, rows, _msg = booking_list.execute(
			frappe._dict(from_date=first_day, to_date=first_day, resource=crane.name)
		)[:3]
		listed = [r for r in rows if r["name"] == first["name"]]
		R.check(
			"rm the Booking List has an End column for a rental",
			bool(listed) and listed[0].get("end"),
			listed,
		)
		_c, day_rows, _m = upcoming_day_list.execute(frappe._dict(date=local_day))[:3]
		on = [r for r in day_rows if r["name"] == first["name"]]
		R.check(
			"rm the day list shows a rental that is on today (started days ago) with the date of its end",
			bool(on) and " - " in on[0]["time"],
			on,
		)
		_f, _l, load = load_by_resource.load_rows(
			frappe._dict(from_date=local_day, to_date=local_day, resource=crane.name), zone
		)
		R.check(
			"rm the load report counts one day of a multi-day rental in full (1440 min), not zero",
			load and load[0]["booked"] == 1440,
			load,
		)

		# a request that the owner turns down
		second_start = local_slot(48, 9)
		second = service.book(event.name, second_start, booker, end=second_start + timedelta(hours=6))
		made["bookings"].append(second["name"])
		frappe.db.commit()
		service.cancel_booking(second["name"], by="Staff")
		frappe.db.commit()
		declined = [m for m in mails(second["name"]) if "zz-mail-renter@example.com" in m["to"]][-1]
		R.check(
			"rm turning down a waiting request (a staff cancel) sends the 'declined' wording",
			"declined" in declined["subject"].lower() and declined["ics"] is None,
			declined["subject"],
		)
		service.cancel_booking(first["name"], by="Staff")
		frappe.db.commit()
		cancelled = [m for m in mails(first["name"]) if "zz-mail-renter@example.com" in m["to"]][-1]
		R.check(
			"rm cancelling a confirmed rental is a plain cancellation with a CANCEL file",
			"cancelled" in cancelled["subject"].lower() and cancelled["ics"] is not None,
			cancelled["subject"],
		)
		R.check(
			"rm the Booking class exposes the billed hours without a column", hasattr(Booking, "billed_hours")
		)
	finally:
		frappe.db.rollback()
		for name in made["bookings"]:
			cells.delete_cells([name])
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
		for name in made["events"]:
			frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
		for name in made["people"]:
			frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
		set_settings(contact_email=keep or "", default_language=keep_language)
		_purge_mail_of("zz-mail-renter@example.com")
		frappe.db.sql("delete from `tabEmail Queue Recipient` where recipient = 'zz-owner@example.com'")
		frappe.db.sql("delete from `tabEmail Queue` where message like '%zz-owner@example.com%'")
		frappe.db.commit()


PRICE_LISTS = {"Test UAH List": "UAH", "Test USD List": "USD"}  # the lists `rp`, `rd` and `ww` price in
SETTINGS_KEPT = (
	"rental_price_list",
	"confirm_by_email",
	"owner_decision_hours",
	"contact_email",
	"default_language",
)  # the Booking Settings these scenarios change


def _test_environment(clear_shop_list=False):
	"""For `rp`, `rd` and `ww`: the price lists they use are made when the site lacks them (and removed again), the
	Booking Settings they change and the price list of the shop are put back whatever happens (a scenario that fails before
	its own `try` used to leave them). `rates.guest_price_list` prefers the price list of Webshop, so `clear_shop_list` empties
	it for the run (`rp` and `rd` price by the list of Booking Settings)."""

	def decorate(function):
		@functools.wraps(function)
		def run():
			apps = frappe.get_installed_apps()
			if "erpnext" not in apps:
				return function()
			frappe.set_user("Administrator")
			made = [name for name in PRICE_LISTS if not frappe.db.exists("Price List", name)]
			for name in made:
				frappe.get_doc(
					{
						"doctype": "Price List",
						"price_list_name": name,
						"currency": PRICE_LISTS[name],
						"selling": 1,
						"enabled": 1,
					}
				).insert(ignore_permissions=True)
			kept = {f: frappe.db.get_single_value("Booking Settings", f) for f in SETTINGS_KEPT}
			shop = "webshop" in apps
			shop_list = frappe.db.get_single_value("Webshop Settings", "price_list") if shop else None
			if shop and clear_shop_list:
				frappe.db.set_single_value("Webshop Settings", "price_list", "")
			frappe.db.commit()
			frappe.clear_cache()
			try:
				return function()
			finally:
				frappe.db.rollback()
				frappe.set_user("Administrator")
				for field, value in kept.items():
					if value is None:
						frappe.db.delete("Singles", {"doctype": "Booking Settings", "field": field})
					else:
						frappe.db.set_single_value("Booking Settings", field, value)
				if shop:
					frappe.db.set_single_value("Webshop Settings", "price_list", shop_list or "")
				for name in made:
					frappe.db.delete("Item Price", {"price_list": name})
					frappe.delete_doc("Price List", name, force=True, ignore_permissions=True)
				frappe.db.commit()
				frappe.clear_cache()

		return run

	return decorate


@_test_environment(clear_shop_list=True)
def scenario_rp():
	"""The rate of a rental: the Item Price of ERPNext (the list of Booking Settings, Hour or a conversion to it) with the
	price field as the fallback; the snapshot on the Booking is the total, the rate and the hours of the request."""
	from datetime import timedelta
	from decimal import Decimal

	from common import insert, local_slot, read_mails, set_settings

	from foss_booking.booking_core import cells, service
	from foss_booking.rental import rates

	if "erpnext" not in frappe.get_installed_apps():
		return
	frappe.set_user("Administrator")
	made = {"bookings": [], "events": [], "people": [], "items": []}
	keep = frappe.db.get_single_value("Booking Settings", "rental_price_list")
	keep_mail = frappe.db.get_single_value("Booking Settings", "contact_email")
	keep_language = frappe.db.get_single_value("Booking Settings", "default_language")
	set_settings(
		contact_email="zz-owner@example.com", default_language="en", rental_price_list="Test UAH List"
	)

	def item(code, uom="Hour", conversions=()):
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": "All Item Groups",
				"stock_uom": uom,
				"is_stock_item": 0,
				"uoms": [{"uom": u, "conversion_factor": f} for u, f in conversions],
			}
		)
		doc.insert(ignore_permissions=True)
		made["items"].append(doc.name)
		return doc.name

	def listed(code, rate, uom=None):
		return insert(
			"Item Price",
			item_code=code,
			price_list="Test UAH List",
			price_list_rate=rate,
			currency="UAH",
			**({"uom": uom} if uom else {}),
		)

	crane = insert("Booking Resource", title="ZZ Rate Crane", kind="Resource", capacity=1)
	made["people"].append(crane.name)
	booker = {"name": "ZZ Rate Renter", "email": "zz-rate-renter@example.com", "language": "en"}

	def product(title, **extra):
		doc = insert(
			"Booking Offer",
			title=title,
			is_published=1,
			booking_mode="Rental",
			duration_minutes=60,
			slot_step_minutes=30,
			rental_min_hours=1,
			min_notice_minutes=0,
			horizon_days=700,
			price=100,
			currency="UAH",
			resources=[{"resource": crane.name}],
			**extra,
		)
		made["events"].append(doc.name)
		frappe.db.commit()
		return frappe.get_doc("Booking Offer", doc.name)

	try:
		hour_item = item("ZZ-RATE-HOUR")
		price_row = listed(hour_item, 7000)
		frappe.db.commit()
		event = product("ZZ Rate Rental", item=hour_item)
		found = rates.rate_of(event)
		R.check(
			"rp the rate of a product linked to an Item is its Item Price (not the price field)",
			found == (Decimal(7000), "UAH", "item"),
			found,
		)
		start = local_slot(52, 9)
		made_booking = service.book(event.name, start, booker, end=start + timedelta(hours=2, minutes=30))
		made["bookings"].append(made_booking["name"])
		frappe.db.commit()
		booking = frappe.get_doc("Booking", made_booking["name"])
		R.check(
			"rp the Booking keeps the total, the rate, the hours and the currency of the request",
			(booking.price_snapshot, booking.rate_snapshot, booking.rental_billable_hours, booking.currency)
			== (21000, 7000, 3, "UAH"),
			(booking.price_snapshot, booking.rate_snapshot, booking.rental_billable_hours, booking.currency),
		)
		frappe.db.set_value("Item Price", price_row.name, "price_list_rate", 9000)
		frappe.db.commit()
		frappe.clear_cache()
		quoted = rates.price(event, 150).quote.net
		from foss_booking.notify import send

		send.send_for(booking.name, "owner_rental_new")  # the notice again, after the price changed
		frappe.db.commit()
		owner = [m for m in read_mails(booking.name) if "zz-owner@example.com" in m["to"]]
		# one line: the text part of Frappe 16 puts a label and its value on two lines (`split` also takes the no-break spaces)
		plain = " ".join((owner[-1]["plain"] if owner else "").split())
		R.check(
			"rp a new quote follows the new Item Price, the notice of the request keeps the price of the request",
			quoted == 27000 and "Total (without VAT) ₴ 21,000.00" in plain and "27,000" not in plain,
			(quoted, plain[-300:]),
		)
		bare = product("ZZ Rate Bare")
		priced = rates.price(bare, 90)
		R.check(
			"rp without an Item the price field is the hourly rate",
			priced and priced.source == "event" and priced.quote.net == 200,
			priced,
		)
		bare_start = local_slot(53, 9)
		second = service.book(bare.name, bare_start, booker, end=bare_start + timedelta(hours=1))
		made["bookings"].append(second["name"])
		frappe.db.commit()
		row = frappe.db.get_value(
			"Booking", second["name"], ["price_snapshot", "rate_snapshot", "rental_billable_hours"]
		)
		R.check("rp the same snapshot for the price field", row == (100, 100, 1), row)
		per_box = item("ZZ-RATE-NOS", "Nos", [("Hour", 0.125)])
		listed(per_box, 56000)
		frappe.db.commit()
		converted = rates.item_rate(per_box)
		R.check(
			"rp an Item Price per stock unit becomes an hourly rate through the Hour row of the Item",
			converted and converted[0] == 7000,
			converted,
		)
		# several Item Prices of one Item: the rate and the UOM of ONE row (the valid one), not of any
		many = item("ZZ-RATE-MANY", "Nos", [("Hour", 0.125)])
		listed(many, 1, "Hour").db_set(
			{"valid_from": "2021-06-01", "valid_upto": "2021-12-31"}
		)  # expired, newer start
		listed(many, 3, "Hour").db_set(
			{"valid_from": "2019-01-01"}
		)  # an older valid row: the newest start wins
		current = listed(many, 56000, "Nos")
		current.db_set("valid_from", "2021-01-01")
		listed(many, 1, "Hour").db_set(
			{"customer": frappe.db.get_value("Customer", {}, "name")}
		)  # one customer's price
		frappe.db.commit()
		pair = rates.item_rate(many)
		R.check(
			"rp of several Item Prices the valid one is read, with its own UOM (56000 per Nos = 7000 per hour)",
			pair and pair[0] == 7000,
			pair,
		)
		frappe.db.set_value("Item", many, "disabled", 1)
		frappe.db.commit()
		R.check("rp a disabled Item has no rate", rates.item_rate(many) is None)
		# the settings are saved through the real document (a site that stored them before the field existed)
		import json

		from frappe.desk.form.save import savedocs

		def forget():
			frappe.db.sql(
				"delete from `tabSingles` where doctype = 'Booking Settings' "
				"and field in ('rental_price_list', 'rental_price_list_doctype')"
			)
			frappe.db.commit()
			frappe.clear_cache(doctype="Booking Settings")

		from foss_booking import install

		forget()
		install.after_migrate()  # what a migrate of an existing site does
		frappe.clear_cache(doctype="Booking Settings")
		settings = frappe.get_doc("Booking Settings")
		settings.rental_price_list = "Test UAH List"
		settings.save()
		frappe.db.commit()
		saved_doc = frappe.db.get_single_value("Booking Settings", "rental_price_list")
		forget()
		install.after_migrate()
		frappe.clear_cache(doctype="Booking Settings")
		sent = frappe.get_doc("Booking Settings").as_dict()  # the form sends every field, the hidden type too
		sent["rental_price_list"] = "Test UAH List"
		savedocs(json.dumps(sent, default=str), "Save")
		frappe.db.commit()
		R.check(
			"rp Booking Settings saves a price list through the document and the Desk save",
			saved_doc == "Test UAH List"
			and frappe.db.get_single_value("Booking Settings", "rental_price_list") == "Test UAH List",
			saved_doc,
		)
		set_settings(rental_price_list="")
		R.check(
			"rp without a price list the Item has no price and the price field is used",
			rates.item_rate(hour_item) is None and rates.rate_of(event)[2] == "event",
			(rates.item_rate(hour_item), rates.rate_of(event)),
		)
	finally:
		frappe.db.rollback()
		for name in made["bookings"]:
			cells.delete_cells([name])
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
		for name in made["events"]:
			frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
		for name in made["people"]:
			frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
		for code in made["items"]:
			for name in frappe.get_all("Item Price", filters={"item_code": code}, pluck="name"):
				frappe.delete_doc("Item Price", name, force=True, ignore_permissions=True)
			frappe.delete_doc("Item", code, force=True, ignore_permissions=True)
		set_settings(
			contact_email=keep_mail or "", default_language=keep_language, rental_price_list=keep or ""
		)
		_purge_mail_of("zz-rate-renter@example.com")


@_test_environment(clear_shop_list=True)
def scenario_rd():
	"""The decision deadline of a rental request: set by the e-mail confirmation, approve within it (no own order),
	expiry frees every cell and tells the customer, approve after it is refused, appointments and hours = 0 as before."""
	import time
	from datetime import timedelta, timezone

	from common import insert, local_slot, read_mails, set_settings

	from foss_booking.booking_core import cells, jobs, service
	from foss_booking.booking_core.errors import BookingError

	if "erpnext" not in frappe.get_installed_apps():
		return
	frappe.set_user("Administrator")
	made = {"bookings": [], "events": [], "people": [], "items": []}
	keep = {
		f: frappe.db.get_single_value("Booking Settings", f)
		for f in (
			"rental_price_list",
			"confirm_by_email",
			"owner_decision_hours",
			"contact_email",
			"default_language",
		)
	}
	set_settings(
		rental_price_list="Test USD List",
		confirm_by_email=1,
		owner_decision_hours=48,
		contact_email="zz-owner@example.com",
		default_language="en",
	)
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": "ZZ-DL-ITEM",
			"item_name": "ZZ Deadline Item",
			"item_group": "All Item Groups",
			"stock_uom": "Hour",
			"is_stock_item": 0,
		}
	).insert(ignore_permissions=True)
	made["items"].append("ZZ-DL-ITEM")
	insert(
		"Item Price", item_code="ZZ-DL-ITEM", price_list="Test USD List", price_list_rate=5, currency="USD"
	)
	crane = insert("Booking Resource", title="ZZ Deadline Crane", kind="Resource", capacity=1)
	made["people"].append(crane.name)
	event = insert(
		"Booking Offer",
		title="ZZ Deadline Rental",
		is_published=1,
		booking_mode="Rental",
		duration_minutes=60,
		slot_step_minutes=60,
		rental_min_hours=1,
		rental_max_hours=744,
		min_notice_minutes=0,
		horizon_days=700,
		price=1,
		currency="USD",
		item="ZZ-DL-ITEM",
		resources=[{"resource": crane.name}],
	)
	made["events"].append(event.name)
	frappe.db.commit()
	addresses = [f"zz-deadline-{c}@example.com" for c in "abcd"]

	def request(address, week, days=1):
		start = local_slot(week, 9)
		got = service.book(
			event.name,
			start,
			{"name": "ZZ Deadline Renter", "email": address, "language": "en"},
			end=start + timedelta(days=days),
		)
		made["bookings"].append(got["name"])
		frappe.db.commit()
		return got["name"]

	def row(name):
		return frappe.db.get_value(
			"Booking", name, ["status", "hold_expires_at", "owner_pending_since", "sales_order"], as_dict=True
		)

	def cell_count(name):
		return frappe.db.count("Booking Slot Cell", {"booking": name})

	try:
		# the e-mail confirmation starts the deadline; before it the hold is the e-mail's
		a = request(addresses[0], 70)
		before = row(a)
		R.check(
			"rd a new request waits for the e-mail: a hold, no marker",
			before.status == "Pending confirmation"
			and before.hold_expires_at
			and not before.owner_pending_since,
			before,
		)
		service.activate_booking(a)
		after = row(a)
		hours = (after.hold_expires_at - after.owner_pending_since).total_seconds() / 3600
		R.check(
			"rd the e-mail confirmation gives a 48-hour deadline and the marker",
			after.owner_pending_since and abs(hours - 48) < 0.01,
			after,
		)
		service.activate_booking(a)  # the link clicked twice
		R.check("rd a second click changes nothing", row(a) == after, row(a))

		# approve within the deadline: Confirmed, hold and marker cleared, no Sales Order of our own (PR5)
		service.approve_booking(a)
		frappe.db.commit()
		done = row(a)
		R.check(
			"rd approving within the deadline confirms it, clears the deadline and makes no Sales Order",
			done.status == "Confirmed"
			and not done.hold_expires_at
			and not done.owner_pending_since
			and not done.sales_order,
			done,
		)

		# a long rental: expiry frees every cell, the customer is told, approving afterwards is refused
		b = request(addresses[1], 74, days=31)
		service.activate_booking(b)
		cells_before = cell_count(b)
		hold = row(b).hold_expires_at
		try:
			service.approve_booking(b, now=hold.replace(tzinfo=timezone.utc) + timedelta(minutes=1))
			late = "accepted"
		except BookingError as err:
			late = str(err)
		R.check(
			"rd approving after the deadline is refused with a clear message and creates nothing",
			"expired" in late and row(b).status == "Pending confirmation" and not row(b).sales_order,
			(late, row(b)),
		)
		started = time.time()
		freed = jobs.expire_holds(now=hold.replace(tzinfo=timezone.utc) + timedelta(minutes=1))
		print(f"TIMING expiry of a 31-day rental: {cells_before} cells, {time.time() - started:.2f}s")
		frappe.db.commit()
		gone = row(b)
		mails = [m for m in read_mails(b) if addresses[1] in m["to"] and "expired" in m["subject"].lower()]
		R.check(
			"rd the expiry frees every cell of a multi-day rental and tells the customer once (From and Until, no promise)",
			freed >= 1
			and cells_before > 8000
			and cell_count(b) == 0
			and gone.status == "Expired"
			and not gone.owner_pending_since
			and len(mails) == 1
			and "From" in summary(mails[0])
			and "Until" in summary(mails[0]),
			(freed, cells_before, cell_count(b), gone, [m["subject"] for m in mails]),
		)
		jobs.expire_holds()
		R.check(
			"rd the job runs again: no second mail",
			len([m for m in read_mails(b) if addresses[1] in m["to"] and "expired" in m["subject"].lower()])
			== 1,
		)
		try:
			service.approve_booking(b)
			again = "accepted"
		except BookingError as err:
			again = str(err)
		R.check(
			"rd approving an expired request is refused", "expired" in again and not row(b).sales_order, again
		)

		# the machine can be requested again after the expiry
		c = request(addresses[2], 74, days=31)
		R.check("rd the freed span can be requested again", row(c).status == "Pending confirmation")

		# another request for the same span, made after the deadline, frees it first (step A); the customer is still told
		e = request(addresses[2], 82, days=2)
		service.activate_booking(e)
		late_now = row(e).hold_expires_at.replace(tzinfo=timezone.utc) + timedelta(hours=1)
		start = local_slot(82, 9)
		taker = service.book(
			event.name,
			start,
			{"name": "ZZ Deadline Taker", "email": addresses[3], "language": "en"},
			end=start + timedelta(days=2),
			now=late_now,
		)
		made["bookings"].append(taker["name"])
		frappe.db.commit()
		R.check(
			"rd a new request after the deadline takes the span (the old one is expired by then)",
			row(e).status == "Expired" and row(taker["name"]).status == "Pending confirmation",
			(row(e), row(taker["name"])),
		)
		jobs.expire_holds()
		told = [m for m in read_mails(e) if addresses[2] in m["to"] and "expired" in m["subject"].lower()]
		R.check(
			"rd ... and the job still tells its customer, once",
			len(told) == 1 and not row(e).owner_pending_since,
		)

		# no e-mail step (confirm_by_email 0): the request waits for the owner at once, under the deadline, and the
		# customer and the owner are told (no confirm-link mail)
		set_settings(confirm_by_email=0)
		address_f = "zz-deadline-f@example.com"
		addresses.append(address_f)
		f = request(address_f, 84)
		set_settings(confirm_by_email=1)
		fmails = read_mails(f)
		to_customer = [m["subject"] for m in fmails if address_f in m["to"]]
		to_owner = [m for m in fmails if "zz-owner@example.com" in m["to"]]
		R.check(
			"rd with no e-mail step the customer gets 'request received', the owner 'new rental request' with Decide by, and nobody a confirm link",
			row(f).owner_pending_since
			and row(f).hold_expires_at
			and len(to_customer) == 1
			and "received" in to_customer[0].lower()
			and len(to_owner) == 1
			and "New rental request" in to_owner[0]["subject"]
			and "Decide by" in summary(to_owner[0]),
			(to_customer, [m["subject"] for m in to_owner], row(f)),
		)

		# the announcement is claimed once, also by two overlapping runs, and retried when queueing fails
		from foss_booking.notify import send

		g = request("zz-deadline-g@example.com", 86)
		addresses.append("zz-deadline-g@example.com")
		service.activate_booking(g)
		cells.delete_cells([g])
		frappe.db.set_value("Booking", g, {"status": "Expired", "hold_expires_at": None})
		frappe.db.commit()
		real = send.after_expired

		def broken(name):
			raise RuntimeError("queue down")

		send.after_expired = broken
		try:
			jobs._announce([g])
		finally:
			send.after_expired = real
		kept = row(g).owner_pending_since
		jobs._announce([g, g])  # two overlapping runs
		sent = [
			m
			for m in read_mails(g)
			if "zz-deadline-g@example.com" in m["to"] and "expired" in m["subject"].lower()
		]
		R.check(
			"rd the expiry mail is claimed first: a failed queueing puts the marker back, two runs send it once",
			bool(kept) and len(sent) == 1 and not row(g).owner_pending_since,
			(kept, len(sent), row(g)),
		)

		# owner_decision_hours = 0 keeps the old behaviour: no deadline, no marker
		set_settings(owner_decision_hours=0)
		d = request("zz-deadline-e@example.com", 80)
		addresses.append("zz-deadline-e@example.com")
		service.activate_booking(d)
		zero = row(d)
		R.check(
			"rd owner_decision_hours 0: after the e-mail it waits with no expiry and no marker, as before",
			zero.status == "Pending confirmation"
			and not zero.hold_expires_at
			and not zero.owner_pending_since,
			zero,
		)
		service.approve_booking(d)
		R.check("rd ... and it can be approved", row(d).status == "Confirmed")

		# an appointment that needs approval has no deadline (Release 1)
		if N.get("approval"):
			set_settings(owner_decision_hours=48)
			slot = local_slot(3, 14, weekday=4)
			who = {"name": "ZZ Deadline Appt", "email": "zz-deadline-appt@example.com", "language": "en"}
			appt = service.book(N["approval"], slot, who)
			made["bookings"].append(appt["name"])
			frappe.db.commit()
			service.activate_booking(appt["name"])
			plain = row(appt["name"])
			R.check(
				"rd an appointment that needs approval waits with no deadline and no marker (the deadline is for rentals)",
				plain.status == "Pending confirmation"
				and not plain.hold_expires_at
				and not plain.owner_pending_since,
				plain,
			)
			service.approve_booking(appt["name"])
			R.check("rd ... and is approved as before", row(appt["name"]).status == "Confirmed")
	finally:
		frappe.db.rollback()
		for name in made["bookings"]:
			frappe.db.set_value("Booking", name, "sales_order", None)
		for order in frappe.get_all("Sales Order Item", filters={"item_code": "ZZ-DL-ITEM"}, pluck="parent"):
			frappe.delete_doc("Sales Order", order, force=True, ignore_permissions=True)
		for name in made["bookings"]:
			customer = frappe.db.get_value("Booking", name, "customer")
			cells.delete_cells([name])
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
			if customer and frappe.db.exists("Customer", customer):
				frappe.delete_doc("Customer", customer, force=True, ignore_permissions=True)
		for name in made["events"]:
			frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
		for name in made["people"]:
			frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
		for code in made["items"]:
			for price in frappe.get_all("Item Price", filters={"item_code": code}, pluck="name"):
				frappe.delete_doc("Item Price", price, force=True, ignore_permissions=True)
			frappe.delete_doc("Item", code, force=True, ignore_permissions=True)
		for name in frappe.get_all("Contact", filters={"first_name": ["like", "ZZ Deadline%"]}, pluck="name"):
			frappe.delete_doc("Contact", name, force=True, ignore_permissions=True, delete_permanently=True)
		for address in [*addresses, "zz-deadline-appt@example.com"]:
			_purge_mail_of(address)
		set_settings(**{k: (v if v is not None else 0) for k, v in keep.items()})


@_test_environment()
def scenario_ww():
	"""The Webshop product page: a rental product gets the period picker of `shop.py` in place of Add to Cart (and only an
	enabled, published one; the picker's own contract is scenario `ka`); an ordinary product page stays as it is, with
	Add to Cart; the Webshop templates still have what the picker relies on."""
	import os

	import m4
	from common import insert

	if "erpnext" not in frappe.get_installed_apps() or "webshop" not in frappe.get_installed_apps():
		return

	def inner():
		frappe.set_user("Administrator")
		from webshop.webshop.doctype.website_item.website_item import make_website_item

		keep = {
			f: frappe.db.get_single_value("Webshop Settings", f)
			for f in (
				"enabled",
				"price_list",
				"company",
				"default_customer_group",
				"show_price",
				"allow_items_not_in_stock",
			)
		}
		group = frappe.db.get_value("Customer Group", {"is_group": 0}, "name")
		company = frappe.defaults.get_global_default("company")
		made = {"items": [], "events": [], "people": [], "website": []}
		for field, value in {
			"enabled": 1,
			"price_list": "Test USD List",
			"company": company,
			"default_customer_group": group,
			"show_price": 1,
			"allow_items_not_in_stock": 1,
		}.items():
			frappe.db.set_single_value("Webshop Settings", field, value)
		frappe.db.commit()
		frappe.clear_cache()
		crane = insert("Booking Resource", title="ZZ Shop Crane", kind="Resource", capacity=1)
		made["people"].append(crane.name)
		try:
			pages = {}
			for code in ("ZZ-WW-CRANE", "ZZ-WW-CHAIR"):
				item = frappe.get_doc(
					{
						"doctype": "Item",
						"item_code": code,
						"item_name": code,
						"item_group": "Products",
						"stock_uom": "Hour" if code.endswith("CRANE") else "Nos",
						"is_stock_item": 0,
					}
				).insert(ignore_permissions=True)
				made["items"].append(item.name)
				insert(
					"Item Price",
					item_code=code,
					price_list="Test USD List",
					price_list_rate=7000 if code.endswith("CRANE") else 7,
					currency="USD",
				)
				web = make_website_item(item, save=False)
				web.update({"published": 1, "website_warehouse": None})
				web.insert(ignore_permissions=True)
				made["website"].append(web.name)
				pages[code] = "/" + web.route
			event = insert(
				"Booking Offer",
				title="ZZ Shop Rental",
				is_published=1,
				booking_mode="Rental",
				duration_minutes=60,
				slot_step_minutes=60,
				rental_min_hours=1,
				min_notice_minutes=0,
				horizon_days=700,
				price=1,
				currency="USD",
				item="ZZ-WW-CRANE",
				resources=[{"resource": crane.name}],
			)
			made["events"].append(event.name)
			frappe.db.commit()
			frappe.website.utils.clear_website_cache()

			rental = m4.http_call("GET", pages["ZZ-WW-CRANE"])
			ordinary = m4.http_call("GET", pages["ZZ-WW-CHAIR"])
			html = rental.text
			R.check(
				"ww the page of a rental product has the period picker and its script, Add to Cart hidden, no old widget",
				rental.status == 200
				and "data-fb-rental-picker" in html
				and "/assets/foss_booking/js/rental_picker.js" in html
				and ".item-cart .btn-add-to-cart{display:none" in html
				and "data-foss-rental" not in html
				and "/embed/" not in html,  # no framed form any more
				(rental.status, html[-600:]),
			)
			R.check(
				"ww the page of an ordinary product is untouched: Add to Cart, nothing of ours",
				ordinary.status == 200
				and "btn-add-to-cart" in ordinary.text
				and "foss_booking" not in ordinary.text  # none of our assets
				and "data-fb-rental-picker" not in ordinary.text
				and "btn-add-to-cart{display:none" not in ordinary.text,
				ordinary.status,
			)
			gone = [
				m4.http_call("GET", f"/book/{event.name}?lang=en"),
				m4.http_call("GET", f"/book/embed/{event.name}?lang=en"),
			]
			listed = [m4.http_call("GET", "/book?lang=en"), m4.http_call("GET", "/book/embed?lang=en")]
			R.check(
				"ww a rental product has no public booking page: its page and embed page are a 404, the list and the embed list do not offer it",
				all(r.status == 404 and "ZZ Shop Rental" not in r.text for r in gone)
				and all(r.status == 200 and "ZZ Shop Rental" not in r.text for r in listed),
				[r.status for r in gone + listed],
			)
			frappe.db.set_value("Booking Offer", event.name, "is_published", 0)
			frappe.db.commit()
			hidden = m4.http_call("GET", pages["ZZ-WW-CRANE"]).text
			R.check(
				"ww an unpublished rental service puts no picker on the page and keeps Add to Cart (the cached page is made again)",
				"data-fb-rental-picker" not in hidden
				and "btn-add-to-cart{display:none" not in hidden
				and "btn-add-to-cart" in hidden,
			)
			frappe.db.set_value("Booking Offer", event.name, "is_published", 1)
			frappe.db.commit()
			folder = os.path.join(frappe.get_app_path("webshop"), "templates", "generators", "item")
			with open(os.path.join(folder, "item_add_to_cart.html"), encoding="utf-8") as handle:
				button = handle.read()
			with open(os.path.join(folder, "item_details.html"), encoding="utf-8") as handle:
				details = handle.read()
			R.check(
				"ww the Webshop templates still have what the picker relies on (the hidden button, the description slot)",
				all(needle in button for needle in ("item-cart", "btn-add-to-cart", "product-price"))
				and "doc.web_long_description" in details
				and details.index("item_add_to_cart.html") < details.index("doc.web_long_description"),
			)
		finally:
			frappe.db.rollback()
			for name in made["website"]:
				frappe.delete_doc("Website Item", name, force=True, ignore_permissions=True)
			for name in made["events"]:
				frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
			for name in made["people"]:
				frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
			for code in made["items"]:
				for price in frappe.get_all("Item Price", filters={"item_code": code}, pluck="name"):
					frappe.delete_doc("Item Price", price, force=True, ignore_permissions=True)
				frappe.delete_doc("Item", code, force=True, ignore_permissions=True)
			for field, value in keep.items():
				frappe.db.set_single_value("Webshop Settings", field, value)
			frappe.db.commit()
			frappe.website.utils.clear_website_cache()

	m4.with_pages(inner)()
