"""The integration scenarios of the booking core (M3a) and of the e-mails (M3b) on a real site and a real MariaDB.

Run from the `sites` folder of a bench that has the app installed on a throw-away site (see AGENTS.md):

	cd <bench>/sites && ../env/bin/python <app>/tests/integration/run_all.py <site> [--only a,b,...] [--rounds N]

Scenarios (letters follow the milestone text): a concurrent duplicate, b forced IntegrityError, deadlock and timeout
injection, c real lock wait timeout, d round robin collision retry, e collective against single bookings, f hold
expiry and `activate_booking`, g cancel and reschedule, h seats, i ERPNext link, j DST day; and k free slots fed from
the database, l staff action and Resource actions, m limits, tokens, webhook, approval, n schema and job, o guards and hostile input, p limits under parallel requests; and (M3b)
q every mail kind in the Email Queue with its recipients, language, ICS and token link, r no mail on a clash and a failing
queue leaves the booking, s reminders exactly once with parallel workers, t purge, hostile names, rate limit, u reminders and purge on a site with an east and a west system zone, v a reschedule that
changes the resource and one to the same time; (M3c) w the SSRF matrix and the limits of the feed fetcher on a local HTTPS server, x the feed into the slots, the fail policy, the job, the Desk button and the final re-check of book, y guest requests, links, export and rate limits, z erasure (every table, a crash after each step, the owner's choices), zc two confirms and two jobs at the same moment, za the retention and purge job, zb the tz recheck; (M3d) zm the designed mail in the Email Queue, zn the Preview e-mail action, zr the seven script reports (numbers, permissions, CSV), zx EXPLAIN of the report queries on 50 000 rows, zw the Workspace with its number cards and charts, zp the print formats, zo the carried-over items of the M3c review; (M4, in `m4.py`, against a real `bench serve`) pa routes, headers, indexing and enabled off, pb GET changes nothing, pc the form booking and every refusal, pd the manage page, pe send me a new link, pf language and time zone, pg hostile markup in every page, ph the embed, pi hygiene of every page, pj the JSON endpoints, the slot cache and the limits, pk the walk without a script and the one-time address; (M5) da the demo data; (PR4, in `visibility.py`) vc the Connections counts, vb the item/employee backfill, vr the Rental tab of an Item, vk the Booking Calendar in a system zone that is not UTC.; (PR5, in `m6.py`) oa - oe the rental
lines of a Desk Quotation and Sales Order; (PR6, in `shop.py`) ka - kl the rental through the Webshop cart, sent as a
request, km the price tiers, kn the online payment of an approved order (needs the test app wayforpay for its paid half). The
fixtures are named `ZZ ...` and removed at the end. Exit code 1 when a check fails.
"""

import inspect
import multiprocessing
import os
import re
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zoneinfo import ZoneInfo

import frappe
import m3c
import m3d
import m4
import m5
import m6
import shop
import visibility
from common import (
	PREFIX,
	UTC,
	Report,
	booker,
	cells_of,
	connect,
	count,
	expected_cells,
	hold_lock,
	insert,
	iso,
	local_slot,
	make_fixtures,
	orphan_cells,
	queue_count,
	read_mails,
	run_reminder_workers,
	run_workers,
	set_settings,
	teardown,
)

KYIV = ZoneInfo("Europe/Kyiv")
R = Report()
N = {}
SITE = SITES = None
WORKERS = 8
ROUNDS = 5


def book(event, start, tag, resource=None, **extra):
	from foss_booking.booking_core import service

	return service.book(N[event], start, booker(tag), resource=N.get(resource), **extra)


def status(name):
	return frappe.db.get_value("Booking", name, "status")


def start_cell(instant):
	return instant.astimezone(UTC).replace(tzinfo=None, second=0, microsecond=0)


def summary(results):
	flat = [o for outcomes in results.values() for o in outcomes]
	kinds = {}
	for outcome in flat:
		key = "win" if outcome["ok"] else f"{outcome['status']}"
		kinds[key] = kinds.get(key, 0) + 1
	return kinds, max(o["seconds"] for o in flat)


# --- a: concurrent duplicate -------------------------------------------------------------------------------------


def scenario_a():
	from foss_booking.booking_core import cells

	mails = count("Email Queue")
	targets = [{"offer": N["single"], "resource": N["anna"]}]
	jobs = [  # 14 slots a day (09:00 to 15:30) on the weekdays of week 0: up to 70 rounds
		{
			"id": r,
			"kind": "book",
			"start": iso(local_slot(0, 9, weekday=r // 14) + timedelta(minutes=30 * (r % 14))),
			"targets": targets,
		}
		for r in range(ROUNDS)
	]
	results = run_workers(SITE, SITES, WORKERS, jobs)
	for r in range(ROUNDS):
		wins = [o for o in results[r] if o["ok"]]
		others = [o for o in results[r] if not o["ok"]]
		R.check(
			f"a round {r}: one winner of {WORKERS}, the rest 409",
			len(wins) == 1 and all(o["status"] == 409 for o in others) and len(others) == WORKERS - 1,
			[o.get("status") for o in others],
		)
	kinds, slowest = summary(results)
	R.check(
		"a totals", kinds == {"win": ROUNDS, "409": ROUNDS * (WORKERS - 1)}, f"{kinds}, slowest {slowest}s"
	)
	bookings = frappe.get_all("Booking", filters={"offer": N["single"]}, pluck="name")
	R.check("a no Booking of a loser remains", len(bookings) == ROUNDS, len(bookings))
	R.check(
		"a every Booking has all its cells, no more",
		bookings and all(len(cells_of(b)) == expected_cells(b) == 6 for b in bookings),
	)
	R.check("a no orphan cells, no booking without cells", orphan_cells() == (0, 0), orphan_cells())
	R.check(
		"a mails only for the winners: one booker confirmation each, none for a loser",
		count("Email Queue") == mails + ROUNDS,
		count("Email Queue") - mails,
	)
	R.check("a unique key is there", cells.ensure_cell_constraint() is False)


# --- b: injected errors through the real Database.sql wrapper ----------------------------------------------------


class Inject:
	"""Make the cursor raise a pymysql error for the next INSERTs into the cell table (the error goes through the real
	`Database.sql`, so a deadlock and a timeout arrive wrapped, a duplicate key arrives raw)."""

	def __init__(self, errno, text, times):
		import pymysql

		self.error = (pymysql.err.IntegrityError if errno == 1062 else pymysql.err.OperationalError)(
			errno, text
		)
		self.times, self.seen = times, 0

	def __enter__(self):
		cursor = frappe.db._cursor
		self.original = cursor.execute

		def execute(query, values=None):
			if "tabBooking Slot Cell" in query and query.lstrip().lower().startswith("insert"):
				self.seen += 1
				if self.seen <= self.times:
					raise self.error
			return self.original(query, values)

		cursor.execute = execute
		self.cursor = cursor
		return self

	def __exit__(self, *exc):
		self.cursor.execute = self.original


def session_timeout():
	return int(frappe.db.sql("select @@session.innodb_lock_wait_timeout")[0][0])


def scenario_b():
	from foss_booking.booking_core.errors import Busy, SlotTaken

	slot = local_slot(1, 10)
	before = session_timeout()
	bookings, cells_before = count("Booking"), count("Booking Slot Cell")

	def clean(label):
		R.check(
			f"b {label}: no Booking, no cell, no pending write, timeout restored",
			count("Booking") == bookings
			and count("Booking Slot Cell") == cells_before
			and frappe.db.transaction_writes == 0
			and session_timeout() == before,
		)

	with Inject(1062, "Duplicate entry 'x' for key 'unique_booking_cell'", 1) as inject:
		R.raises("b forced IntegrityError 1062 is a 409", SlotTaken, book, "single", slot, "b1", "anna")
	R.check("b the insert was really reached", inject.seen == 1, inject.seen)
	clean("duplicate")

	with Inject(1213, "Deadlock found when trying to get lock", 1) as inject:
		result = book("single", slot, "b2", "anna")
	R.check(
		"b one deadlock is retried and the booking succeeds", result["status"] == "Confirmed", inject.seen
	)
	frappe.db.sql("delete from `tabBooking Slot Cell` where booking = %s", result["name"])
	frappe.db.sql("delete from `tabBooking` where name = %s", result["name"])
	frappe.db.commit()

	with Inject(1213, "Deadlock found when trying to get lock", 2) as inject:
		R.raises("b a second deadlock is a 503", Busy, book, "single", slot, "b3", "anna")
	R.check("b both attempts were made", inject.seen == 2, inject.seen)
	clean("deadlock")

	with Inject(1205, "Lock wait timeout exceeded; try restarting transaction", 1):
		error = R.raises("b an injected lock wait timeout is a 503", Busy, book, "single", slot, "b4", "anna")
	R.check("b the 503 carries the status", error is not None and error.http_status == 503)
	clean("timeout")

	with Inject(1452, "Cannot add or update a child row", 1):
		R.raises("b any other database error is not swallowed", Exception, book, "single", slot, "b5", "anna")
	frappe.db.rollback()
	clean("other error")


# --- c: a real lock wait timeout ---------------------------------------------------------------------------------


def scenario_c():
	from foss_booking.booking_core.errors import Busy

	slot = local_slot(2, 12)
	before, bookings = session_timeout(), count("Booking")
	ctx = multiprocessing.get_context("spawn")
	ready = ctx.Event()
	holder = ctx.Process(
		target=hold_lock, args=(SITE, SITES, N["anna"], start_cell(slot).isoformat(" "), 12, ready)
	)
	holder.start()
	R.check("c the other connection holds a row lock", ready.wait(60))
	started = time.time()
	error = R.raises("c a real lock wait timeout is a 503", Busy, book, "single", slot, "c1", "anna")
	waited = time.time() - started
	R.check("c it waited about the short timeout, not the server default", 4 <= waited <= 9, f"{waited:.1f}s")
	R.check(
		"c nothing remains and the session timeout is restored",
		count("Booking") == bookings and session_timeout() == before,
	)
	R.check("c http status", error is not None and error.http_status == 503)
	holder.join(60)
	result = book("single", slot, "c2", "anna")
	R.check("c after the lock is gone the same slot books", result["status"] == "Confirmed")


# --- d: round robin ----------------------------------------------------------------------------------------------


def scenario_d():
	from foss_booking.booking_core import service
	from foss_booking.booking_core.errors import SlotTaken

	slot = local_slot(3, 10)
	taken = book("single", slot, "d0", "anna")
	original = service._offered
	service._offered = lambda ctx, start, now, chosen: [s.id for s in ctx.resources]  # a stale engine answer
	try:
		result = book("rr", slot, "d1")
		doc = frappe.get_doc("Booking", result["name"])
		R.check(
			"d a collision on the first candidate retries the next one",
			doc.resource == N["boris"],
			doc.resource,
		)
		R.check(
			"d the other booking is untouched and the retry left no stray cells",
			len(cells_of(taken["name"])) == 6
			and len(cells_of(result["name"])) == 6
			and orphan_cells() == (0, 0),
		)
		before = (count("Booking"), count("Booking Slot Cell"))
		R.raises("d every candidate taken is a 409", SlotTaken, book, "rr", slot, "d2")
		R.check("d and nothing remains", (count("Booking"), count("Booking Slot Cell")) == before)
	finally:
		service._offered = original
	# the round robin order: least recently booked first
	next_slot = local_slot(3, 11)
	first = book("rr", next_slot, "d3")
	second = book("rr", next_slot, "d4")
	R.check(
		"d two bookings of the same time go to two different resources, in order",
		{
			frappe.db.get_value("Booking", first["name"], "resource"),
			frappe.db.get_value("Booking", second["name"], "resource"),
		}
		== {N["anna"], N["boris"]},
	)
	R.raises("d a third has no one left", SlotTaken, book, "rr", next_slot, "d5")
	third_slot = local_slot(3, 13)
	d6 = book(
		"rr", local_slot(3, 12), "d6"
	)  # both were last booked at 11:00: the tie goes to the first (Anna)
	pick = book("rr", third_slot, "d7")  # Anna was booked later, so Boris is the least recently booked
	R.check(
		"d the least recently booked resource is picked",
		frappe.db.get_value("Booking", d6["name"], "resource") == N["anna"]
		and frappe.db.get_value("Booking", pick["name"], "resource") == N["boris"],
	)
	# real race: 8 processes, 2 resources: exactly 2 win
	race = local_slot(3, 14)
	results = run_workers(
		SITE,
		SITES,
		WORKERS,
		[{"id": 0, "kind": "book", "start": iso(race), "targets": [{"offer": N["rr"]}]}],
	)
	wins = [o for o in results[0] if o["ok"]]
	who = {frappe.db.get_value("Booking", o["name"], "resource") for o in wins}
	R.check(
		"d 8 processes on a 2-resource round robin slot: 2 win, 6 get 409",
		len(wins) == 2
		and who == {N["anna"], N["boris"]}
		and sum(1 for o in results[0] if o.get("status") == 409) == 6,
		summary(results)[0],
	)
	R.check("d no orphans", orphan_cells() == (0, 0))


# --- e: collective against single --------------------------------------------------------------------------------


def scenario_e():
	first = local_slot(4, 9)
	targets = (
		[{"offer": N["single"], "resource": N["anna"]}] * 3
		+ [{"offer": N["single"], "resource": N["boris"]}] * 3
		+ [{"offer": N["team"]}] * 2
	)
	rounds = 10
	jobs = [
		{"id": r, "kind": "book", "start": iso(first + timedelta(minutes=30 * r)), "targets": targets}
		for r in range(rounds)
	]
	results = run_workers(SITE, SITES, WORKERS, jobs)
	collective_wins = single_wins = 0
	for r in range(rounds):
		start = start_cell(first + timedelta(minutes=30 * r))
		rows = frappe.get_all(
			"Booking", filters={"start_utc": start}, fields=["name", "offer", "resource", "status"]
		)
		team = [b for b in rows if b.offer == N["team"]]
		singles = [b for b in rows if b.offer == N["single"]]
		ok = (len(team) == 1 and not singles) or (not team and 1 <= len(singles) <= 2)
		collective_wins += len(team)
		single_wins += len(singles)
		wins = sum(1 for o in results[r] if o["ok"])
		hard = [o for o in results[r] if not o["ok"] and o["status"] not in (409, 503)]
		R.check(
			f"e round {r}: one collective OR the singles win, nothing partial",
			ok and wins == len(rows) and not hard,
			(len(team), len(singles)),
		)
	bookings = frappe.get_all("Booking", filters={"offer": ["in", [N["team"], N["single"]]]}, pluck="name")
	partial = [b for b in bookings if len(cells_of(b)) != expected_cells(b)]
	R.check("e every booking has exactly the cells of all its participants", not partial, partial)
	for name in frappe.get_all("Booking", filters={"offer": N["team"]}, pluck="name"):
		per = frappe.db.sql(
			"select resource, count(*) from `tabBooking Slot Cell` where booking = %s group by resource",
			name,
		)
		R.check(
			"e a collective booking has the same cells for both resources",
			len(per) == 2 and per[0][1] == per[1][1] == 6,
			per,
		)
	R.check("e no orphans", orphan_cells() == (0, 0))
	kinds, slowest = summary(results)
	R.check(
		"e totals",
		True,
		f"{kinds}, collective wins {collective_wins}, single wins {single_wins}, slowest {slowest}s",
	)


# --- f: hold expiry and activate_booking -------------------------------------------------------------------------


def scenario_f():
	from foss_booking.booking_core import jobs, service
	from foss_booking.booking_core.errors import HoldEnded

	set_settings(confirm_by_email=1, enabled=1)
	now = datetime.now(UTC)
	later = now + timedelta(minutes=20)
	slot = local_slot(5, 10)
	pending = book("single", slot, "f1", "clara")
	R.check(
		"f a public booking is a hold with cells",
		pending["status"] == "Pending confirmation" and len(cells_of(pending["name"])) == 6,
	)
	live = service.get_free_slots(
		N["single"], iso(slot), iso(slot + timedelta(minutes=30)), resource=N["clara"]
	)
	over = service.get_free_slots(
		N["single"], iso(slot), iso(slot + timedelta(minutes=30)), resource=N["clara"], now=later
	)
	R.check("f a live hold blocks the slot, an over-due one frees it", not live and len(over) == 1)
	R.check(
		"f the job expires it and frees the cells",
		jobs.expire_holds(now=later) >= 1
		and status(pending["name"]) == "Expired"
		and not cells_of(pending["name"]),
	)
	R.raises(
		"f e-mail confirmation of an Expired booking: choose again",
		HoldEnded,
		service.activate_booking,
		pending["name"],
		now=later,
	)
	R.check("f ... and nothing changed", status(pending["name"]) == "Expired")
	late = service.activate_booking(pending["name"], paid=True, now=later)
	R.check(
		"f payment after expiry with a free slot confirms",
		late["status"] == "Confirmed" and len(cells_of(pending["name"])) == 6,
	)
	R.check("f and is idempotent", service.activate_booking(pending["name"], paid=True)["changed"] is False)

	taken_slot = local_slot(5, 11)
	b2 = book("single", taken_slot, "f2", "clara")
	jobs.expire_holds(now=later)
	set_settings(confirm_by_email=0)
	b3 = book("single", taken_slot, "f3", "clara", now=later)
	R.check("f another booking takes the freed slot", b3["status"] == "Confirmed")
	late2 = service.activate_booking(b2["name"], paid=True, now=later)
	doc = frappe.get_doc("Booking", b2["name"])
	R.check(
		"f payment after expiry with a taken slot: Needs attention, late_payment, no cells",
		late2["status"] == "Needs attention"
		and doc.attention_reason == "late_payment"
		and not cells_of(b2["name"]),
	)
	R.check("f the live booking keeps its cells", len(cells_of(b3["name"])) == 6)
	R.raises("f e-mail confirmation then: choose again", HoldEnded, service.activate_booking, b2["name"])

	# step A: the over-due hold that the job has not cleaned yet gives no false duplicate
	set_settings(confirm_by_email=1)
	step_slot = local_slot(5, 12)
	b4 = book("single", step_slot, "f4", "clara")
	set_settings(confirm_by_email=0)
	b5 = book("single", step_slot, "f5", "clara", now=later)
	R.check(
		"f step A expires an over-due foreign hold and the new booking wins",
		b5["status"] == "Confirmed" and status(b4["name"]) == "Expired" and not cells_of(b4["name"]),
	)

	# activate with a foreign over-due hold on the range and an own expired booking
	set_settings(confirm_by_email=1)
	slot6 = local_slot(5, 13)
	b6 = book("single", slot6, "f6", "clara")
	jobs.expire_holds(now=later)
	b7 = book("single", slot6, "f7", "clara", now=later)  # a hold again, over at later + 15
	very_late = later + timedelta(minutes=30)
	done = service.activate_booking(b6["name"], paid=True, now=very_late)
	R.check(
		"f activate clears a foreign over-due hold itself: no false duplicate",
		done["status"] == "Confirmed" and status(b7["name"]) == "Expired" and len(cells_of(b6["name"])) == 6,
	)
	# the e-mail path on a hold that is over but not yet cleaned
	slot8 = local_slot(5, 14)
	b8 = book("single", slot8, "f8", "clara")
	ok = service.activate_booking(b8["name"], now=later)
	R.check(
		"f e-mail confirmation of an over-due but uncleaned hold with a free slot confirms",
		ok["status"] == "Confirmed",
	)
	slot9 = local_slot(5, 15)
	b9 = book("single", slot9, "f9", "clara")
	set_settings(confirm_by_email=0)
	book("single", slot9, "f10", "clara", now=later)  # step A expires b9, takes the slot
	R.raises(
		"f e-mail confirmation of a hold that was expired by step A: choose again",
		HoldEnded,
		service.activate_booking,
		b9["name"],
	)
	set_settings(confirm_by_email=0)
	R.check("f no orphans", orphan_cells() == (0, 0), orphan_cells())


# --- g: cancel and reschedule ------------------------------------------------------------------------------------


def scenario_g():
	from foss_booking.booking_core import service
	from foss_booking.booking_core.errors import BookingError, SlotTaken
	from foss_booking.engine import hash_token

	slot = local_slot(6, 10)
	b = book("single", slot, "g1", "anna")
	token = b["token"]
	R.check(
		"g the stored token is a hash, never the token",
		frappe.db.get_value("Booking", b["name"], "token_hash") == hash_token(token) != token,
	)
	R.check(
		"g the token finds its booking, a wrong one and an unknown id do not",
		service.find_by_token(b["public_id"], token) == b["name"]
		and service.find_by_token(b["public_id"], token + "x") is None
		and service.find_by_token("nonexistent", token) is None
		and service.find_by_token(b["public_id"], None) is None,
	)
	doc = frappe.get_doc("Booking", b["name"])
	uid = doc.ics_uid
	moved = service.reschedule_booking(b["name"], slot + timedelta(hours=2), by="Staff")
	doc.reload()
	R.check(
		"g reschedule keeps the Booking and the UID, bumps the sequence, replaces the token",
		moved["name"] == b["name"]
		and doc.ics_uid == uid
		and doc.ics_sequence == 1
		and service.find_by_token(b["public_id"], token) is None
		and service.find_by_token(b["public_id"], moved["token"]) == b["name"],
	)
	cells = cells_of(b["name"])
	R.check(
		"g the old cells are gone and exactly the new ones are there",
		len(cells) == 6 and min(cells) == start_cell(slot + timedelta(hours=2)) and orphan_cells() == (0, 0),
	)
	R.check("g the old slot is free again", book("single", slot, "g2", "anna")["status"] == "Confirmed")
	blocker = book("single", slot + timedelta(hours=4), "g3", "anna")
	R.raises(
		"g a reschedule into a taken slot is a 409",
		SlotTaken,
		service.reschedule_booking,
		b["name"],
		slot + timedelta(hours=4),
		by="Staff",
	)
	R.check(
		"g ... and the old cells are intact (atomic)",
		len(cells_of(b["name"])) == 6
		and min(cells_of(b["name"])) == start_cell(slot + timedelta(hours=2))
		and frappe.db.get_value("Booking", b["name"], "ics_sequence") == 1,
	)
	# cancel
	result = service.cancel_booking(b["name"], by="Staff", reason="test")
	doc.reload()
	R.check(
		"g cancel: status, no cells, sequence + 1, who",
		result["status"] == "Cancelled"
		and not cells_of(b["name"])
		and doc.ics_sequence == 2
		and doc.cancelled_by == "Staff",
	)
	R.raises("g cancelling twice is refused", BookingError, service.cancel_booking, b["name"])
	R.check(
		"g the freed slot books again",
		book("single", slot + timedelta(hours=2), "g4", "anna")["status"] == "Confirmed",
	)
	R.raises(
		"g a cancelled booking cannot be rescheduled",
		BookingError,
		service.reschedule_booking,
		b["name"],
		slot + timedelta(hours=6),
	)
	# the cutoff of the booker
	frappe.db.set_value("Booking Offer", N["single"], "cancel_cutoff_hours", 24)
	frappe.db.set_value("Booking Offer", N["single"], "reschedule_cutoff_hours", 24)
	frappe.db.commit()
	soon = book(
		"single",
		datetime.now(UTC) + timedelta(hours=3),
		"g5",
		"boris",
		override=True,
		through="Desk",
		source="Staff",
	)
	far = book("single", local_slot(6, 10, weekday=1), "g6", "boris")
	R.raises(
		"g a booker may not cancel inside the cutoff",
		BookingError,
		service.cancel_booking,
		soon["name"],
		by="Booker",
	)
	R.raises(
		"g ... nor reschedule",
		BookingError,
		service.reschedule_booking,
		soon["name"],
		local_slot(6, 11, weekday=1),
		by="Booker",
	)
	R.check("g staff may", service.cancel_booking(soon["name"], by="Staff")["status"] == "Cancelled")
	R.check(
		"g a booker may cancel outside the cutoff",
		service.cancel_booking(far["name"], by="Booker")["status"] == "Cancelled",
	)
	frappe.db.set_value("Booking Offer", N["single"], "cancel_cutoff_hours", 0)
	frappe.db.set_value("Booking Offer", N["single"], "reschedule_cutoff_hours", 0)
	frappe.db.commit()
	# a race: two bookings reschedule into the same free slot
	x = book("single", local_slot(6, 9, weekday=2), "g7", "boris")
	y = book("single", local_slot(6, 10, weekday=2), "g8", "boris")
	target = local_slot(6, 15, weekday=2)
	results = run_workers(
		SITE,
		SITES,
		2,
		[{"id": 0, "kind": "reschedule", "start": iso(target), "booking": [x["name"], y["name"]]}],
	)
	wins = [o for o in results[0] if o["ok"]]
	R.check(
		"g two reschedules into one slot: exactly one wins, the other is a 409",
		len(wins) == 1 and sum(1 for o in results[0] if o.get("status") == 409) == 1,
		results[0],
	)
	R.check(
		"g the loser keeps its old cells, both bookings have all their cells",
		all(len(cells_of(n)) == 6 for n in (x["name"], y["name"]))
		and orphan_cells() == (0, 0)
		and max(
			frappe.get_all("Booking", filters={"name": ["in", [x["name"], y["name"]]]}, pluck="start_utc")
		)
		== start_cell(target),
	)
	R.check("g blocker untouched", len(cells_of(blocker["name"])) == 6)


# --- h: seats ----------------------------------------------------------------------------------------------------


def scenario_h():
	from foss_booking.booking_core.errors import SlotTaken

	slot = local_slot(7, 10)
	results = run_workers(
		SITE,
		SITES,
		5,
		[{"id": 0, "kind": "book", "start": iso(slot), "targets": [{"offer": N["seats"]}]}],
	)
	wins = [o["name"] for o in results[0] if o["ok"]]
	seats = sorted(frappe.db.get_value("Booking", n, "seat") for n in wins)
	R.check(
		"h capacity 2: 2 of 5 concurrent bookers win, on seats 1 and 2",
		len(wins) == 2 and seats == [1, 2] and sum(1 for o in results[0] if o.get("status") == 409) == 3,
		(seats, summary(results)[0]),
	)
	R.raises("h a third booker is a 409", SlotTaken, book, "seats", slot, "h1")
	other = local_slot(7, 11)
	one, two = book("seats", other, "h2"), book("seats", other, "h3")
	R.check(
		"h sequentially: seat 1, then seat 2",
		(
			frappe.db.get_value("Booking", one["name"], "seat"),
			frappe.db.get_value("Booking", two["name"], "seat"),
		)
		== (1, 2),
	)
	R.check(
		"h cells: 6 per booking, 2 per key",
		count("Booking Slot Cell", resource=N["room"]) == 6 * 4 and orphan_cells() == (0, 0),
	)


# --- i: ERPNext link ---------------------------------------------------------------------------------------------


def scenario_i():
	from foss_booking.booking_core import erp, service

	if not erp.erpnext_installed():
		return R.check("i ERPNext is not installed here: the link must stay silent", True)
	mails = count("Email Queue")
	booking_mails = count("Email Queue", reference_doctype="Booking")
	customer = insert(
		"Customer",
		customer_name=f"{PREFIX} Customer",
		customer_type="Individual",
		customer_group=frappe.db.get_value("Customer Group", {"is_group": 0}),
		territory=frappe.db.get_value("Territory", {"is_group": 0}),
	)
	contact = insert(
		"Contact",
		first_name=f"{PREFIX} Customer",
		email_ids=[{"email_id": f"{PREFIX.lower()}-cust@example.com", "is_primary": 1}],
		links=[{"link_doctype": "Customer", "link_name": customer.name}],
	)
	frappe.db.commit()
	slot = local_slot(8, 9)
	events = count("Event")
	new = service.book(N["single"], slot, booker("i1"), resource=N["anna"])
	doc = frappe.get_doc("Booking", new["name"])
	event = frappe.get_doc("Event", doc.event)
	R.check(
		"i a confirmed booking gets ONE Event mirror that sends no mail of its own (ours: one booker mail)",
		count("Event") == events + 1
		and event.send_reminder == 0
		and not event.sync_with_google_calendar
		and len(event.event_participants) == 1
		and not event.event_participants[0].email
		and count("Email Queue") == mails + 1
		and count("Email Queue", reference_doctype="Event") == 0,
	)
	R.check(
		"i the Event holds the booking time in the system zone",
		event.starts_on is not None and event.ends_on - event.starts_on == timedelta(minutes=30),
	)
	R.check(
		"i default: no Lead is created",
		not doc.lead
		and count("Lead", email_id=f"{PREFIX.lower()}-i1@example.com") == 0
		and not doc.erp_link_failed,
	)
	known = service.book(
		N["single"],
		slot + timedelta(hours=1),
		{"name": f"{PREFIX} Customer", "email": f"{PREFIX.lower()}-cust@example.com"},
		resource=N["anna"],
	)
	known_doc = frappe.get_doc("Booking", known["name"])
	R.check(
		"i a booker that is a Contact of a Customer: customer and contact are filled",
		known_doc.customer == customer.name and known_doc.contact == contact.name and not known_doc.lead,
	)
	set_settings(create_lead=1)
	lead_booking = service.book(N["single"], slot + timedelta(hours=2), booker("i2"), resource=N["anna"])
	lead_doc = frappe.get_doc("Booking", lead_booking["name"])
	R.check(
		"i create_lead on: a Lead is created and linked",
		lead_doc.lead
		and lead_doc.created_lead == 1
		and count("Lead", email_id=f"{PREFIX.lower()}-i2@example.com") == 1,
	)
	again = service.book(N["single"], slot + timedelta(hours=3), booker("i2"), resource=N["anna"])
	again_doc = frappe.get_doc("Booking", again["name"])
	R.check(
		"i the same address reuses the Lead",
		again_doc.lead == lead_doc.lead
		and again_doc.created_lead == 0
		and count("Lead", email_id=f"{PREFIX.lower()}-i2@example.com") == 1,
	)
	set_settings(create_lead=0)
	# collective: one Event, all participants
	team = service.book(N["team"], slot + timedelta(hours=4), booker("i3"))
	team_doc = frappe.get_doc("Booking", team["name"])
	R.check(
		"i a collective booking has ONE Event with every resource",
		team_doc.event
		and len(frappe.get_doc("Event", team_doc.event).event_participants) == 2
		and {r.event for r in team_doc.resource_rows} == {team_doc.event},
	)
	# reschedule moves it, cancel deletes it
	before = frappe.db.get_value("Event", doc.event, "starts_on")
	service.reschedule_booking(new["name"], slot + timedelta(hours=6), by="Staff")
	R.check(
		"i reschedule moves the Event, no second one",
		frappe.db.get_value("Event", doc.event, "starts_on") != before and count("Event") == events + 5,
	)
	service.cancel_booking(new["name"])
	R.check(
		"i cancel deletes the Event and clears the link",
		not frappe.db.exists("Event", doc.event) and not frappe.db.get_value("Booking", new["name"], "event"),
	)
	# a failure never loses the booking
	failures = count("Error Log", reference_doctype="Booking")
	original = erp._sync_event

	def broken(_doc):
		raise RuntimeError("calendar is down")

	erp._sync_event = broken
	try:
		hurt = service.book(N["single"], slot + timedelta(hours=7), booker("i4"), resource=N["anna"])
	finally:
		erp._sync_event = original
	hurt_doc = frappe.get_doc("Booking", hurt["name"])
	R.check(
		"i a failing link: the booking stays Confirmed with its cells, the flag is set, the error is logged",
		hurt_doc.status == "Confirmed"
		and hurt_doc.erp_link_failed == 1
		and len(cells_of(hurt["name"])) == 6
		and count("Error Log", reference_doctype="Booking") == failures + 1
		and not hurt_doc.event,
	)
	erp.finalize_confirmation(hurt["name"])
	R.check(
		"i a later run of the link repairs it and clears the flag",
		frappe.db.get_value("Booking", hurt["name"], "erp_link_failed") == 0
		and frappe.db.get_value("Booking", hurt["name"], "event"),
	)
	# without ERPNext
	erp.erpnext_installed, saved = (lambda: False), erp.erpnext_installed
	try:
		plain = service.book(N["single"], local_slot(8, 9, weekday=1), booker("i5"), resource=N["anna"])
	finally:
		erp.erpnext_installed = saved
	plain_doc = frappe.get_doc("Booking", plain["name"])
	R.check(
		"i without ERPNext nothing is linked and no flag is set",
		not plain_doc.event and not plain_doc.erp_link_failed and plain_doc.status == "Confirmed",
	)
	R.check(
		"i the mirror queued no mail of its own (only ours, of the bookings)",
		count("Email Queue", reference_doctype="Event") == 0
		and count("Email Queue") == mails + count("Email Queue", reference_doctype="Booking") - booking_mails,
	)


# --- j: DST ------------------------------------------------------------------------------------------------------


def scenario_j():
	from foss_booking.booking_core import service

	def local_times(slots):
		from zoneinfo import ZoneInfo

		return [
			datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00"))
			.astimezone(ZoneInfo("Europe/Kyiv"))
			.strftime("%H:%M")
			for s in slots
		]

	now = datetime(2026, 10, 1, tzinfo=UTC)
	low, high = datetime(2026, 10, 24, 20, tzinfo=UTC), datetime(2026, 10, 25, 6, tzinfo=UTC)
	slots = service.get_free_slots(N["night"], iso(low), iso(high), visitor_zone="Europe/Kyiv", now=now)
	R.check(
		"j fall back (2026-10-25): the repeated hour is offered twice",
		local_times(slots)
		== ["02:00", "02:30", "03:00", "03:30", "03:00", "03:30", "04:00", "04:30", "05:00", "05:30"],
		local_times(slots),
	)
	first = service.book(N["night"], datetime(2026, 10, 25, 0, 30, tzinfo=UTC), booker("j1"), now=now)
	second = service.book(N["night"], datetime(2026, 10, 25, 1, 30, tzinfo=UTC), booker("j2"), now=now)
	a, b = (frappe.get_doc("Booking", x["name"]) for x in (first, second))
	R.check(
		"j both 03:30 bookings are different instants: same wall time, offsets +3 and +2, 6 cells each",
		a.start_local == b.start_local == datetime(2026, 10, 25, 3, 30)
		and (a.start_utc_offset_minutes, b.start_utc_offset_minutes) == (180, 120)
		and len(cells_of(a.name)) == len(cells_of(b.name)) == 6
		and not set(cells_of(a.name)) & set(cells_of(b.name)),
	)
	from foss_booking.booking_core.errors import SlotTaken

	R.raises(
		"j the first 03:30 is taken",
		SlotTaken,
		service.book,
		N["night"],
		datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
		booker("j3"),
		now=now,
	)
	low, high = datetime(2027, 3, 27, 20, tzinfo=UTC), datetime(2027, 3, 28, 6, tzinfo=UTC)
	slots = service.get_free_slots(N["night"], iso(low), iso(high), visitor_zone="Europe/Kyiv", now=now)
	R.check(
		"j spring forward (2027-03-28): no 03:xx is offered",
		local_times(slots) == ["02:00", "02:30", "04:00", "04:30", "05:00", "05:30"],
		local_times(slots),
	)
	spring = service.book(N["night"], datetime(2027, 3, 28, 1, 0, tzinfo=UTC), booker("j4"), now=now)
	c = frappe.get_doc("Booking", spring["name"])
	R.check(
		"j the booking after the gap is 04:00 at +3",
		c.start_local == datetime(2027, 3, 28, 4, 0)
		and c.start_utc_offset_minutes == 180
		and len(cells_of(c.name)) == 6,
	)
	R.check("j no orphans", orphan_cells() == (0, 0))


# --- k: free slots fed from the database -------------------------------------------------------------------------


def scenario_k():
	from foss_booking.booking_core import service

	day = local_slot(9, 9)

	def free(event, resource=None, **kw):
		return [
			datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00"))
			for s in service.get_free_slots(
				N[event], iso(day), iso(day + timedelta(hours=8)), resource=N.get(resource), **kw
			)
		]

	base = free("buffered", "clara")
	R.check(
		"k the schedule gives 09:00 to 16:30 every 30 minutes",
		len(base) == 16 and base[0] == day and base[-1] == day + timedelta(hours=7, minutes=30),
		len(base),
	)
	booked = book("buffered", day + timedelta(hours=1), "k1", "clara")
	R.check(
		"k a booking with buffers blocks 10 + 30 + 15 minutes (11 cells)", len(cells_of(booked["name"])) == 11
	)
	after = free("buffered", "clara")
	R.check(
		"k the neighbours are blocked by the buffers, the next free one is offered",
		day + timedelta(hours=1) not in after
		and day + timedelta(minutes=30) not in after
		and day + timedelta(hours=1, minutes=30) not in after
		and day + timedelta(hours=2) in after,
		[x.strftime("%H:%M") for x in after][:6],
	)
	clara = frappe.get_doc("Booking Resource", N["clara"])
	clara.append(
		"time_off",
		{
			"from_datetime": (day + timedelta(hours=3)).astimezone(KYIV).replace(tzinfo=None),
			"to_datetime": (day + timedelta(hours=4)).astimezone(KYIV).replace(tzinfo=None),
		},
	)
	clara.save(ignore_permissions=True)
	frappe.db.commit()
	R.check(
		"k time off removes its hour (and its buffers)",
		day + timedelta(hours=3) not in free("buffered", "clara")
		and day + timedelta(hours=3, minutes=30) not in free("buffered", "clara"),
	)
	connection = insert(
		"Booking Calendar Connection", label=f"{PREFIX} feed", resource=N["clara"], provider="ICS feed"
	)
	spec = frappe.get_doc("Booking Resource", N["clara"])
	spec.append("calendar_connections", {"connection": connection.name, "use_for_busy": 1})
	spec.save(ignore_permissions=True)
	insert(
		"Booking Busy Interval",
		connection=connection.name,
		start_utc=start_cell(day + timedelta(hours=5)),
		end_utc=start_cell(day + timedelta(hours=6)),
		fetched_at=start_cell(day),
	)
	frappe.db.commit()
	R.check(
		"k an ICS busy interval removes its slots", day + timedelta(hours=5) not in free("buffered", "clara")
	)
	frappe.db.sql("delete from `tabBooking Busy Interval`")
	frappe.db.sql("delete from `tabBooking Calendar Connection` where label like 'ZZ%'")
	spec.reload()
	spec.calendar_connections = []
	spec.time_off = []
	spec.save(ignore_permissions=True)
	frappe.db.commit()
	# a closed day on a schedule of its own would hide the whole day: use the daily limit instead
	frappe.db.set_value("Booking Offer", N["single"], "daily_limit", 2)
	frappe.db.commit()
	book("single", day, "k2", "boris")
	book("single", day + timedelta(minutes=30), "k3", "boris")
	R.check(
		"k the daily limit hides the rest of the day for that resource",
		not free("single", "boris") and len(free("single", "anna")) == 16,
	)
	from foss_booking.booking_core.errors import SlotTaken

	R.raises(
		"k ... and book() refuses a third one",
		SlotTaken,
		book,
		"single",
		day + timedelta(hours=2),
		"k4",
		"boris",
	)
	frappe.db.set_value("Booking Offer", N["single"], "daily_limit", 0)
	frappe.db.commit()

	def first_local(zone):
		args = (N["single"], iso(day), iso(day + timedelta(hours=1)))
		return service.get_free_slots(*args, visitor_zone=zone, resource=N["anna"])[0]["start_visitor"]

	R.check(
		"k an unknown visitor zone falls back to the business zone, never to a fixed one",
		first_local("Mars/Base") == first_local("Europe/Kyiv") == first_local(None),
	)


# --- l: staff action and resource actions ----------------------------------------------------------------------


def scenario_l():
	from foss_booking.booking_core import actions, service

	# staff "New booking" through the same book()
	night_start = local_slot(10, 3)  # 03:00, outside the hours
	manager_slot = f"{night_start.astimezone(KYIV).date()} 03:00"
	try:
		actions.new_booking(
			N["single"],
			manager_slot,
			f"{PREFIX} Walk-in",
			f"{PREFIX.lower()}-walk@example.com",
			resource=N["anna"],
			override=0,
		)
		R.check("l staff without the override is held to the working hours", False)
	except Exception as error:  # noqa: BLE001
		R.check(
			"l staff without the override is held to the working hours",
			"no longer available" in str(error),
			str(error)[:80],
		)
	made = actions.new_booking(
		N["single"],
		manager_slot,
		f"{PREFIX} Walk-in",
		f"{PREFIX.lower()}-walk@example.com",
		resource=N["anna"],
		override=1,
	)
	doc = frappe.get_doc("Booking", made["name"])
	R.check(
		"l the override ignores the hours: Confirmed, created through Desk, source Staff",
		doc.status == "Confirmed"
		and doc.created_through == "Desk"
		and doc.source == "Staff"
		and len(cells_of(doc.name)) == 6,
	)
	try:
		actions.new_booking(
			N["single"],
			manager_slot,
			f"{PREFIX} Other",
			f"{PREFIX.lower()}-other@example.com",
			resource=N["anna"],
			override=1,
		)
		R.check("l the override never ignores the cell table", False)
	except Exception as error:  # noqa: BLE001
		R.check("l the override never ignores the cell table", "no longer available" in str(error))
	# a Resource
	anna_user = insert(
		"User",
		email=f"{PREFIX.lower()}-anna@example.com",
		first_name=f"{PREFIX} Anna",
		send_welcome_email=0,
		roles=[{"role": "Booking Resource"}],
	).name
	frappe.db.set_value("Booking Resource", N["anna"], "user", anna_user)
	frappe.db.commit()
	past = local_slot(-2, 10)
	then = past - timedelta(days=2)
	mine = [
		service.book(
			N["single"], past + timedelta(minutes=30 * i), booker(f"l{i}"), resource=N["anna"], now=then
		)
		for i in range(3)
	]
	theirs = service.book(N["single"], past, booker("l9"), resource=N["boris"], now=then)
	future = book("single", local_slot(10, 10, weekday=1), "l8", "anna")
	frappe.set_user(anna_user)
	try:
		R.check(
			"l a Resource can mark their own booking Completed (cells released)",
			actions.mark_completed(mine[0]["name"])["status"] == "Completed"
			and not cells_of(mine[0]["name"]),
		)
		R.check("l ... No-show", actions.mark_no_show(mine[1]["name"])["status"] == "No-show")
		R.check("l ... or cancel it", actions.cancel(mine[2]["name"], "sick")["status"] == "Cancelled")
		R.raises(
			"l a booking in the future cannot be marked done",
			Exception,
			actions.mark_completed,
			future["name"],
		)
		for action in (actions.mark_completed, actions.mark_no_show, actions.cancel):
			R.raises(
				f"l a Resource cannot {action.__name__} a colleague's booking",
				frappe.PermissionError,
				action,
				theirs["name"],
			)
		R.raises(
			"l a Resource cannot create bookings",
			frappe.PermissionError,
			actions.new_booking,
			N["single"],
			manager_slot,
			"x",
			"x@example.com",
		)
		R.raises("l a Resource cannot approve", frappe.PermissionError, actions.approve, future["name"])
	finally:
		frappe.set_user("Administrator")
	R.check(
		"l the status was changed by the server code, not by the user's own right",
		frappe.db.get_value("Booking", mine[0]["name"], "status") == "Completed",
	)
	R.check("l no orphans", orphan_cells() == (0, 0))


# --- m: limits, approval, webhook, derived flags -----------------------------------------------------------------


def scenario_m():
	from foss_booking.booking_core import logic, service
	from foss_booking.booking_core.errors import MSG_EMAIL_DAY_LIMIT, MSG_EMAIL_OPEN_LIMIT, BookingError

	day = local_slot(11, 9)
	set_settings(max_bookings_per_email_per_day=2, max_open_bookings_per_email=0)
	one = service.book(
		N["single"],
		day,
		{"name": f"{PREFIX} Lim", "email": f"{PREFIX}-LIM@Example.com"},
		resource=N["anna"],
	)
	stored = frappe.db.get_value("Booking", one["name"], ["booker_email", "booker_email_hash"], as_dict=True)
	R.check(
		"m the address is stored normalised and its hash is salted, not the address",
		stored.booker_email == f"{PREFIX.lower()}-lim@example.com"
		and len(stored.booker_email_hash) == 64
		and "lim" not in stored.booker_email_hash,
	)
	service.book(
		N["single"],
		day + timedelta(hours=1),
		{"name": f"{PREFIX} Lim", "email": f"{PREFIX.lower()}-lim@example.com"},
		resource=N["anna"],
	)
	error = None
	try:
		service.book(
			N["single"],
			day + timedelta(hours=2),
			{"name": f"{PREFIX} Lim", "email": f" {PREFIX.lower()}-lim@EXAMPLE.com"},
			resource=N["anna"],
		)
	except BookingError as caught:
		error = caught
	R.check(
		"m the per-address daily limit counts case variants",
		error is not None and error.template == MSG_EMAIL_DAY_LIMIT,
	)
	set_settings(max_bookings_per_email_per_day=0, max_open_bookings_per_email=2)
	try:
		service.book(
			N["single"],
			day + timedelta(hours=3),
			{"name": f"{PREFIX} Lim", "email": f"{PREFIX.lower()}-lim@example.com"},
			resource=N["anna"],
		)
		error = None
	except BookingError as caught:
		error = caught
	R.check("m the open-bookings limit", error is not None and error.template == MSG_EMAIL_OPEN_LIMIT)
	set_settings(max_bookings_per_email_per_day=0, max_open_bookings_per_email=0)
	# manual approval
	set_settings(confirm_by_email=0)
	slot = local_slot(11, 14)
	wait = service.book(N["approval"], slot, booker("m1"))
	R.check(
		"m owner approval: Pending, no expiry, cells held",
		wait["status"] == "Pending confirmation"
		and wait["hold_expires_at"] is None
		and len(cells_of(wait["name"])) == 6,
	)
	from foss_booking.booking_core import jobs

	jobs.expire_holds(now=datetime.now(UTC) + timedelta(days=30))
	R.check(
		"m the expiry job never touches it",
		status(wait["name"]) == "Pending confirmation" and len(cells_of(wait["name"])) == 6,
	)
	R.check(
		"m approve confirms it",
		service.approve_booking(wait["name"])["status"] == "Confirmed"
		and frappe.db.get_value("Booking", wait["name"], "event") is not None,
	)
	R.raises("m approving twice is refused", BookingError, service.approve_booking, wait["name"])
	set_settings(confirm_by_email=1)
	both = service.book(N["approval"], slot + timedelta(hours=1), booker("m2"))
	R.raises(
		"m not approvable before the e-mail is confirmed", BookingError, service.approve_booking, both["name"]
	)
	step = service.activate_booking(both["name"])
	R.check(
		"m e-mail confirmation then waits for the owner (hold cleared)",
		step["status"] == "Pending confirmation"
		and frappe.db.get_value("Booking", both["name"], "hold_expires_at") is None,
	)
	R.check(
		"m a repeated confirmation is a no-op", service.activate_booking(both["name"])["changed"] is False
	)
	R.check("m approve then confirms", service.approve_booking(both["name"])["status"] == "Confirmed")
	set_settings(confirm_by_email=0)
	# the webhook payload
	doc = frappe.get_doc("Booking", one["name"])
	text = frappe.render_template("{{ foss_booking_webhook(doc) }}", {"doc": doc})
	import json

	payload = json.loads(text)
	R.check(
		"m the webhook payload (via the Jinja method) is the fixed set, with no token hash, answers or booker data",
		set(payload) == {"public_id", "status", "start_utc", "end_utc", "offer", "resources"}
		and payload["public_id"] == doc.public_id
		and payload["resources"] == [f"{PREFIX} anna"]
		and doc.token_hash not in text
		and doc.booker_email not in text
		and doc.booker_name not in text,
		text,
	)
	# the direct insert is refused
	R.raises(
		"m a Booking cannot be inserted without the core (no cells)",
		frappe.ValidationError,
		lambda: frappe.get_doc(
			{"doctype": "Booking", "offer": N["single"], "resource": N["anna"], "booker_name": "x"}
		).insert(ignore_permissions=True),
	)
	frappe.db.rollback()
	# book() starts a request with no earlier writes
	frappe.db.set_single_value("Booking Settings", "contact_email", "zz@example.com")
	R.raises(
		"m book() refuses to run after earlier writes (step A commits)",
		RuntimeError,
		book,
		"single",
		day + timedelta(hours=6),
		"m9",
		"anna",
	)
	frappe.db.rollback()
	R.raises(
		"m an invalid address is refused before anything is written",
		BookingError,
		service.book,
		N["single"],
		day + timedelta(hours=6),
		{"name": "x", "email": "nope"},
		resource=N["anna"],
	)
	R.check("m logic is wired", logic.email_hash("a@b.co", "s") != "")


# --- n: schema and the job ---------------------------------------------------------------------------------------


def scenario_n():
	from foss_booking.booking_core import cells, jobs

	R.check(
		"n the constraint exists and ensure_schema is idempotent",
		cells.ensure_schema() is None and cells.ensure_cell_constraint() is False,
	)
	R.check(
		"n the unique key has the three columns in order",
		cells.unique_indexes("tabBooking Slot Cell").get("unique_booking_cell")
		== ["resource", "cell_start_utc", "seat"],
	)
	indexes = frappe.db.sql(
		"select distinct index_name from information_schema.statistics where table_schema = database() "
		"and table_name = 'tabBooking' and index_name in ('status_start_utc_index', 'hold_expires_at')"
	)
	R.check("n the job indexes exist", len(indexes) == 2, indexes)
	frappe.db.commit()
	# a pre-existing unique key with another name stops the patch with a clear message
	frappe.db.sql_ddl("alter table `tabBooking Slot Cell` drop index `unique_booking_cell`")
	frappe.db.sql_ddl(
		"alter table `tabBooking Slot Cell` add unique `other_name` (resource, cell_start_utc, seat)"
	)
	try:
		error = R.raises(
			"n a differently named unique key on the same columns stops the patch",
			RuntimeError,
			cells.ensure_cell_constraint,
		)
		R.check("n the message names the key", error is not None and "other_name" in str(error))
	finally:
		frappe.db.sql_ddl("alter table `tabBooking Slot Cell` drop index `other_name`")
		R.check("n the patch restores the key", cells.ensure_cell_constraint() is True)
	R.check("n and is idempotent afterwards", cells.ensure_cell_constraint() is False)
	# the regression guard on the Frappe behaviour the protocol relies on
	from frappe.database.database import Database
	from frappe.database.mariadb.database import MariaDBDatabase

	bulk = inspect.getsource(Database.bulk_insert)
	R.check(
		"n guard: bulk_insert still does not catch errors (a duplicate key stays raw)",
		"except" not in bulk and "chunk_size" in bulk,
	)
	add = inspect.getsource(MariaDBDatabase.add_unique)
	R.check(
		"n guard: add_unique still checks the constraint name",
		"CONSTRAINT_NAME=%s" in add and "TABLE_CONSTRAINTS" in add,
	)
	sql = inspect.getsource(Database.sql)
	R.check(
		"n guard: sql() still wraps a deadlock and a timeout",
		"QueryDeadlockError" in sql and "QueryTimeoutError" in sql,
	)
	# the job: early exits, batch, index (the settings are read once and then cached, so warm them up first)
	original = frappe.db.sql
	calls = []

	def count_queries(function):
		calls.clear()
		frappe.db.sql = lambda *a, **k: calls.append(str(a[0])) or original(*a, **k)
		try:
			return function()
		finally:
			frappe.db.sql = original

	set_settings(enabled=0)
	jobs.expire_holds()
	R.check(
		"n expire_holds exits at once when the app is off: no query on the bookings",
		count_queries(jobs.expire_holds) == 0 and not any("tabBooking" in q for q in calls),
		calls,
	)
	set_settings(enabled=1)
	jobs.expire_holds()
	idle = count_queries(lambda: jobs.expire_holds(now=datetime.now(UTC) - timedelta(days=3650)))
	R.check(
		"n an idle site costs ONE query on the bookings",
		idle == 0 and sum("tabBooking" in q for q in calls) == 1 and len(calls) <= 2,
		len(calls),
	)
	plan = frappe.db.sql(
		"explain select name from `tabBooking` where status in ('Pending confirmation', 'Pending payment') and hold_expires_at < now() order by hold_expires_at limit 200",
		as_dict=True,
	)
	R.check(
		"n the job query uses an index",
		plan[0].get("key") in ("hold_expires_at", "status_start_utc_index") or plan[0].get("type") != "ALL",
		plan[0],
	)
	# batch limit
	from foss_booking.booking_core import service

	set_settings(confirm_by_email=1)
	day = local_slot(12, 9)
	made = [book("single", day + timedelta(minutes=30 * i), f"n{i}", "anna")["name"] for i in range(5)]
	set_settings(confirm_by_email=0)
	queued = []
	jobs.BATCH, saved = 2, jobs.BATCH
	enqueue, frappe.enqueue = frappe.enqueue, lambda *a, **k: queued.append(k)
	try:
		done = jobs.expire_holds(now=datetime.now(UTC) + timedelta(days=1))
	finally:
		jobs.BATCH, frappe.enqueue = saved, enqueue
	R.check(
		"n a run takes at most the batch and queues the next one",
		done == 2 and len(queued) == 1 and queued[0].get("job_id"),
		(done, queued),
	)
	rest = jobs.expire_holds(now=datetime.now(UTC) + timedelta(days=1))
	R.check("n the next runs finish the rest", rest == 3 and all(status(n) == "Expired" for n in made), rest)
	R.check(
		"n a statement of the whole table is what the job avoids: no cell of an expired booking remains",
		orphan_cells() == (0, 0) and not any(cells_of(n) for n in made),
	)
	R.check("n sanity: service is importable", service is not None)


# --- o: guards, hostile input, lapsed holds, off-grid cells, stale mirror ----------------------------------------


def scenario_o():
	from foss_booking.booking_core import erp, jobs, service
	from foss_booking.booking_core.errors import BookingError, HoldEnded

	day = local_slot(12, 10, weekday=1)
	# a Desk edit cannot make a booking invalid: the three probes of the review, then seat and time
	one = book("single", day, "o1", "clara")
	doc = frappe.get_doc("Booking", one["name"])
	doc.status = "Cancelled"
	R.raises("o Confirmed -> Cancelled by editing is refused", frappe.ValidationError, doc.save)
	frappe.db.rollback()
	R.check(
		"o ... and the cells are still there",
		len(cells_of(one["name"])) == 6 and status(one["name"]) == "Confirmed",
	)
	doc = frappe.get_doc("Booking", one["name"])
	doc.seat = 2
	R.raises("o a seat edit is refused", frappe.ValidationError, doc.save)
	frappe.db.rollback()
	doc = frappe.get_doc("Booking", one["name"])
	doc.start_utc = start_cell(day + timedelta(hours=2))
	doc.end_utc = start_cell(day + timedelta(hours=3))
	R.raises("o a time edit is refused", frappe.ValidationError, doc.save)
	frappe.db.rollback()
	doc = frappe.get_doc("Booking", one["name"])
	doc.notes = "edited by hand"
	doc.save()
	R.check(
		"o a harmless edit (notes) passes",
		frappe.db.get_value("Booking", one["name"], "notes") == "edited by hand",
	)
	service.cancel_booking(one["name"])
	doc = frappe.get_doc("Booking", one["name"])
	doc.status = "Confirmed"
	R.raises("o Cancelled -> Confirmed by editing is refused", frappe.ValidationError, doc.save)
	frappe.db.rollback()
	set_settings(confirm_by_email=1)
	later = datetime.now(UTC) + timedelta(minutes=20)
	hold = book("single", day + timedelta(hours=1), "o2", "clara")
	jobs.expire_holds(now=later)
	doc = frappe.get_doc("Booking", hold["name"])
	doc.status = "Confirmed"
	R.raises("o Expired (no cells) -> Confirmed by editing is refused", frappe.ValidationError, doc.save)
	frappe.db.rollback()
	R.check("o no Confirmed booking without cells exists", orphan_cells() == (0, 0), orphan_cells())

	# a reschedule of a hold that is over
	live = book("single", day + timedelta(hours=2), "o3", "clara")
	R.raises(
		"o a lapsed hold cannot be rescheduled",
		HoldEnded,
		service.reschedule_booking,
		live["name"],
		day + timedelta(hours=3),
		now=later,
	)
	R.check(
		"o ... and keeps its time",
		len(cells_of(live["name"])) == 6
		and min(cells_of(live["name"])) == start_cell(day + timedelta(hours=2)),
	)
	R.check(
		"o a live hold can be moved",
		service.reschedule_booking(live["name"], day + timedelta(hours=3))["status"]
		== "Pending confirmation",
	)
	set_settings(confirm_by_email=0)

	# hostile input is a clean BookingError
	good = booker("o4")
	slot = day + timedelta(hours=4)
	for label, args in (
		("a garbage start", {"start": "garbage", "booker": good}),
		("a naive start", {"start": datetime(2027, 1, 1, 10), "booker": good}),
		("the year 9999", {"start": "9999-12-31T23:59:59+00:00", "booker": good}),
		("the year 1", {"start": "0001-01-01T00:00:00+00:00", "booker": good}),
		("answers as text", {"start": slot, "booker": good, "answers": "yes"}),
		("answers [1]", {"start": slot, "booker": good, "answers": [1]}),
		("a non-text answer", {"start": slot, "booker": good, "answers": [{"question": "q", "value": 5}]}),
		("a phone like 'ext 5'", {"start": slot, "booker": {**good, "phone": "ext 5"}}),
		("a booker that is a list", {"start": slot, "booker": ["x"]}),
		("an unknown service", {"start": slot, "booker": good, "event": "no-such-service"}),
		("a service that is not text", {"start": slot, "booker": good, "event": 5}),
	):
		R.raises(
			f"o {label} is a BookingError",
			BookingError,
			service.book,
			args.get("event", N["single"]),
			args["start"],
			args["booker"],
			resource=N["anna"],
			answers=args.get("answers"),
		)
	R.raises(
		"o free slots of an unknown service: BookingError",
		BookingError,
		service.get_free_slots,
		"nope",
		iso(slot),
		iso(slot),
	)
	R.raises(
		"o free slots of a garbage range: BookingError",
		BookingError,
		service.get_free_slots,
		N["single"],
		"x",
		iso(slot),
	)
	R.check(
		"o nothing was written by the refused calls",
		count("Booking", offer=N["single"], booker_email=["like", "zz-o4%"]) == 0,
	)
	odd = {**good, "time_zone": "../../x", "notes": "n" * 5_000_000, "name": "N" * 500, "language": "xx"}
	made = service.book(N["single"], slot, odd, resource=N["anna"])
	stored = frappe.db.get_value(
		"Booking", made["name"], ["booker_time_zone", "notes", "booker_name", "booker_language"], as_dict=True
	)
	R.check(
		"o an odd zone is dropped, long text is cut, an unknown language is not stored",
		stored.booker_time_zone in ("", None)
		and len(stored.notes) == 2000
		and len(stored.booker_name) == 140
		and stored.booker_language != "xx",
		(stored.booker_time_zone,),
	)
	from foss_booking.booking_core import actions

	R.check(
		"o a 100 KB cancel reason is cut",
		actions.cancel(made["name"], "r" * 100_000)["status"] == "Cancelled"
		and len(frappe.db.get_value("Booking", made["name"], "cancel_reason")) == 500,
	)

	# an off-grid time blocks the whole cells it touches
	off = local_slot(9, 10, 3, weekday=3)
	odd_booking = service.book(
		N["single"], off, booker("o5"), resource=N["clara"], through="Desk", source="Staff", override=True
	)
	found = sorted(cells_of(odd_booking["name"]))
	R.check(
		"o a 30-minute booking at 10:03 blocks 7 cells, the last one at 10:30",
		len(found) == 7 and found[-1] == start_cell(off) + timedelta(minutes=27),
		len(found),
	)

	# a mirror is never kept or made for a cancelled booking
	if erp.erpnext_installed():
		events = count("Event")
		mirror = book("single", day + timedelta(hours=5), "o6", "anna")
		service.cancel_booking(mirror["name"])
		erp.sync_mirror(mirror["name"])
		erp.finalize_confirmation(mirror["name"])
		R.check(
			"o a late mirror run for a cancelled booking makes no Event",
			count("Event") == events and not frappe.db.get_value("Booking", mirror["name"], "event"),
		)


# --- p: limits and locks under parallel requests -----------------------------------------------------------------


def scenario_p():
	def outcome(results):
		wins = sum(1 for o in results if o["ok"])
		bad = [o for o in results if not o["ok"] and o["status"] not in (400, 409, 503)]
		return wins, bad

	spread = [30 * i for i in range(WORKERS)]
	frappe.db.sql("delete from `tabBooking Slot Cell`")
	frappe.db.sql("delete from `tabBooking`")
	frappe.db.commit()
	frappe.db.set_value("Booking Offer", N["single"], "daily_limit", 1)
	frappe.db.commit()
	targets = [{"offer": N["single"], "resource": N["anna"]}]
	start = iso(local_slot(11, 9, weekday=3))
	results = run_workers(
		SITE,
		SITES,
		WORKERS,
		[{"id": 0, "kind": "book", "start": start, "spread": spread, "targets": targets}],
	)[0]
	wins, bad = outcome(results)
	R.check(
		"p daily limit 1, 8 processes, 8 different times: exactly 1 booking",
		wins == 1 and not bad and count("Booking", offer=N["single"]) == 1,
		(wins, [o.get("kind") for o in bad]),
	)
	frappe.db.set_value("Booking Offer", N["single"], "daily_limit", 0)
	frappe.db.commit()
	frappe.db.sql("delete from `tabBooking Slot Cell`")
	frappe.db.sql("delete from `tabBooking`")
	frappe.db.commit()

	set_settings(max_bookings_per_email_per_day=1, max_open_bookings_per_email=0)
	start = iso(local_slot(11, 9, weekday=4))
	results = run_workers(
		SITE,
		SITES,
		WORKERS,
		[{"id": 0, "kind": "book", "start": start, "spread": spread, "targets": targets, "email": "limit"}],
	)[0]
	wins, bad = outcome(results)
	R.check(
		"p e-mail limit 1 per day, 8 processes, one address: exactly 1 booking",
		wins == 1 and not bad,
		(wins, [o.get("kind") for o in bad]),
	)
	frappe.db.sql("delete from `tabBooking Slot Cell`")
	frappe.db.sql("delete from `tabBooking`")
	frappe.db.commit()
	set_settings(max_bookings_per_email_per_day=0, max_open_bookings_per_email=1)
	start = iso(local_slot(10, 9, weekday=3))
	results = run_workers(
		SITE,
		SITES,
		WORKERS,
		[{"id": 0, "kind": "book", "start": start, "spread": spread, "targets": targets, "email": "open"}],
	)[0]
	wins, bad = outcome(results)
	R.check(
		"p open-bookings limit 1, 8 processes, one address: exactly 1 booking",
		wins == 1 and not bad,
		(wins, [o.get("kind") for o in bad]),
	)
	R.check(
		"p the named lock is free again",
		frappe.db.sql(
			"select is_free_lock(%s)", ("fbe:" + __import__("hashlib").sha256(b"x").hexdigest()[:48],)
		)[0][0]
		== 1,
	)
	frappe.db.sql("delete from `tabBooking Slot Cell`")
	frappe.db.sql("delete from `tabBooking`")
	frappe.db.commit()

	# the storm: 16 processes, both kinds of lock active, 4 contested slots per round
	set_settings(max_bookings_per_email_per_day=1000, max_open_bookings_per_email=1000)
	frappe.db.set_value("Booking Offer", N["single"], "daily_limit", 100)
	frappe.db.commit()
	jobs = [
		{
			"id": r,
			"kind": "book",
			"start": iso(local_slot(5, 9, weekday=1 + r)),
			"spread": [30 * (i % 4) for i in range(16)],
			"targets": targets,
		}
		for r in range(4)
	]
	results = run_workers(SITE, SITES, 16, jobs)
	every = [o for outcomes in results.values() for o in outcomes]
	hard = [o for o in every if not o["ok"] and o["status"] not in (409, 503)]
	R.check(
		"p storm of 16 processes: no error other than 409 or 503", not hard, [o.get("kind") for o in hard][:3]
	)
	R.check(
		"p ... one winner per contested slot",
		all(sum(1 for o in results[r] if o["ok"]) == 4 for r in range(4)),
		summary(results)[0],
	)
	R.check(
		"p ... no deadlock escaped, no 503 needed",
		sum(1 for o in every if o.get("status") == 503) == 0,
		summary(results)[0],
	)
	R.check("p ... no orphans", orphan_cells() == (0, 0))
	frappe.db.set_value("Booking Offer", N["single"], "daily_limit", 0)
	set_settings(max_bookings_per_email_per_day=0, max_open_bookings_per_email=0)


# --- q to t: e-mails (M3b) -----------------------------------------------------------------------------------------

OWNER = f"{PREFIX.lower()}-owner@example.com"
MAIL_A, MAIL_B = f"{PREFIX.lower()}-mail-a@example.com", f"{PREFIX.lower()}-mail-b@example.com"


def mail_fixtures():
	"""Two resources with a user each (own resources: no clash with the other scenarios) and their services."""
	if "mail_single" in N:
		return N
	for email in (MAIL_A, MAIL_B):
		insert("User", email=email, first_name=f"{PREFIX} {email[:12]}", send_welcome_email=0)
	for key, email in (("mail_a", MAIL_A), ("mail_b", MAIL_B)):
		N[key] = insert(
			"Booking Resource", title=f"{PREFIX} {key}", schedule=N["week"], capacity=1, user=email
		).name
	base = {
		"is_published": 1,
		"duration_minutes": 30,
		"slot_step_minutes": 30,
		"min_notice_minutes": 0,
		"horizon_days": 90,
		"cancel_cutoff_hours": 0,
		"reschedule_cutoff_hours": 0,
	}
	N["mail_single"] = insert(
		"Booking Offer", title=f"{PREFIX} mail single", resources=[{"resource": N["mail_a"]}], **base
	).name
	N["mail_team"] = insert(
		"Booking Offer",
		title=f"{PREFIX} mail team",
		assignment="Collective",
		resources=[{"resource": N["mail_a"]}, {"resource": N["mail_b"]}],
		**base,
	).name
	N["mail_appr"] = insert(
		"Booking Offer",
		title=f"{PREFIX} mail approval",
		confirm_mode="Owner approves",
		resources=[{"resource": N["mail_b"]}],
		**base,
	).name
	N["mail_single_b"] = insert(
		"Booking Offer",
		title=f"{PREFIX} mail single b",
		resources=[{"resource": N["mail_b"]}],
		**base,
	).name
	N["mail_rr"] = insert(
		"Booking Offer",
		title=f"{PREFIX} mail rr",
		assignment="Round robin",
		resources=[{"resource": N["mail_a"]}, {"resource": N["mail_b"]}],
		**base,
	).name
	frappe.db.commit()
	return N


def mail_settings(**extra):
	set_settings(
		**{
			"contact_email": OWNER,
			"notify_resource": 1,
			"default_language": "uk",
			"confirm_by_email": 0,
			"max_mails_per_recipient_per_day": 0,
			"max_bookings_per_email_per_day": 0,
			"max_open_bookings_per_email": 0,
			"public_route": "book",
			"enabled": 1,
			**extra,
		}
	)


def to_booker(mails, address):
	return [m for m in mails if m["to"] == [address]]


def scenario_q():
	from foss_booking.booking_core import actions, service
	from foss_booking.default_texts import TEXTS

	mail_fixtures()
	mail_settings(confirm_by_email=1)
	events = count("Email Queue", reference_doctype="Event")
	who = booker("q1", language="uk", time_zone="Asia/Tokyo")
	slot = local_slot(0, 9)
	first = service.book(N["mail_single"], slot, who, resource=N["mail_a"])
	name, pid, token = first["name"], first["public_id"], first["token"]
	mails = read_mails(name)
	R.check(
		"q hold: ONE mail, the confirm link, to the booker only",
		len(mails) == 1 and mails[0]["to"] == [who["email"]] and mails[0]["status"] == "Not Sent",
		[m["to"] for m in mails],
	)
	m = mails[0]
	R.check(
		"q ... subject and body in the booker's language (uk)", m["subject"] == TEXTS["uk"]["confirm_link"][0]
	)
	R.check(
		"q ... the token link is in the plain text and in the HTML (escaped &)",
		f"/book/confirm#id={pid}&t={token}" in m["plain"] and f"id={pid}&amp;t={token}" in m["html"],
	)
	R.check(
		"q ... shows the start in the booker's zone",
		"(Токіо, UTC+9)" in m["plain"] and "16:00" in m["plain"],
		m["plain"][:200],
	)
	R.check("q ... no calendar file for a confirm link", m["ics"] is None)
	R.check(
		"q ... an unconfirmed address gets no other kind",
		send_for_all(name, ("confirmation", "reminder", "cancelled", "manage_link")) == 0,
	)
	service.activate_booking(name, token=token)
	mails = read_mails(name)[1:]
	bk = to_booker(mails, who["email"])
	staff = [m for m in mails if m["to"] != [who["email"]]]
	R.check(
		"q confirmed: one booker mail and one mail per staff address",
		len(bk) == 1 and len(staff) == 2,
		[m["to"] for m in mails],
	)
	R.check(
		"q ... staff = owner and the resource's user, each in a mail of its own",
		sorted(m["to"][0] for m in staff) == sorted([OWNER, MAIL_A]),
	)
	doc = frappe.get_doc("Booking", name)
	ics = bk[0]["ics"]
	R.check(
		"q ... the booker ICS: REQUEST, the booking's UID and sequence 0, organizer = contact address",
		ics.method == "REQUEST"
		and ics.uid == doc.ics_uid
		and ics.sequence == 0
		and ics.organizer_email == OWNER,
		(ics.method, ics.uid, ics.sequence),
	)
	R.check(
		"q ... one ATTENDEE per participant: the booker (needs action) and the resource (accepted)",
		{(a.email, a.partstat) for a in ics.attendees}
		== {(who["email"], "NEEDS-ACTION"), (MAIL_A, "ACCEPTED")},
	)
	R.check(
		"q ... times are the booking's instants",
		ics.start == slot and ics.end == slot + timedelta(minutes=30),
		(ics.start, slot),
	)
	R.check(
		"q ... attached as invite.ics with the method in the part header",
		"method=" in bk[0]["calendar_header"]
		and "REQUEST" in bk[0]["calendar_header"]
		and "invite.ics" in bk[0]["disposition"],
		(bk[0]["calendar_header"], bk[0]["disposition"]),
	)
	R.check("q ... subject in uk", bk[0]["subject"] == TEXTS["uk"]["confirmation"][0])
	R.check(
		"q ... the token link is in the booker's mail and in its ICS description",
		f"id={pid}&t={token}" in bk[0]["plain"]
		and f"id={pid}&t={token}" in ics.description.replace("\\", ""),
	)
	R.check(
		"q ... the token is in NO staff mail and NO staff ICS",
		all(token not in m["text"] and pid not in m["text"].replace(doc.ics_uid, "") for m in staff),
	)
	R.check(
		"q ... staff mails: owner_new subject, an ICS without links, Reply-To not needed",
		all(
			m["subject"].startswith("Новий запис") and m["ics"] and m["ics"].method == "REQUEST"
			for m in staff
		),
		[m["subject"] for m in staff],
	)
	# reschedule: same UID, sequence + 1, a new token that replaces the old one
	slot2 = local_slot(0, 10)
	moved = service.reschedule_booking(name, slot2, by="Booker")
	mails = read_mails(name)[4:]
	bk = to_booker(mails, who["email"])
	staff = [m for m in mails if m["to"] != [who["email"]]]
	R.check(
		"q rescheduled: one booker mail and two staff mails",
		len(bk) == 1 and len(staff) == 2,
		[m["to"] for m in mails],
	)
	ics = bk[0]["ics"]
	R.check(
		"q ... REQUEST with the same UID, sequence 1, the new time",
		ics.method == "REQUEST" and ics.uid == doc.ics_uid and ics.sequence == 1 and ics.start == slot2,
		(ics.method, ics.sequence),
	)
	R.check(
		"q ... the NEW token only, in the booker's mail only",
		moved["token"] in bk[0]["text"]
		and token not in bk[0]["text"]
		and all(moved["token"] not in m["text"] for m in staff),
	)
	R.check("q ... subject in uk", bk[0]["subject"] == TEXTS["uk"]["rescheduled"][0])
	# cancelled by the booker: CANCEL, same UID, sequence + 1
	service.cancel_booking(name, by="Booker")
	mails = read_mails(name)[7:]
	bk = to_booker(mails, who["email"])
	staff = [m for m in mails if m["to"] != [who["email"]]]
	ics = bk[0]["ics"]
	R.check(
		"q cancelled: CANCEL, the same UID, sequence 2, STATUS:CANCELLED",
		len(bk) == 1
		and ics.method == "CANCEL"
		and ics.uid == doc.ics_uid
		and ics.sequence == 2
		and "STATUS:CANCELLED" in bk[0]["ics_text"],
		(ics.method, ics.sequence),
	)
	R.check(
		"q ... booker subject uk; two owner_cancelled mails to the staff with a CANCEL file",
		bk[0]["subject"] == TEXTS["uk"]["cancelled"][0]
		and len(staff) == 2
		and all(m["subject"].startswith("Запис скасовано") and m["ics"].method == "CANCEL" for m in staff),
		[m["subject"] for m in staff],
	)
	R.check(
		"q ... the booking went through 10 mails in all", len(read_mails(name)) == 10, len(read_mails(name))
	)
	# a booking cancelled before the address was confirmed tells nobody
	mail_settings(confirm_by_email=1)
	pending = service.book(N["mail_single"], local_slot(1, 9), booker("q2"), resource=N["mail_a"])
	service.cancel_booking(pending["name"], by="Booker")
	R.check(
		"q an unconfirmed booking that is cancelled sends nothing more", len(read_mails(pending["name"])) == 1
	)
	# languages: ru, en, none (the default of the settings)
	mail_settings()
	for index, (tag, language, expected) in enumerate(
		(
			("ru", "ru", "ru"),
			("en", "en", "en"),
			("none", None, "uk"),
			("xx", "de", "uk"),
		)
	):
		extra = {"language": language or ""}
		one = service.book(
			N["mail_single"],
			local_slot(2, 9) + timedelta(minutes=30 * index),
			booker(f"q3{tag}", **extra),
			resource=N["mail_a"],
		)
		got = to_booker(read_mails(one["name"]), f"{PREFIX.lower()}-q3{tag}@example.com")
		R.check(
			f"q language {language!r} -> {expected}: the subject is the text of that language",
			len(got) == 1 and got[0]["subject"] == TEXTS[expected]["confirmation"][0],
			[g["subject"] for g in got],
		)
	# collective: one ATTENDEE per resource, a staff mail for each of them
	team = service.book(N["mail_team"], local_slot(3, 9), booker("q4", language="en"), resource=None)
	mails = read_mails(team["name"])
	bk = to_booker(mails, f"{PREFIX.lower()}-q4@example.com")
	R.check(
		"q collective: staff = owner + both resources; ICS has booker + two resources",
		len(mails) == 4
		and sorted(m["to"][0] for m in mails if m not in bk) == sorted([OWNER, MAIL_A, MAIL_B])
		and {a.email for a in bk[0]["ics"].attendees} == {f"{PREFIX.lower()}-q4@example.com", MAIL_A, MAIL_B},
		[m["to"] for m in mails],
	)
	mail_settings(notify_resource=0)
	one = service.book(N["mail_team"], local_slot(3, 10), booker("q5"), resource=None)
	R.check(
		"q notify_resource off: the owner only",
		sorted(
			m["to"][0] for m in read_mails(one["name"]) if m["to"][0] != f"{PREFIX.lower()}-q5@example.com"
		)
		== [OWNER],
	)
	mail_settings()
	# owner approval without an e-mail step: the owner is told, the booker is not; the approval tells the booker
	wait = service.book(N["mail_appr"], local_slot(4, 9), booker("q6"), resource=None)
	mails = read_mails(wait["name"])
	R.check(
		"q waiting for approval: only the staff are told",
		wait["status"] == "Pending confirmation"
		and sorted(m["to"][0] for m in mails) == sorted([OWNER, MAIL_B])
		and all(m["subject"].startswith("Новий запис") for m in mails),
		[m["to"] for m in mails],
	)
	R.check(
		"q ... the file that waits for the owner is TENTATIVE, not CONFIRMED",
		all("STATUS:TENTATIVE" in m["ics_text"] and "STATUS:CONFIRMED" not in m["ics_text"] for m in mails),
	)
	service.approve_booking(wait["name"])
	mails = read_mails(wait["name"])[2:]
	bk = to_booker(mails, f"{PREFIX.lower()}-q6@example.com")
	everything = read_mails(wait["name"])
	book_addr = f"{PREFIX.lower()}-q6@example.com"
	per = {a: [m for m in everything if m["to"] == [a]] for a in (OWNER, MAIL_B, book_addr)}
	R.check(
		"q approved: owner and resource got ONE `new booking` and ONE update; the booker ONE mail; nothing else",
		len(everything) == 5
		and [len(per[a]) for a in (OWNER, MAIL_B, book_addr)] == [2, 2, 1]
		and all(
			[m["subject"] for m in per[a]]
			== ["Новий запис: ZZ mail approval", "Запис підтверджено: ZZ mail approval"]
			for a in (OWNER, MAIL_B)
		),
		[(m["to"], m["subject"]) for m in everything],
	)
	R.check(
		"q approved: every file has the same UID; the staff files go sequence 0 -> 1 and TENTATIVE -> CONFIRMED",
		len({m["ics"].uid for m in everything}) == 1
		and all(
			[m["ics"].sequence for m in per[a]] == [0, 1]
			and "STATUS:TENTATIVE" in per[a][0]["ics_text"]
			and "STATUS:CONFIRMED" in per[a][1]["ics_text"]
			and per[a][1]["ics"].method == "REQUEST"
			for a in (OWNER, MAIL_B)
		)
		and per[book_addr][0]["ics"].sequence == 1
		and "STATUS:CONFIRMED" in per[book_addr][0]["ics_text"],
		[(m["to"], m["ics"].sequence) for m in everything],
	)
	token = re.search(rf"/book/manage#id={wait['public_id']}&t=([\w-]+)", bk[0]["plain"]) if bk else None
	R.check(
		"q approved: the booker is told; the manage link carries a NEW token that opens the booking",
		len(bk) == 1
		and bool(token)
		and service.find_by_token(wait["public_id"], token.group(1)) == wait["name"],
		bk[0]["plain"][:300] if bk else mails,
	)
	# a staff-created booking: Confirmed at once, the booker gets the confirmation with a manage link
	made = actions.new_booking(
		N["mail_single"],
		local_slot(5, 9).astimezone(KYIV).strftime("%Y-%m-%d %H:%M"),
		f"{PREFIX} q7",
		f"{PREFIX.lower()}-q7@example.com",
		resource=N["mail_a"],
	)
	mails = read_mails(made["name"])
	bk = to_booker(mails, f"{PREFIX.lower()}-q7@example.com")
	R.check(
		"q staff-created booking: confirmation with a token link + the staff notices",
		made["status"] == "Confirmed" and len(bk) == 1 and len(mails) == 3 and "&t=" in bk[0]["plain"],
		[m["to"] for m in mails],
	)
	R.check(
		"q no mail of the Event mirror, no mail with an Error status",
		count("Email Queue", reference_doctype="Event") == events,
	)
	R.check("q no booking was flagged mail_failed", count("Booking", mail_failed=1) == 0)
	_q_place()


def _q_place():
	"""The place of a booking in a mail and on the manage page: the `location_text` translation of the booker's language
	while the Booking holds the Offer's text, the plain text for a language without a row, the snapshot after a change."""
	from foss_booking.booking_core import service
	from foss_booking.notify import send
	from foss_booking.pages import service as pages

	offer = insert(
		"Booking Offer",
		title=f"{PREFIX} mail place",
		is_published=1,
		duration_minutes=30,
		slot_step_minutes=30,
		min_notice_minutes=0,
		horizon_days=90,
		location_type="In person",
		location_text="Our studio",
		translations=[{"language": "ru", "field": "location_text", "text": "Наша студия"}],
		resources=[{"resource": N["mail_a"]}],
	)
	frappe.db.commit()  # `book` starts a request with no earlier writes
	who = booker("q8", language="ru")
	made = service.book(offer.name, local_slot(5, 11), who, resource=N["mail_a"])
	service.activate_booking(made["name"], token=made["token"])
	mails = read_mails(made["name"])
	bk = to_booker(mails, who["email"])
	staff = [m for m in mails if m["to"] != [who["email"]]]
	R.check(
		"q place: the booker's (ru) mail has the translated place, the staff (uk, no row) the plain text",
		bool(bk)
		and bool(staff)
		and "Наша студия" in bk[-1]["plain"]
		and "Our studio" not in bk[-1]["plain"]
		and all("Our studio" in m["plain"] and "Наша студия" not in m["plain"] for m in staff),
		(bk[-1]["plain"][:300] if bk else None),
	)
	doc = frappe.get_doc("Booking", made["name"])
	R.check(
		"q place: the manage page shows the translation in ru and the plain text in uk",
		pages.booking_view(doc, "ru", token=made["token"])["place"] == "Наша студия"
		and pages.booking_view(doc, "uk", token=made["token"])["place"] == "Our studio",
	)
	frappe.db.set_value("Booking Offer", offer.name, "location_text", "New office")
	frappe.db.commit()
	frappe.clear_document_cache("Booking Offer", offer.name)
	R.check(
		"q place: after the owner changed the text the booking keeps its snapshot (no translation, no new text)",
		pages.booking_view(doc, "ru", token=made["token"])["place"] == "Our studio"
		and send._place(doc, frappe.get_cached_doc("Booking Offer", offer.name), "ru") == "Our studio",
	)


def send_for_all(name, kinds):
	"""The number of mails `send_for` queued for the kinds (it must not raise)."""
	from foss_booking.notify import send

	total = 0
	for kind in kinds:
		total += len(send.send_for(name, kind))
	frappe.db.rollback()
	return total


def scenario_r():
	from foss_booking.booking_core import service
	from foss_booking.booking_core.errors import SlotTaken

	mail_fixtures()
	mail_settings()
	slot = local_slot(6, 9)
	service.book(N["mail_single"], slot, booker("r1"), resource=N["mail_a"])
	before = count("Email Queue")
	R.raises(
		"r a clash is a 409",
		SlotTaken,
		service.book,
		N["mail_single"],
		slot,
		booker("r2"),
		resource=N["mail_a"],
	)
	R.raises(
		"r a clash with the staff override is a 409 too",
		SlotTaken,
		service.book,
		N["mail_single"],
		slot,
		booker("r3"),
		resource=N["mail_a"],
		override=True,
		source="Staff",
		through="Desk",
	)
	R.check("r the 409 paths queued no mail", count("Email Queue") == before, count("Email Queue") - before)
	# eight processes at one slot: one winner; mails exist only for the winner (one booker + two staff)
	before = count("Email Queue")
	jobs = [
		{
			"id": 0,
			"kind": "book",
			"start": iso(local_slot(6, 10)),
			"targets": [{"offer": N["mail_single"], "resource": N["mail_a"]}],
		}
	]
	results = run_workers(SITE, SITES, WORKERS, jobs)
	wins = [o for o in results[0] if o["ok"]]
	new = frappe.get_all(
		"Email Queue",
		filters={"reference_doctype": "Booking"},
		fields=["name", "reference_name", "creation"],
		order_by="creation desc",
		limit=3,
	)
	R.check(
		"r 8 workers: one winner, 3 new mails (booker, owner, resource), all of the winner's booking",
		len(wins) == 1
		and count("Email Queue") == before + 3
		and {row.reference_name for row in new} == {wins[0]["name"]},
		(len(wins), count("Email Queue") - before),
	)
	# a failing queue: the booking stays, the flag is set, the error is logged, the caller gets its result
	from frappe.email.doctype.email_queue.email_queue import QueueBuilder

	real, errors = QueueBuilder.process, count("Error Log", reference_doctype="Booking")

	def broken(*args, **kwargs):
		raise RuntimeError("queue refused")

	QueueBuilder.process = broken  # `frappe.sendmail` queues through the builder (`notify.send._queue`)
	try:
		made = service.book(N["mail_single"], local_slot(7, 9), booker("r4"), resource=N["mail_a"])
	finally:
		QueueBuilder.process = real
	frappe.db.rollback()
	doc = frappe.get_doc("Booking", made["name"])
	R.check(
		"r a failing queue: the booking is Confirmed with its cells, flagged, error logged, no exception",
		doc.status == "Confirmed"
		and doc.mail_failed == 1
		and len(cells_of(made["name"])) == 6
		and count("Error Log", reference_doctype="Booking") > errors
		and not read_mails(made["name"]),
	)
	one = service.book(N["mail_single"], local_slot(7, 10), booker("r5"), resource=N["mail_a"])
	R.check("r the next booking is mailed again", len(read_mails(one["name"])) == 3)
	# the rollback of a failed activation: no mail
	set_settings(confirm_by_email=1)
	held = service.book(N["mail_single"], local_slot(8, 9), booker("r6"), resource=N["mail_a"])
	mails_before = len(read_mails(held["name"]))
	frappe.db.set_value("Booking", held["name"], "hold_expires_at", "2000-01-01 00:00:00")
	service.cancel_booking(held["name"], by="Staff")
	R.check("r a cancelled unconfirmed hold: nothing new", len(read_mails(held["name"])) == mails_before)
	set_settings(confirm_by_email=0)


def reminders_of(name):
	return [
		m for m in read_mails(name) if m["subject"] in ("Нагадування про запис", "Reminder of your booking")
	]


def scenario_s():
	from foss_booking.booking_core import service
	from foss_booking.notify import reminders

	mail_fixtures()
	mail_settings()
	frappe.db.delete("Booking Reminder Offset")
	settings = frappe.get_doc("Booking Settings")
	for minutes in (1440, 120):
		settings.append("reminder_offsets", {"minutes_before": minutes})
	settings.save(ignore_permissions=True)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Settings")
	starts = [local_slot(9, 9) + timedelta(minutes=30 * i) for i in range(4)]
	made = [
		service.book(N["mail_single"], start, booker(f"s{i}"), resource=N["mail_a"])
		for i, start in enumerate(starts[:3])
	]
	made.append(None)
	# an idle run: one query at most
	queries = []
	original = frappe.db.sql

	def counting(query, *args, **kwargs):
		queries.append(str(query).split()[0].lower())
		return original(query, *args, **kwargs)

	frappe.db.sql = counting
	try:
		idle = reminders.send_reminders()
	finally:
		frappe.db.sql = original
	R.check(
		"s an idle run (nothing inside the largest offset) is ONE query",
		idle == 0 and len(queries) == 1,
		queries,
	)
	set_settings(enabled=0)
	R.check("s switched off: nothing", reminders.send_reminders(now=starts[0] - timedelta(minutes=1430)) == 0)
	set_settings(enabled=1)
	# service.cancel one of the three; reminder of the 24 h offset for the rest, run by 8 processes at once
	service.cancel_booking(made[2]["name"], by="Staff")
	moment = starts[2] - timedelta(minutes=1430)  # the 24 h moments of all three starts have passed
	results = run_reminder_workers(SITE, SITES, WORKERS, moment)
	sent = sum(r[1] or 0 for r in results)
	errors = [r[2] for r in results if r[2]]
	pairs = [len(reminders_of(m["name"])) for m in made[:3]]
	R.check("s 8 workers: no worker failed", not errors, errors)
	R.check(
		"s ... the two live bookings got exactly ONE reminder, the cancelled one none",
		sent == 2 and pairs == [1, 1, 0],
		(sent, pairs),
	)
	R.check(
		"s ... one log row per reminder",
		count("Booking Reminder Log", booking=made[0]["name"]) == 1
		and count("Booking Reminder Log", booking=made[2]["name"]) == 0,
	)
	R.check("s a second run with the same time sends nothing", reminders.send_reminders(now=moment) == 0)
	rem = reminders_of(made[0]["name"])
	R.check(
		"s the reminder goes to the booker only, no calendar file, no token (none is known)",
		len(rem) == 1
		and rem[0]["to"] == [f"{PREFIX.lower()}-s0@example.com"]
		and rem[0]["ics"] is None
		and "&t=" not in rem[0]["text"],
	)
	# the 2 h offset comes later for the same bookings
	results = run_reminder_workers(SITE, SITES, WORKERS, starts[2] - timedelta(minutes=115))
	pairs = [len(reminders_of(m["name"])) for m in made[:3]]
	R.check(
		"s the 2 h reminder: once more per live booking (8 workers), nothing for the cancelled one",
		sum(r[1] or 0 for r in results) == 2
		and pairs == [2, 2, 0]
		and count("Booking Reminder Log", booking=made[0]["name"]) == 2,
		([r[1] for r in results], pairs),
	)
	# a moved booking is reminded for the NEW time
	new_start = local_slot(9, 12)
	service.reschedule_booking(made[1]["name"], new_start, by="Staff")
	before = len(reminders_of(made[1]["name"]))
	reminders.send_reminders(now=new_start - timedelta(minutes=1430))
	after = len(reminders_of(made[1]["name"]))
	R.check("s a moved booking is reminded for its new time (new key)", after == before + 1, (before, after))
	R.check(
		"s a reminder for the OLD time is not sent after the move",
		reminders.send_reminders(now=starts[1] - timedelta(minutes=1430)) == 0,
	)
	# a booking made closer to the start than the offset: no 24 h reminder, the 2 h one yes
	soon = datetime.now(UTC) + timedelta(hours=3)
	near = service.book(
		N["mail_single"],
		soon,
		booker("s9"),
		resource=N["mail_a"],
		override=True,
		source="Staff",
		through="Desk",
	)
	reminders.send_reminders(now=soon - timedelta(minutes=1430))
	reminders.send_reminders(now=soon - timedelta(minutes=110))
	R.check(
		"s made 3 h before: no 24 h reminder, one 2 h reminder",
		count("Booking Reminder Log", booking=near["name"], offset_minutes=1440) == 0
		and count("Booking Reminder Log", booking=near["name"], offset_minutes=120) == 1,
	)
	# the grace cap: a reminder whose moment is 150 minutes old is not sent, one that is 110 minutes old is
	capped = local_slot(9, 15)
	cap = service.book(N["mail_single"], capped, booker("s8"), resource=N["mail_a"])
	late = reminders.send_reminders(now=capped - timedelta(minutes=1440 - 150))
	R.check(
		"s past the grace (the moment is 150 minutes old): no 24 h reminder",
		late == 0 and count("Booking Reminder Log", booking=cap["name"]) == 0,
		late,
	)
	R.check(
		"s ... inside the grace (110 minutes old): the 24 h reminder",
		reminders.send_reminders(now=capped - timedelta(minutes=1440 - 110)) == 1,
	)
	# a reminder that the per-address limit drops is not counted as sent
	set_settings(max_mails_per_recipient_per_day=1)
	limited = local_slot(9, 16)
	one = service.book(N["mail_single"], limited, booker("s7"), resource=N["mail_a"])
	dropped = reminders.send_reminders(now=limited - timedelta(minutes=1430))
	set_settings(max_mails_per_recipient_per_day=0)
	cache = frappe.cache()
	digest = frappe.db.get_value("Booking", one["name"], "booker_email_hash")
	cache.delete(cache.make_key(f"foss_booking:mails:{digest}"))
	R.check(
		"s a reminder dropped by the per-address limit is not counted and no mail exists",
		dropped == 0 and len(reminders_of(one["name"])) == 0,
		dropped,
	)
	frappe.db.delete("Booking Reminder Offset")
	settings = frappe.get_doc("Booking Settings")
	for minutes in (1440, 120):
		settings.append("reminder_offsets", {"minutes_before": minutes})
	settings.save(ignore_permissions=True)
	frappe.db.commit()


def scenario_t():
	from foss_booking.booking_core import service
	from foss_booking.notify import purge

	mail_fixtures()
	mail_settings(mail_body_retention_days=30)
	frappe.clear_cache(doctype="Booking Settings")
	# purge: old mails of bookings go (with their recipients), new ones, foreign ones and a Sending one stay
	set_settings(confirm_by_email=1)
	one = service.book(N["mail_single"], local_slot(10, 9), booker("t1", language="en"), resource=N["mail_a"])
	set_settings(confirm_by_email=0)
	service.activate_booking(one["name"], token=one["token"])
	rows = [m["name"] for m in read_mails(one["name"])]
	R.check("t a booking with a live link has queued mails", len(rows) == 4, len(rows))
	foreign = frappe.sendmail(
		recipients=[f"{PREFIX.lower()}-foreign@example.com"],
		subject="ZZ",
		message="x",
		reference_doctype="Note",
		reference_name=f"{PREFIX} foreign",
		now=False,
	).name
	frappe.db.commit()
	old = "2000-01-01 00:00:00"
	for name in rows[:2] + [foreign]:
		frappe.db.set_value("Email Queue", name, "modified", old, update_modified=False)
	frappe.db.set_value("Email Queue", rows[1], "status", "Sending", update_modified=False)
	frappe.db.commit()
	removed = purge.purge_mail_bodies()
	left = set(frappe.get_all("Email Queue", filters={"name": ["in", rows + [foreign]]}, pluck="name"))
	R.check(
		"t the purge removes the old mail of the booking only (a Sending one, a new one and a foreign one stay)",
		removed == 1 and left == set(rows[1:]) | {foreign},
		(removed, sorted(left)),
	)
	R.check(
		"t ... and its recipient rows",
		count("Email Queue Recipient", parent=rows[0]) == 0
		and count("Email Queue Recipient", parent=rows[1]) == 1,
	)
	frappe.db.set_single_value("Booking Settings", "mail_body_retention_days", 0)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Settings")
	R.check(
		"t retention 0 = keep: nothing is purged", purge.purge_mail_bodies(now="2100-01-01 00:00:00") == 0
	)
	frappe.db.set_single_value("Booking Settings", "mail_body_retention_days", 30)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Settings")
	R.check(
		"t the job removes everything that is old by then",
		purge.purge_mail_bodies(now="2100-01-01 00:00:00") >= 2,
	)
	# hostile booker name, in the body, the subject (an owner text that holds the name) and the ICS
	hostile = "{{ x }} <script>alert(1)</script>\r\nBcc: evil@example.com\r\nX-Evil: 1"
	template = frappe.get_doc("Email Template", "Booking: confirmation (en)")
	kept = template.subject
	template.subject = "Hello {{ booker_name }}"
	template.save(ignore_permissions=True)
	frappe.db.commit()
	bad = service.book(
		N["mail_single"],
		local_slot(10, 10),
		{"name": hostile, "email": f"{PREFIX.lower()}-t2@example.com", "language": "en"},
		resource=N["mail_a"],
	)
	mails = read_mails(bad["name"])
	bk = to_booker(mails, f"{PREFIX.lower()}-t2@example.com")[0]
	R.check(
		"t hostile name: the subject is one line with the name as TEXT; no header was added",
		"{{ x }}" in bk["subject"]
		and "\n" not in bk["subject"]
		and "\r" not in bk["subject"]
		and "bcc" not in bk["headers"]
		and "x-evil" not in bk["headers"],
		(bk["subject"], bk["headers"]),
	)
	# Frappe 15 stores the tag escaped (bleach); Frappe 16 drops the element when the name is saved (nh3)
	R.check(
		"t ... the HTML holds no <script> tag, the text shows it escaped or not at all, `{{ x }}` was not evaluated",
		"<script>" not in bk["html"]
		and ("&lt;script&gt;" in bk["html"] or "alert(1)" not in bk["html"])
		and "{{ x }}" in bk["plain"],
		(
			"<script>" in bk["html"],
			"&lt;script&gt;" in bk["html"],
			"{{ x }}" in bk["plain"],
			bk["html"][bk["html"].find("script") - 80 : bk["html"].find("script") + 80],
		),
	)
	R.check(
		"t ... the ICS has one valid ATTENDEE for the booker and no injected property",
		bk["ics"] is not None
		and not [
			line
			for line in bk["ics_text"].replace("\r\n ", "").split("\r\n")
			if line.upper().startswith(("BCC", "X-EVIL"))
		]
		and len([a for a in bk["ics"].attendees if a.email == f"{PREFIX.lower()}-t2@example.com"]) == 1,
	)
	template = frappe.get_doc("Email Template", "Booking: confirmation (en)")
	template.subject = kept
	template.save(ignore_permissions=True)
	frappe.db.commit()
	# rate limit per address: the third confirm link in a day is not queued
	set_settings(confirm_by_email=1, max_mails_per_recipient_per_day=2)
	address = f"{PREFIX.lower()}-t3@example.com"
	made = [
		service.book(
			N["mail_single"],
			local_slot(11, 9) + timedelta(minutes=30 * i),
			{"name": f"{PREFIX} t3", "email": address},
			resource=N["mail_a"],
		)
		for i in range(3)
	]
	counts = [len(read_mails(m["name"])) for m in made]
	R.check("t rate limit 2 a day: two confirm links queued, the third not", counts == [1, 1, 0], counts)
	cache = frappe.cache()
	cache.delete(
		cache.make_key(
			f"foss_booking:mails:{frappe.db.get_value('Booking', made[0]['name'], 'booker_email_hash')}"
		)
	)
	set_settings(confirm_by_email=0, max_mails_per_recipient_per_day=0)
	R.check(
		"t ... and the booking of the third was made all the same",
		frappe.db.get_value("Booking", made[2]["name"], "status") == "Pending confirmation",
	)
	R.check(
		"t nothing was sent: every mail of the run is queued, none Sent or Error",
		count("Email Queue", reference_doctype="Booking", status="Sent") == 0
		and count("Email Queue", reference_doctype="Booking", status="Error") == 0,
	)


def set_system_zone(zone):
	frappe.db.set_single_value("System Settings", "time_zone", zone)
	frappe.db.commit()
	frappe.clear_cache()
	frappe.local.system_settings = None


def scenario_u():
	"""Reminders and the purge on a site whose SYSTEM time zone is east (Europe/Kyiv) or west (America/New_York) of UTC."""
	from foss_booking.booking_core import logic, service
	from foss_booking.notify import purge, reminders

	mail_fixtures()
	mail_settings(mail_body_retention_days=30)
	original = frappe.db.get_single_value("System Settings", "time_zone")
	try:
		for i, zone in enumerate(("Europe/Kyiv", "America/New_York")):
			set_system_zone(zone)
			now = datetime.now(UTC)
			extra = {"resource": N["mail_b"], "override": True, "source": "Staff", "through": "Desk"}
			late = service.book(
				N["mail_single_b"], now + timedelta(minutes=60 + 45 * i), booker(f"u{i}a"), **extra
			)
			good = service.book(
				N["mail_single_b"], now + timedelta(minutes=180 + 45 * i), booker(f"u{i}b"), **extra
			)
			created = frappe.db.get_value("Booking", late["name"], "created_utc")
			R.check(
				f"u {zone}: created_utc is the UTC instant of the insert",
				abs((created - now.replace(tzinfo=None)).total_seconds()) < 120,
				(created, now),
			)
			from foss_booking.patches import backfill_created_utc

			frappe.db.set_value("Booking", late["name"], "created_utc", None, update_modified=False)
			backfill_created_utc.execute()
			filled = frappe.db.get_value("Booking", late["name"], "created_utc")
			R.check(
				f"u {zone}: the backfill patch rebuilds created_utc from creation (system zone)",
				filled is not None and abs((filled - created).total_seconds()) < 5,
				(filled, created),
			)
			for made in (late, good):
				start = logic.from_db(
					frappe.utils.get_datetime(frappe.db.get_value("Booking", made["name"], "start_utc"))
				)
				reminders.send_reminders(now=start - timedelta(minutes=110))
			R.check(
				f"u {zone}: made 60 minutes before the start, the 2 h reminder is NOT due",
				count("Booking Reminder Log", booking=late["name"]) == 0,
			)
			R.check(
				f"u {zone}: made 3 hours before the start, the 2 h reminder IS sent (once)",
				count("Booking Reminder Log", booking=good["name"], offset_minutes=120) == 1
				and len(reminders_of(good["name"])) == 1,
			)
			# a row without `creation`: the patch skips it (no crash, created_utc stays NULL), the reminder is not blocked
			frappe.db.sql("update `tabBooking` set creation = null where name = %s", late["name"])
			frappe.db.set_value("Booking", late["name"], "created_utc", None, update_modified=False)
			backfill_created_utc.execute()
			start = logic.from_db(
				frappe.utils.get_datetime(frappe.db.get_value("Booking", late["name"], "start_utc"))
			)
			reminders.send_reminders(now=start - timedelta(minutes=110))
			R.check(
				f"u {zone}: NULL creation: the patch skips it and the reminder is not blocked",
				frappe.db.get_value("Booking", late["name"], "created_utc") is None
				and count("Booking Reminder Log", booking=late["name"], offset_minutes=120) == 1,
			)
			stamp = frappe.utils.now_datetime()
			rows = {}
			for key, shift in (
				("keep", timedelta(days=-30, hours=1)),
				("gone", timedelta(days=-30, hours=-1)),
			):
				rows[key] = frappe.sendmail(
					recipients=[f"{PREFIX.lower()}-u{i}{key}@example.com"],
					subject="ZZ",
					message="x",
					reference_doctype="Booking",
					reference_name=f"{PREFIX}-u-{key}",
					now=False,
				).name
				frappe.db.set_value(
					"Email Queue", rows[key], "modified", stamp + shift, update_modified=False
				)
			frappe.db.commit()
			removed = purge.purge_mail_bodies()
			R.check(
				f"u {zone}: the purge keeps a mail 1 h inside the retention and removes one 1 h outside it",
				removed == 1
				and frappe.db.exists("Email Queue", rows["keep"])
				and not frappe.db.exists("Email Queue", rows["gone"]),
				removed,
			)
	finally:
		set_system_zone(original)
	R.check(
		"u the system zone is restored",
		frappe.db.get_single_value("System Settings", "time_zone") == original,
	)


def scenario_v():
	from foss_booking.booking_core import service

	mail_fixtures()
	mail_settings()
	rr = service.book(N["mail_rr"], local_slot(0, 11), booker("v1"), resource=None)
	name = rr["name"]
	old = frappe.db.get_value("Booking", name, "resource")
	old_user, new_user = (MAIL_A, MAIL_B) if old == N["mail_a"] else (MAIL_B, MAIL_A)
	blocker = N["mail_single"] if old == N["mail_a"] else N["mail_single_b"]
	target = local_slot(1, 11)
	service.book(blocker, target, booker("v2"), resource=old)  # the old resource is busy then
	before = len(read_mails(name))
	moved = service.reschedule_booking(name, target, by="Staff")
	doc = frappe.get_doc("Booking", name)
	R.check(
		"v round robin: the move gave the booking to the other resource",
		doc.resource != old and moved["left"] == [old],
		(doc.resource, moved["left"]),
	)
	after = read_mails(name)[before:]
	gone = [m for m in after if m["to"] == [old_user]]
	R.check(
		"v the previous resource gets ONE mail: a CANCEL file, the booking's UID, the new sequence",
		len(gone) == 1
		and gone[0]["subject"].startswith("Запис скасовано")
		and gone[0]["ics"].method == "CANCEL"
		and gone[0]["ics"].uid == doc.ics_uid
		and gone[0]["ics"].sequence == 1,
		[(m["to"], m["subject"]) for m in after],
	)
	R.check(
		"v the booker, the owner and the new resource get the new time (REQUEST), once each",
		sorted(m["to"][0] for m in after if m["ics"] and m["ics"].method == "REQUEST")
		== sorted([f"{PREFIX.lower()}-v1@example.com", OWNER, new_user]),
		[(m["to"], m["subject"]) for m in after],
	)
	queued, sequence, token_hash = queue_count(), doc.ics_sequence, doc.token_hash
	again = service.reschedule_booking(name, target, by="Staff")
	doc.reload()
	R.check(
		"v a move to the same time is a no-op: nothing changed, no token, no mail, sequence and token kept",
		again["changed"] is False
		and again["token"] is None
		and doc.ics_sequence == sequence
		and doc.token_hash == token_hash
		and queue_count() == queued,
		again,
	)


SCENARIOS = {
	"a": scenario_a,
	"b": scenario_b,
	"c": scenario_c,
	"d": scenario_d,
	"e": scenario_e,
	"f": scenario_f,
	"g": scenario_g,
	"h": scenario_h,
	"i": scenario_i,
	"j": scenario_j,
	"k": scenario_k,
	"l": scenario_l,
	"m": scenario_m,
	"n": scenario_n,
	"o": scenario_o,
	"p": scenario_p,
	"q": scenario_q,
	"r": scenario_r,
	"s": scenario_s,
	"t": scenario_t,
	"u": scenario_u,
	"v": scenario_v,
	"w": m3c.scenario_w,
	"x": m3c.scenario_x,
	"y": m3c.guarded(m3c.scenario_y),
	"z": m3c.guarded(m3c.scenario_z),
	"zc": m3c.guarded(m3c.scenario_zc),
	"za": m3c.guarded(m3c.scenario_za),
	"zb": m3c.guarded(m3c.scenario_zb),
	"zd": m3c.guarded(m3c.scenario_zd),
	"zm": m3d.scenario_zm,
	"zn": m3d.scenario_zn,
	"zr": m3d.scenario_zr,
	"zx": m3d.scenario_zx,
	"zw": m3d.scenario_zw,
	"zp": m3d.scenario_zp,
	"zo": m3d.scenario_zo,
	"pa": m4.with_pages(m4.scenario_pa),
	"pb": m4.with_pages(m4.scenario_pb),
	"pc": m4.with_pages(m4.scenario_pc),
	"pd": m4.with_pages(m4.scenario_pd),
	"pe": m4.with_pages(m4.scenario_pe),
	"pf": m4.with_pages(m4.scenario_pf),
	"pg": m4.with_pages(m4.scenario_pg),
	"ph": m4.with_pages(m4.scenario_ph),
	"pi": m4.with_pages(m4.scenario_pi),
	"pj": m4.with_pages(m4.scenario_pj),
	"pk": m4.with_pages(m4.scenario_pk),
	"pr": m4.with_pages(m4.scenario_pr),
	"ps": m4.with_pages(m4.scenario_ps),
	"pm": m4.with_pages(m4.scenario_pm),
	"da": m5.scenario_da,
	"dr": m5.scenario_dr,
	"sr": m5.scenario_sr,
	"ik": m5.scenario_ik,
	"rc": m5.scenario_rc,
	"sc": m5.scenario_sc,
	"rm": m5.scenario_rm,
	"rp": m5.scenario_rp,
	"rd": m5.scenario_rd,
	"ww": m5.scenario_ww,
	"oa": m6.scenario_oa,
	"ob": m6.scenario_ob,
	"oc": m6.scenario_oc,
	"od": m6.scenario_od,
	"oe": m6.scenario_oe,
	**{
		key: getattr(shop, f"scenario_{key}")
		for key in ("ka", "kb", "kc", "kd", "ke", "kf", "kg", "kh", "ki", "kj", "kk", "kl", "km", "kn")
	},
	"vc": visibility.scenario_vc,
	"vb": visibility.scenario_vb,
	"vr": visibility.scenario_vr,
	"vk": visibility.scenario_vk,
}


def main(argv):
	global SITE, SITES, ROUNDS
	SITE, SITES = argv[0], os.getcwd()
	only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else list(SCENARIOS)
	ROUNDS = int(argv[argv.index("--rounds") + 1]) if "--rounds" in argv else ROUNDS
	connect(SITE, SITES)
	names = make_fixtures()
	N.update(names)
	m3c.bind(R, N, SITE, SITES)
	m3d.bind(R, N)
	m4.bind(R, N, SITE, SITES)
	m5.bind(R, N)
	m6.bind(R, N, SITE, SITES)
	shop.bind(R, N, SITE, SITES)
	visibility.bind(R, N)
	started, since = time.time(), frappe.utils.now()
	try:
		for key in only:
			print(f"--- scenario {key}: {SCENARIOS[key].__name__}", flush=True)
			try:
				SCENARIOS[key]()
			except Exception as error:  # noqa: BLE001
				import traceback

				traceback.print_exc()
				R.check(f"scenario {key} ran to the end", False, repr(error)[:200])
				frappe.db.rollback()
	finally:
		m3c.stop_server()
		m3c.teardown(since)
		teardown(since)
		visibility.cleanup()
		m4.cleanup(since)
	not_run = f", {R.not_run} NOT RUN" if R.not_run else ""
	print(
		f"\n{len(R.lines) - R.failed - R.not_run} passed, {R.failed} failed{not_run} in {time.time() - started:.0f}s"
	)
	return 1 if R.failed else 0


if __name__ == "__main__":
	sys.exit(main(sys.argv[1:]))
