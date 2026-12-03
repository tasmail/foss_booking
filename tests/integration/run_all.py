"""The integration scenarios of the booking core (milestone M3a) on a real site and a real MariaDB.

Run from the `sites` folder of a bench that has the app installed on a throw-away site (see AGENTS.md):

	cd <bench>/sites && ../env/bin/python <app>/tests/integration/run_all.py <site> [--only a,b,...] [--rounds N]

Scenarios (letters follow the milestone text): a concurrent duplicate, b forced IntegrityError, deadlock and timeout
injection, c real lock wait timeout, d round robin collision retry, e collective against single bookings, f hold
expiry and `activate_booking`, g cancel and reschedule, h seats, i ERPNext link, j DST day; and k free slots fed from
the database, l staff action and Specialist actions, m limits, tokens, webhook, approval, n schema and job, o guards and hostile input, p limits under parallel requests. The
fixtures are named `ZZ ...` and removed at the end. Exit code 1 when a check fails.
"""

import inspect
import multiprocessing
import os
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zoneinfo import ZoneInfo

import frappe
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


def book(event, start, tag, specialist=None, **extra):
	from foss_booking.booking_core import service

	return service.book(N[event], start, booker(tag), specialist=N.get(specialist), **extra)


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
	targets = [{"event_type": N["single"], "specialist": N["anna"]}]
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
	bookings = frappe.get_all("Booking", filters={"event_type": N["single"]}, pluck="name")
	R.check("a no Booking of a loser remains", len(bookings) == ROUNDS, len(bookings))
	R.check(
		"a every Booking has all its cells, no more",
		bookings and all(len(cells_of(b)) == expected_cells(b) == 6 for b in bookings),
	)
	R.check("a no orphan cells, no booking without cells", orphan_cells() == (0, 0), orphan_cells())
	R.check("a no mail was queued", count("Email Queue") == mails)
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
	service._offered = lambda ctx, start, now, chosen: [
		s.id for s in ctx.specialists
	]  # a stale engine answer
	try:
		result = book("rr", slot, "d1")
		doc = frappe.get_doc("Booking", result["name"])
		R.check(
			"d a collision on the first candidate retries the next one",
			doc.specialist == N["boris"],
			doc.specialist,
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
		"d two bookings of the same time go to two different specialists, in order",
		{
			frappe.db.get_value("Booking", first["name"], "specialist"),
			frappe.db.get_value("Booking", second["name"], "specialist"),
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
		"d the least recently booked specialist is picked",
		frappe.db.get_value("Booking", d6["name"], "specialist") == N["anna"]
		and frappe.db.get_value("Booking", pick["name"], "specialist") == N["boris"],
	)
	# real race: 8 processes, 2 specialists: exactly 2 win
	race = local_slot(3, 14)
	results = run_workers(
		SITE,
		SITES,
		WORKERS,
		[{"id": 0, "kind": "book", "start": iso(race), "targets": [{"event_type": N["rr"]}]}],
	)
	wins = [o for o in results[0] if o["ok"]]
	who = {frappe.db.get_value("Booking", o["name"], "specialist") for o in wins}
	R.check(
		"d 8 processes on a 2-specialist round robin slot: 2 win, 6 get 409",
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
		[{"event_type": N["single"], "specialist": N["anna"]}] * 3
		+ [{"event_type": N["single"], "specialist": N["boris"]}] * 3
		+ [{"event_type": N["team"]}] * 2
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
			"Booking", filters={"start_utc": start}, fields=["name", "event_type", "specialist", "status"]
		)
		team = [b for b in rows if b.event_type == N["team"]]
		singles = [b for b in rows if b.event_type == N["single"]]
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
	bookings = frappe.get_all(
		"Booking", filters={"event_type": ["in", [N["team"], N["single"]]]}, pluck="name"
	)
	partial = [b for b in bookings if len(cells_of(b)) != expected_cells(b)]
	R.check("e every booking has exactly the cells of all its participants", not partial, partial)
	for name in frappe.get_all("Booking", filters={"event_type": N["team"]}, pluck="name"):
		per = frappe.db.sql(
			"select specialist, count(*) from `tabBooking Slot Cell` where booking = %s group by specialist",
			name,
		)
		R.check(
			"e a collective booking has the same cells for both specialists",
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
		N["single"], iso(slot), iso(slot + timedelta(minutes=30)), specialist=N["clara"]
	)
	over = service.get_free_slots(
		N["single"], iso(slot), iso(slot + timedelta(minutes=30)), specialist=N["clara"], now=later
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
	frappe.db.set_value("Booking Event Type", N["single"], "cancel_cutoff_hours", 24)
	frappe.db.set_value("Booking Event Type", N["single"], "reschedule_cutoff_hours", 24)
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
	frappe.db.set_value("Booking Event Type", N["single"], "cancel_cutoff_hours", 0)
	frappe.db.set_value("Booking Event Type", N["single"], "reschedule_cutoff_hours", 0)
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
		[{"id": 0, "kind": "book", "start": iso(slot), "targets": [{"event_type": N["seats"]}]}],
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
		count("Booking Slot Cell", specialist=N["room"]) == 6 * 4 and orphan_cells() == (0, 0),
	)


# --- i: ERPNext link ---------------------------------------------------------------------------------------------


def scenario_i():
	from foss_booking.booking_core import erp, service

	if not erp.erpnext_installed():
		return R.check("i ERPNext is not installed here: the link must stay silent", True)
	mails = count("Email Queue")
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
	new = service.book(N["single"], slot, booker("i1"), specialist=N["anna"])
	doc = frappe.get_doc("Booking", new["name"])
	event = frappe.get_doc("Event", doc.event)
	R.check(
		"i a confirmed booking gets ONE Event mirror that sends no mail of its own",
		count("Event") == events + 1
		and event.send_reminder == 0
		and not event.sync_with_google_calendar
		and len(event.event_participants) == 1
		and not event.event_participants[0].email
		and count("Email Queue") == mails,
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
		specialist=N["anna"],
	)
	known_doc = frappe.get_doc("Booking", known["name"])
	R.check(
		"i a booker that is a Contact of a Customer: customer and contact are filled",
		known_doc.customer == customer.name and known_doc.contact == contact.name and not known_doc.lead,
	)
	set_settings(create_lead=1)
	lead_booking = service.book(N["single"], slot + timedelta(hours=2), booker("i2"), specialist=N["anna"])
	lead_doc = frappe.get_doc("Booking", lead_booking["name"])
	R.check(
		"i create_lead on: a Lead is created and linked",
		lead_doc.lead
		and lead_doc.created_lead == 1
		and count("Lead", email_id=f"{PREFIX.lower()}-i2@example.com") == 1,
	)
	again = service.book(N["single"], slot + timedelta(hours=3), booker("i2"), specialist=N["anna"])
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
		"i a collective booking has ONE Event with every specialist",
		team_doc.event
		and len(frappe.get_doc("Event", team_doc.event).event_participants) == 2
		and {r.event for r in team_doc.specialist_rows} == {team_doc.event},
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
		hurt = service.book(N["single"], slot + timedelta(hours=7), booker("i4"), specialist=N["anna"])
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
		plain = service.book(N["single"], local_slot(8, 9, weekday=1), booker("i5"), specialist=N["anna"])
	finally:
		erp.erpnext_installed = saved
	plain_doc = frappe.get_doc("Booking", plain["name"])
	R.check(
		"i without ERPNext nothing is linked and no flag is set",
		not plain_doc.event and not plain_doc.erp_link_failed and plain_doc.status == "Confirmed",
	)
	R.check("i no mail was queued by any of it", count("Email Queue") == mails)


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

	def free(event, specialist=None, **kw):
		return [
			datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00"))
			for s in service.get_free_slots(
				N[event], iso(day), iso(day + timedelta(hours=8)), specialist=N.get(specialist), **kw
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
	clara = frappe.get_doc("Booking Specialist", N["clara"])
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
		"Booking Calendar Connection", label=f"{PREFIX} feed", specialist=N["clara"], provider="ICS feed"
	)
	spec = frappe.get_doc("Booking Specialist", N["clara"])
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
	frappe.db.set_value("Booking Event Type", N["single"], "daily_limit", 2)
	frappe.db.commit()
	book("single", day, "k2", "boris")
	book("single", day + timedelta(minutes=30), "k3", "boris")
	R.check(
		"k the daily limit hides the rest of the day for that specialist",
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
	frappe.db.set_value("Booking Event Type", N["single"], "daily_limit", 0)
	frappe.db.commit()

	def first_local(zone):
		args = (N["single"], iso(day), iso(day + timedelta(hours=1)))
		return service.get_free_slots(*args, visitor_zone=zone, specialist=N["anna"])[0]["start_visitor"]

	R.check(
		"k an unknown visitor zone falls back to the business zone, never to a fixed one",
		first_local("Mars/Base") == first_local("Europe/Kyiv") == first_local(None),
	)


# --- l: staff action and specialist actions ----------------------------------------------------------------------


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
			specialist=N["anna"],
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
		specialist=N["anna"],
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
			specialist=N["anna"],
			override=1,
		)
		R.check("l the override never ignores the cell table", False)
	except Exception as error:  # noqa: BLE001
		R.check("l the override never ignores the cell table", "no longer available" in str(error))
	# a Specialist
	anna_user = insert(
		"User",
		email=f"{PREFIX.lower()}-anna@example.com",
		first_name=f"{PREFIX} Anna",
		send_welcome_email=0,
		roles=[{"role": "Booking Specialist"}],
	).name
	frappe.db.set_value("Booking Specialist", N["anna"], "user", anna_user)
	frappe.db.commit()
	past = local_slot(-2, 10)
	then = past - timedelta(days=2)
	mine = [
		service.book(
			N["single"], past + timedelta(minutes=30 * i), booker(f"l{i}"), specialist=N["anna"], now=then
		)
		for i in range(3)
	]
	theirs = service.book(N["single"], past, booker("l9"), specialist=N["boris"], now=then)
	future = book("single", local_slot(10, 10, weekday=1), "l8", "anna")
	frappe.set_user(anna_user)
	try:
		R.check(
			"l a Specialist can mark their own booking Completed (cells released)",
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
				f"l a Specialist cannot {action.__name__} a colleague's booking",
				frappe.PermissionError,
				action,
				theirs["name"],
			)
		R.raises(
			"l a Specialist cannot create bookings",
			frappe.PermissionError,
			actions.new_booking,
			N["single"],
			manager_slot,
			"x",
			"x@example.com",
		)
		R.raises("l a Specialist cannot approve", frappe.PermissionError, actions.approve, future["name"])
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
		specialist=N["anna"],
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
		specialist=N["anna"],
	)
	error = None
	try:
		service.book(
			N["single"],
			day + timedelta(hours=2),
			{"name": f"{PREFIX} Lim", "email": f" {PREFIX.lower()}-lim@EXAMPLE.com"},
			specialist=N["anna"],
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
			specialist=N["anna"],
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
		set(payload) == {"public_id", "status", "start_utc", "end_utc", "event_type", "specialists"}
		and payload["public_id"] == doc.public_id
		and payload["specialists"] == [f"{PREFIX} anna"]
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
			{"doctype": "Booking", "event_type": N["single"], "specialist": N["anna"], "booker_name": "x"}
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
		specialist=N["anna"],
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
		== ["specialist", "cell_start_utc", "seat"],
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
		"alter table `tabBooking Slot Cell` add unique `other_name` (specialist, cell_start_utc, seat)"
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
			specialist=N["anna"],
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
		count("Booking", event_type=N["single"], booker_email=["like", "zz-o4%"]) == 0,
	)
	odd = {**good, "time_zone": "../../x", "notes": "n" * 5_000_000, "name": "N" * 500, "language": "xx"}
	made = service.book(N["single"], slot, odd, specialist=N["anna"])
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
		N["single"], off, booker("o5"), specialist=N["clara"], through="Desk", source="Staff", override=True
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
	frappe.db.set_value("Booking Event Type", N["single"], "daily_limit", 1)
	frappe.db.commit()
	targets = [{"event_type": N["single"], "specialist": N["anna"]}]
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
		wins == 1 and not bad and count("Booking", event_type=N["single"]) == 1,
		(wins, [o.get("kind") for o in bad]),
	)
	frappe.db.set_value("Booking Event Type", N["single"], "daily_limit", 0)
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
	frappe.db.set_value("Booking Event Type", N["single"], "daily_limit", 100)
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
	frappe.db.set_value("Booking Event Type", N["single"], "daily_limit", 0)
	set_settings(max_bookings_per_email_per_day=0, max_open_bookings_per_email=0)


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
}


def main(argv):
	global SITE, SITES, ROUNDS
	SITE, SITES = argv[0], os.getcwd()
	only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else list(SCENARIOS)
	ROUNDS = int(argv[argv.index("--rounds") + 1]) if "--rounds" in argv else ROUNDS
	connect(SITE, SITES)
	names = make_fixtures()
	N.update(names)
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
		teardown(since)
	print(f"\n{len(R.lines) - R.failed} passed, {R.failed} failed in {time.time() - started:.0f}s")
	return 1 if R.failed else 0


if __name__ == "__main__":
	sys.exit(main(sys.argv[1:]))
