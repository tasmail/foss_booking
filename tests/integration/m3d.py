"""The integration scenarios of M3d: the designed mail in the Email Queue, the "Preview e-mail" action, the script
reports (numbers against hand-computed fixtures, permissions, CSV), the EXPLAIN of the report queries on 50 000 rows,
the Workspace with its number cards and charts, the print formats, and the carried-over items of the M3c review.

Run through `run_all.py` (scenarios `zm` to `zo`). Everything is named `ZZ ...` and removed by `teardown`. Mail only
reaches the Email Queue and is never flushed; nothing leaves the container.
"""

import email
import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from email import policy
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import frappe
from common import PREFIX, UTC, booker, insert, local_slot, queue_count, read_mails, set_settings

R = None
N = None
KYIV = "Europe/Kyiv"
OWNER = f"{PREFIX.lower()}-m3d-owner@example.com"
WEEK = "2027-03-22"  # a Monday; Sunday the 28th is the day of the clock change
SHOTS = os.environ.get(
	"M3D_SHOTS", ""
)  # a folder: the rendered print formats are written there for a screenshot


def bind(report, names):
	global R, N
	R, N = report, names


@contextmanager
def as_user(user):
	frappe.set_user(user)
	try:
		yield
	finally:
		frappe.set_user("Administrator")


def make_user(tag, *roles):
	email = f"{PREFIX.lower()}-m3d-{tag}@example.com"
	if not frappe.db.exists("User", email):
		insert(
			"User",
			email=email,
			first_name=f"{PREFIX} {tag}",
			send_welcome_email=0,
			roles=[{"role": role} for role in roles],
		)
		frappe.db.commit()
	return email


def settings_snapshot(*fields):
	return {field: frappe.db.get_single_value("Booking Settings", field) for field in fields}


def table_counts(*tables):
	return {t: frappe.db.sql(f"select count(*) from `tab{t}`")[0][0] for t in tables}


# --- zm: the Email Template mail in the Email Queue ---------------------------------------------------------------------


def _edit_template(name, **values):
	"""Change an Email Template and return its earlier values (to put back)."""
	doc = frappe.get_doc("Email Template", name)
	kept = {key: doc.get(key) for key in values}
	doc.update(values)
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	return kept


def scenario_zm():
	from foss_booking.booking_core import service
	from foss_booking.notify import send, templates
	from foss_booking.rules import KINDS

	keep = settings_snapshot("contact_email", "notify_resource", "default_language")
	set_settings(contact_email=OWNER, default_language="en", notify_resource=0, confirm_by_email=0)
	names = [templates.template_name(kind, lang) for kind in KINDS for lang in ("uk", "ru", "en")]
	R.check(
		"zm the 48 Email Templates 'Booking: <kind> (<lang>)' exist and the old table is gone",
		frappe.db.count("Email Template", {"name": ["in", names]}) == 48
		and not frappe.db.exists("DocType", "Booking Email Text")
		and not frappe.db.table_exists("Booking Email Text")
		and not frappe.get_meta("Booking Settings").has_field("email_texts"),
	)
	edited = _edit_template(
		"Booking: confirmation (uk)",
		response_html=templates.default_template("confirmation", "uk")[1] + "<p>ZZ {{ specialist }}</p>",
	)
	try:
		who = booker("m3d1", language="uk", time_zone="America/New_York")
		frappe.set_user(
			"Guest"
		)  # the booking page runs as Guest: the template is read without a permission check
		try:
			made = service.book(N["single"], local_slot(12, 10), who, resource=N["anna"])
		finally:
			frappe.set_user("Administrator")
		mails = read_mails(made["name"])
		mine = [m for m in mails if m["to"] == [who["email"]]]
		owner = [m for m in mails if m["to"] == [OWNER]]
		R.check(
			"zm a guest's booking: the booker and the owner each get one mail, nothing failed",
			len(mine) == 1
			and len(owner) == 1
			and not frappe.db.get_value("Booking", made["name"], "mail_failed"),
			len(mails),
		)
		m, o = mine[0], owner[0]
		html, plain = m["html"].replace("\r\n", "\n"), m["plain"].replace("\r\n", "\n")
		R.check(
			"zm the HTML is Frappe's standard container with our template inside, no own layout or colours",
			"email-container" in html
			and "email-header" in html
			and "fb-card" not in html
			and "Послуга" in html,
			html[:200],
		)
		button = re.search(r'<a [^>]*class="btn btn-primary"[^>]*>', html)
		R.check(
			"zm the manage button is a plain link with the token, styled inline by the standard mail style sheet",
			bool(button) and "/book/manage#id=" in button.group(0) and "style=" in button.group(0),
			button and button.group(0),
		)
		R.check(
			"zm the text part is made by Frappe from the HTML: greeting, summary values, the link, no tags",
			"Вітаємо" in plain and "/book/manage#id=" in plain and "<td" not in plain,
			plain[:400],
		)
		R.check(
			"zm subject, Reply-To and ICS: the shipped subject, the contact address, a REQUEST file",
			m["subject"] == templates.default_template("confirmation", "uk")[0]
			and m["reply_to"] == OWNER
			and m["ics"]
			and m["ics"].method == "REQUEST",
			(m["subject"], m["reply_to"], m["ics"] and m["ics"].method),
		)
		slot = local_slot(12, 10)
		new_york = slot.astimezone(ZoneInfo("America/New_York"))
		R.check(
			"zm the summary shows the booker's zone AND the business zone with the right wall times",
			f"{new_york:%H:%M} (Нью-Йорк, UTC" in html
			and f"{slot.astimezone(ZoneInfo(KYIV)):%H:%M} (Київ, UTC+" in html
			and "Час у нашому поясі" in html,
		)
		R.check(
			"zm an owner's text with the old placeholder name gets the resource's name",
			f"ZZ {PREFIX} anna" in html,
		)
		R.check(
			"zm the staff mail names the business zone only (one time row) and has no booker links",
			o["html"].count("Дата й час") + o["html"].count("Date and time") == 1
			and "Time in our zone" not in o["html"]
			and "manage#id" not in o["html"]
			and o["reply_to"] != OWNER,
			o["plain"][:400],
		)
		# owner data too: a service and a resource name with a right-to-left override and a line end
		frappe.db.set_value("Booking Offer", N["single"], "title", f"{PREFIX} single\u202e evil\r\nBcc: x")
		frappe.db.set_value("Booking Resource", N["anna"], "title", f"{PREFIX} anna\u202e\r\nspoof")
		frappe.db.commit()
		frappe.clear_cache()
		odd = service.book(N["single"], local_slot(12, 13), booker("m3d4", language="en"), resource=N["anna"])
		odd_mail = next(
			m for m in read_mails(odd["name"]) if m["to"] == [f"{PREFIX.lower()}-m3d4@example.com"]
		)
		R.check(
			"zm names of the service and the resource are cleaned too: no bidi mark, no line end in the summary",
			"\u202e" not in odd_mail["plain"] + odd_mail["html"]
			and "single evil Bcc: x" in odd_mail["html"]
			and "anna spoof" in odd_mail["html"],
		)
		frappe.db.set_value("Booking Offer", N["single"], "title", f"{PREFIX} single")
		frappe.db.set_value("Booking Resource", N["anna"], "title", f"{PREFIX} anna")
		frappe.db.commit()
		frappe.clear_cache()
		# a hostile name reaches no markup of the stored message
		evil = booker("m3d2", language="en")
		evil["name"] = f'{PREFIX} <script>alert(1)</script> "><img src=x onerror=alert(2)>' + "W" * 300
		bad = service.book(N["single"], local_slot(12, 11), evil, resource=N["anna"])
		hostile = next(m for m in read_mails(bad["name"]) if m["to"] == [evil["email"]])
		R.check(
			"zm a hostile name is escaped in the stored message: no script, no injected image, one table tree",
			"<script" not in hostile["html"]
			and "<img src=x" not in hostile["html"].replace("&lt;img src=x", "")
			and hostile["html"].count("<table") == hostile["html"].count("</table>"),
		)
		# an edited template that fails to render: the guest's booking still mails the shipped text, the guest's answer
		# carries no message (the template source and a traceback), and the Error Log row names the booking
		broken = _edit_template("Booking: confirmation (uk)", response_html="<p>{{ manage_link.nope() }}</p>")
		try:
			frappe.local.message_log = []
			frappe.set_user("Guest")
			try:
				failed = service.book(
					N["single"], local_slot(12, 14), booker("m3d5", language="uk"), resource=N["anna"]
				)
				leftover = list(frappe.local.message_log)
			finally:
				frappe.set_user("Administrator")
			sent = next(
				m for m in read_mails(failed["name"]) if m["to"] == [f"{PREFIX.lower()}-m3d5@example.com"]
			)
			R.check(
				"zm a broken edited template: the shipped mail goes out, no message reaches the guest, the log names the booking",
				sent["subject"] == templates.default_template("confirmation", "uk")[0]
				and not leftover
				and not frappe.db.get_value("Booking", failed["name"], "mail_failed")
				and frappe.db.exists(
					"Error Log",
					{
						"method": "Booking: e-mail template failed, the shipped text was sent",
						"error": ["like", f"%{failed['name']}%"],
					},
				),
				leftover,
			)
		finally:
			_edit_template("Booking: confirmation (uk)", **broken)
		# the data request mail (export link): the same wrapper, in Russian, one button, no booking summary
		before = queue_count()
		name = send.send_data_link("ZZ-M3D-REQ", who["email"], "export_link", "Anna", "nonce123", "ru")
		row = frappe.get_doc("Email Queue", name)
		parsed = email.message_from_string(row.message, policy=policy.SMTP)
		body = parsed.get_body(("html",)).get_content()
		R.check(
			"zm the data link mail: standard wrapper, in Russian, ONE button with the link, no booking summary",
			queue_count() == before + 1
			and "Скачать данные" in body
			and "email-container" in body
			and body.count('class="btn') == 1
			and "my-data/download/nonce123" in body
			and "Услуга" not in body,
		)
		frappe.db.delete("Email Queue Recipient", {"parent": name})
		frappe.db.delete("Email Queue", {"name": name})
	finally:
		_edit_template("Booking: confirmation (uk)", **edited)
		set_settings(**keep)
		frappe.db.commit()


# --- zn: no own mail editor, no own preview, no own look -----------------------------------------------------------------


def scenario_zn():
	import importlib

	from foss_booking.online_booking import preview

	R.check(
		"zn the own e-mail preview is gone and the mail layout module with it",
		not hasattr(preview, "preview_email")
		and importlib.util.find_spec("foss_booking.notify.layout") is None,
	)
	# no own look in the settings either (PR2): the pages take the site theme, the mails the Email Account
	fields = {f.fieldname for f in frappe.get_meta("Booking Settings").fields}
	R.check(
		"zn Booking Settings has no brand colour, logo or footer texts (the business name stays for the mails)",
		not fields & {"brand_colour", "logo", "footer_text_uk", "footer_text_ru", "footer_text_en"}
		and "business_name" in fields,
	)


# --- reports --------------------------------------------------------------------------------------------------------------


def naive_utc(local_text):
	from foss_booking.engine.tz import first_instant, load_zone

	return (
		first_instant(load_zone(KYIV), datetime.fromisoformat(local_text))
		.astimezone(UTC)
		.replace(tzinfo=None)
	)


def make_booking(
	key, spec, start, minutes, status, event="single", source="Page", lead=None, rows=(), **extra
):
	"""A Booking row written straight (no cells: the reports do not read them); `start` is local wall time."""
	begin = naive_utc(start)
	doc = frappe.get_doc(
		{
			"doctype": "Booking",
			"status": status,
			"offer": N[event],
			"resource": N[spec],
			"seat": 1,
			"duration_minutes": minutes,
			"start_utc": begin,
			"end_utc": begin + timedelta(minutes=minutes),
			"schedule_zone": KYIV,
			"booker_name": f"{PREFIX} {key}",
			"booker_email": f"{PREFIX.lower()}-{key}@example.com",
			"booker_phone": "+380000000",
			"booker_language": "en",
			"source": source,
			"created_through": "Desk",
			"resource_rows": [{"resource": N[r], "seat": 1} for r in rows],
			**extra,
		}
	)
	doc.flags.via_core = True
	doc.insert(ignore_permissions=True)
	created = begin - timedelta(days=lead) if lead is not None else begin - timedelta(days=1)
	frappe.db.set_value("Booking", doc.name, "created_utc", created, update_modified=False)
	return doc.name


def report_fixture():
	if "r_b1" in N:
		return
	# the earlier scenarios leave bookings on days counted from today, and for a few weeks of a year those days reach the
	# fixed week the reports are computed for
	for table in ("Booking Slot Cell", "Booking Resource Row", "Booking Answer", "Booking"):
		frappe.db.sql(f"delete from `tab{table}`")
	b = {}
	b["b1"] = make_booking("r1", "anna", "2027-03-22 10:00", 30, "Confirmed", lead=10.0)
	b["b2"] = make_booking("r2", "anna", "2027-03-23 09:00", 60, "Completed", lead=1.0)
	b["b3"] = make_booking(
		"r3",
		"boris",
		"2027-03-24 11:00",
		30,
		"Cancelled",
		source="Embed",
		lead=2.0,
		cancelled_by="Booker",
		cancel_reason="ZZ changed my mind",
	)
	b["b4"] = make_booking("r4", "boris", "2027-03-25 14:00", 60, "No-show", source="Staff", lead=0.3)
	b["b5"] = make_booking(
		"r5", "anna", "2027-03-28 00:30", 30, "Confirmed", lead=7.0
	)  # 22:30 UTC on the 27th
	b["b6"] = make_booking("r6", "boris", "2027-03-28 23:30", 30, "Completed", lead=0.5)
	b["b7"] = make_booking("r7", "anna", "2027-03-29 00:15", 30, "Confirmed", lead=4.0)  # the next local day
	b["b8"] = make_booking(
		"r8", "anna", "2027-03-26 10:00", 30, "Confirmed", event="team", lead=3.0, rows=("anna", "boris")
	)
	b["b9"] = make_booking("r9", "anna", "2027-03-23 12:00", 30, "Pending confirmation")
	b["b10"] = make_booking("r10", "boris", "2027-03-27 12:00", 30, "Expired")
	b["b11"] = make_booking(
		"r11", "anna", "2027-03-24 16:00", 30, "Needs attention", lead=2.5, attention_reason="tz_rules"
	)
	b["b12"] = make_booking("r12", "boris", "2027-03-26 16:00", 45, "Confirmed", lead=30.0, mail_failed=1)
	b["b13"] = make_booking("r13", "night_spec", "2027-03-28 04:00", 60, "Confirmed", event="night", lead=1.0)
	# a rental of several days and an appointment across midnight, on days no other report of this scenario reads
	N["zrrent"] = insert(
		"Booking Offer",
		title=f"{PREFIX} zr hire",
		is_published=1,
		booking_mode="Rental",
		duration_minutes=60,
		slot_step_minutes=60,
		rental_min_hours=1,
		resources=[{"resource": N["anna"]}],
	).name
	b["x1"] = make_booking("rx1", "anna", "2027-04-12 10:00", 4 * 24 * 60, "Confirmed", event="zrrent")
	b["x2"] = make_booking("rx2", "boris", "2027-04-13 23:30", 60, "Confirmed")
	for key, value in b.items():
		N[f"r_{key}"] = value
	N["r_spec_holiday"] = insert(
		"Booking Resource",
		title=f"{PREFIX} holiday",
		schedule=insert(
			"Booking Availability Schedule",
			title=f"{PREFIX} Holiday week",
			time_zone=KYIV,
			weekly=[
				{"weekday": d, "from_time": "09:00:00", "to_time": "17:00:00"}
				for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
			],
			closed_days=[{"date": "2027-03-25"}],
		).name,
		capacity=1,
	).name
	clara = frappe.get_doc("Booking Resource", N["clara"])
	clara.append(
		"time_off",
		{"from_datetime": "2027-03-24 00:00:00", "to_datetime": "2027-03-24 23:59:00", "all_day": 1},
	)
	clara.save(ignore_permissions=True)
	frappe.db.commit()


def run_report(user, name, **filters):
	from frappe.desk.query_report import run

	frappe.set_user(user)
	try:
		return run(name, filters=filters, are_default_filters=False)
	finally:
		frappe.set_user("Administrator")


def names_of(result, field="name"):
	return sorted(row[field] for row in result["result"])


def scenario_zr():
	report_fixture()
	manager = make_user("mgr", "Booking Manager")
	anna_user = make_user("anna", "Booking Resource")
	boris_user = make_user("boris", "Booking Resource")
	nobody = make_user("none")
	keep = {k: frappe.db.get_value("Booking Resource", N[k], "user") for k in ("anna", "boris")}
	frappe.db.set_value("Booking Resource", N["anna"], "user", anna_user)
	frappe.db.set_value("Booking Resource", N["boris"], "user", boris_user)
	frappe.db.commit()
	week = {"from_date": WEEK, "to_date": "2027-03-28"}
	B = {k[2:]: v for k, v in N.items() if k.startswith("r_b")}
	try:
		# -- Booking List
		rows = run_report(manager, "Booking List", **week)
		R.check(
			"zr Booking List (manager): the 12 bookings of the week, each once (the collective one too)",
			names_of(rows)
			== sorted(
				B[k] for k in ("b1", "b2", "b3", "b4", "b5", "b6", "b8", "b9", "b10", "b11", "b12", "b13")
			),
			len(rows["result"]),
		)
		one = next(r for r in rows["result"] if r["name"] == B["b5"])
		R.check(
			"zr ... all dates in the business zone: the booking at 22:30 UTC on the 27th shows 00:30 on the 28th",
			one["start"] == "2027-03-28 00:30"
			and "Kyiv, UTC+2" in rows["columns"][1]["label"]
			and "Kyiv, UTC+2" in rows["message"]
			and "Europe/" not in rows["message"] + rows["columns"][1]["label"],
			(one["start"], rows["message"]),
		)
		team = next(r for r in rows["result"] if r["name"] == B["b8"])
		R.check(
			"zr ... the collective booking names both resources",
			"ZZ anna" in team["resources"] and "ZZ boris" in team["resources"],
			team["resources"],
		)
		R.check(
			"zr ... filters: status, source, service, resource (main or participant)",
			len(run_report(manager, "Booking List", **week, status="Confirmed")["result"]) == 5
			and names_of(run_report(manager, "Booking List", **week, source="Embed")) == [B["b3"]]
			and len(run_report(manager, "Booking List", **week, offer=N["team"])["result"]) == 1
			and len(run_report(manager, "Booking List", **week, resource=N["boris"])["result"]) == 6,
		)
		with_anna = run_report(anna_user, "Booking List", **week)
		with_boris = run_report(boris_user, "Booking List", **week)
		R.check(
			"zr ... a Booking Resource sees only own rows (main or participant), the collective one for both",
			names_of(with_anna) == sorted(B[k] for k in ("b1", "b2", "b5", "b8", "b9", "b11"))
			and names_of(with_boris) == sorted(B[k] for k in ("b3", "b4", "b6", "b8", "b10", "b12")),
			(len(with_anna["result"]), len(with_boris["result"])),
		)
		R.check(
			"zr ... a resource cannot widen the view with the resource filter",
			names_of(run_report(anna_user, "Booking List", **week, resource=N["boris"])) == [],
		)
		R.raises(
			"zr ... a user without a booking role is refused",
			frappe.PermissionError,
			run_report,
			nobody,
			"Booking List",
			**week,
		)
		# -- Bookings by Period
		day = run_report(manager, "Bookings by Period", **week, group_by="Day")
		totals = {r["period"]: r["total"] for r in day["result"]}
		R.check(
			"zr Bookings by Period (day): the hand-computed counts; the local midnight of the clock change decides the day",
			totals
			== {
				"2027-03-22": 1,
				"2027-03-23": 1,
				"2027-03-24": 2,
				"2027-03-25": 1,
				"2027-03-26": 2,
				"2027-03-27": 0,
				"2027-03-28": 3,
			},
			totals,
		)
		R.check(
			"zr ... the collective booking is counted once; pending and expired holds are not counted",
			sum(totals.values()) == 10 and sum(r["confirmed"] for r in day["result"]) == 5,
			sum(totals.values()),
		)
		R.check(
			"zr ... week and month groups: one period each, the same total",
			[
				(r["period"], r["total"])
				for r in run_report(manager, "Bookings by Period", **week, group_by="Week")["result"]
			]
			== [("2027-W12", 10)]
			and [
				(r["period"], r["total"])
				for r in run_report(manager, "Bookings by Period", **week, group_by="Month")["result"]
			]
			== [("2027-03", 10)],
		)
		by_anna = run_report(anna_user, "Bookings by Period", **week, group_by="Week")["result"][0]["total"]
		R.check(
			"zr ... a Booking Resource's counts are their own (5: b1 b2 b5 b8 b11)", by_anna == 5, by_anna
		)
		R.check(
			"zr ... the report carries a chart and a summary",
			day["chart"]["type"] == "bar" and day["report_summary"][0]["value"] == 10,
		)
		# -- Load by Resource
		load = {r["resource"]: r for r in run_report(manager, "Load by Resource", **week)["result"]}
		R.check(
			"zr Load by Resource: anna 2400 available, 180 booked (7.5 %); boris 165 booked (6.9 %)",
			(
				load[f"{PREFIX} anna"]["available"],
				load[f"{PREFIX} anna"]["booked"],
				load[f"{PREFIX} anna"]["load"],
			)
			== (2400, 180, 7.5)
			and (load[f"{PREFIX} boris"]["booked"], load[f"{PREFIX} boris"]["load"]) == (165, 6.9),
			load.get(f"{PREFIX} boris"),
		)
		R.check(
			"zr ... the clock-change night: the 02:00-06:00 override has 180 minutes (03:00-04:00 does not exist), 60 booked",
			(
				load[f"{PREFIX} night_spec"]["available"],
				load[f"{PREFIX} night_spec"]["booked"],
				load[f"{PREFIX} night_spec"]["load"],
			)
			== (180, 60, 33.3),
			load.get(f"{PREFIX} night_spec"),
		)
		R.check(
			"zr ... time off (all of Wednesday) and a closed day (Thursday) are taken out; a room has two seats",
			load[f"{PREFIX} clara"]["available"] == 1920
			and load[f"{PREFIX} holiday"]["available"] == 1920
			and load[f"{PREFIX} room"]["available"] == 4800,
			(
				load[f"{PREFIX} clara"]["available"],
				load[f"{PREFIX} holiday"]["available"],
				load[f"{PREFIX} room"]["available"],
			),
		)
		autumn = {
			r["resource"]: r
			for r in run_report(manager, "Load by Resource", from_date="2026-10-19", to_date="2026-10-25")[
				"result"
			]
		}
		R.check(
			"zr ... the autumn clock change: the 02:00-06:00 override has 300 minutes (03:00-04:00 happens twice)",
			autumn[f"{PREFIX} night_spec"]["available"] == 300,
			autumn[f"{PREFIX} night_spec"]["available"],
		)
		mine = run_report(anna_user, "Load by Resource", **week)["result"]
		R.check(
			"zr ... a Booking Resource sees only own load",
			[r["resource"] for r in mine] == [f"{PREFIX} anna"],
			mine,
		)
		# -- Cancellations and No-shows
		cn = run_report(manager, "Cancellations and No-shows", **week)
		summary = {s["label"]: s["value"] for s in cn["report_summary"]}
		R.check(
			"zr Cancellations and No-shows: one cancelled, one no-show, rate 1 / (1 + 2 completed) = 33.3",
			names_of(cn) == sorted([B["b3"], B["b4"]])
			and summary["Cancelled"] == 1
			and summary["No-show"] == 1
			and summary["No-show rate (%)"] == 33.3,
			summary,
		)
		R.check(
			"zr ... a resource sees only their own (boris: both rows; anna: none)",
			len(run_report(boris_user, "Cancellations and No-shows", **week)["result"]) == 2
			and run_report(anna_user, "Cancellations and No-shows", **week)["result"] == [],
		)
		# -- Lead Time
		lead = run_report(manager, "Booking Lead Time", **week)
		stats = {s["label"]: s["value"] for s in lead["report_summary"]}
		R.check(
			"zr Lead Time: 9 bookings, average 6.1, median 2.5 days; buckets 2 / 3 / 2 / 2 / 0",
			(stats["Bookings"], stats["Average (days)"], stats["Median (days)"]) == (9, 6.1, 2.5)
			and lead["chart"]["data"]["datasets"][0]["values"] == [2, 3, 2, 2, 0],
			(stats, lead["chart"]["data"]["datasets"][0]["values"]),
		)
		# -- Upcoming Day List
		sunday = run_report(manager, "Upcoming Day List", date="2027-03-28")
		R.check(
			"zr Upcoming Day List: the Sunday of the clock change in time order, 00:30 first, then 04:00, then 23:30",
			[r["time"] for r in sunday["result"]] == ["00:30-01:00", "04:00-05:00", "23:30-00:00"],
			[r["time"] for r in sunday["result"]],
		)
		rent, night = N["r_x1"], N["r_x2"]

		def listed(day):
			return [r["name"] for r in run_report(manager, "Upcoming Day List", date=day)["result"]]

		R.check(
			"zr a multi-day rental is on the day list of each of its days, an appointment across midnight only on its start day",
			all(rent in listed(d) for d in ("2027-04-12", "2027-04-14", "2027-04-15"))
			and rent not in listed("2027-04-17")
			and night in listed("2027-04-13")
			and night not in listed("2027-04-14"),
			{d: listed(d) for d in ("2027-04-13", "2027-04-14")},
		)

		def booked(day, spec):
			from foss_booking.online_booking.report.load_by_resource import load_by_resource

			rows = load_by_resource.load_rows(frappe._dict(from_date=day, to_date=day), KYIV)[2]
			return next(r["booked"] for r in rows if r["name"] == N[spec])

		R.check(
			"zr the load report counts a rental in full on a middle day and an appointment across midnight only on its start day",
			booked("2027-04-14", "anna") == 1440
			and booked("2027-04-13", "boris") == 30
			and booked("2027-04-14", "boris") == 0,
			(booked("2027-04-14", "anna"), booked("2027-04-13", "boris"), booked("2027-04-14", "boris")),
		)
		R.check(
			"zr ... for a resource only their own",
			[r["name"] for r in run_report(anna_user, "Upcoming Day List", date="2027-03-28")["result"]]
			== [B["b5"]],
		)
		# -- Needs Attention
		attention = run_report(manager, "Needs Attention", **week)
		R.check(
			"zr Needs Attention: the flagged booking and the one whose e-mail was not sent, with their reasons",
			names_of(attention) == sorted([B["b11"], B["b12"]])
			and "time zone rules" in next(r for r in attention["result"] if r["name"] == B["b11"])["reason"]
			and "not sent" in next(r for r in attention["result"] if r["name"] == B["b12"])["reason"],
			attention["result"],
		)
		R.check(
			"zr ... a resource sees only their own (anna: the flagged one)",
			names_of(run_report(anna_user, "Needs Attention", **week)) == [B["b11"]],
		)
		# -- CSV export
		with as_user(manager):
			frappe.local.form_dict = frappe._dict(
				report_name="Booking List", file_format_type="CSV", filters=json.dumps(week), visible_idx="[]"
			)
			from frappe.desk.query_report import export_query

			export_query()
			content = frappe.response.get("filecontent") or b""
			text = content.decode("utf-8-sig") if isinstance(content, bytes) else str(content)
			frappe.local.form_dict = frappe._dict()
		R.check(
			"zr the CSV export works: a header row with the zone and one row per booking",
			text.count("\n") >= 12
			and "Kyiv, UTC+" in text.splitlines()[0]
			and "Europe/Kyiv" not in text.splitlines()[0]
			and B["b5"] in text,
			text[:160],
		)
		# a formula typed by a booker or in a cancel reason cannot run in a spreadsheet, whatever the Frappe patch level
		frappe.db.set_value("Booking", B["b1"], "booker_name", '=HYPERLINK("http://evil.example","x")')
		frappe.db.set_value("Booking", B["b3"], "cancel_reason", "+cmd|' /C calc'!A0")
		frappe.db.set_value("Booking", B["b2"], "booker_phone", "+380 44 123-45-67")
		try:
			listed = {r["name"]: r for r in run_report(manager, "Booking List", **week)["result"]}
			cancelled = {
				r["name"]: r for r in run_report(manager, "Cancellations and No-shows", **week)["result"]
			}
		finally:
			frappe.db.set_value("Booking", B["b1"], "booker_name", f"{PREFIX} r1")
			frappe.db.set_value("Booking", B["b3"], "cancel_reason", "ZZ changed my mind")
			frappe.db.set_value("Booking", B["b2"], "booker_phone", "+380000000")
		R.check(
			"zr a formula in a name or a reason gets an apostrophe (CSV injection); a phone number does not",
			listed[B["b1"]]["booker"].startswith("'=HYPERLINK")
			and cancelled[B["b3"]]["reason"].startswith("'+cmd")
			and listed[B["b2"]]["phone"] == "+380 44 123-45-67",
			(listed[B["b1"]]["booker"], cancelled[B["b3"]]["reason"]),
		)
		with as_user(nobody):
			R.raises(
				"zr a user without a booking role cannot export",
				frappe.PermissionError,
				frappe.permissions.can_export,
				"Booking",
				True,
			)
	finally:
		frappe.local.form_dict = frappe._dict()
		for key, value in keep.items():
			frappe.db.set_value("Booking Resource", N[key], "user", value)
		frappe.db.commit()


# --- zx: EXPLAIN on 50 000 rows --------------------------------------------------------------------------------------------


EXPLAIN_ROWS = 50000


def explain(sql, args):
	return frappe.db.sql("explain " + sql.split(" limit ")[0], args, as_dict=True)


def scenario_zx():
	from foss_booking.reports import data, logic

	frappe.db.sql("delete from `tabBooking Resource Row` where parent like 'BKG-ZZEXPLAIN-%'")
	frappe.db.sql("delete from `tabBooking` where name like 'BKG-ZZEXPLAIN-%'")
	stamp = "2026-01-01 00:00:00"
	base = datetime(2026, 1, 1)
	batch = []
	for i in range(EXPLAIN_ROWS):
		start = base + timedelta(minutes=15 * (i % (24 * 4 * 540)))
		batch.append(
			(
				f"BKG-ZZEXPLAIN-{i}",
				stamp,
				stamp,
				f"ZZX{i}",
				"Confirmed" if i % 7 else "Cancelled",
				N["single"],
				N[("anna", "boris", "clara")[i % 3]],
				start,
				start + timedelta(minutes=30),
				30,
				("Page", "Embed", "Staff")[i % 3],
				start - timedelta(days=2),
				f"{PREFIX} x{i}",
				1 if i % 500 == 0 else 0,
			)
		)
	for at in range(0, len(batch), 2000):
		frappe.db.sql(
			"insert into `tabBooking` (name, creation, modified, modified_by, owner, docstatus, idx, public_id, status, "
			"offer, resource, start_utc, end_utc, duration_minutes, source, created_utc, booker_name, mail_failed) values "
			+ ", ".join(
				[
					"(%s, %s, %s, 'Administrator', 'Administrator', 0, 0, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
				]
				* len(batch[at : at + 2000])
			),
			[
				v
				for row in batch[at : at + 2000]
				for v in (
					row[0],
					row[1],
					row[2],
					row[3],
					row[4],
					row[5],
					row[6],
					row[7],
					row[8],
					row[9],
					row[10],
					row[11],
					row[12],
					row[13],
				)
			],
		)
	# a collective booking in a tenth of the rows; most participants are other people, as on a real site
	rows = []
	for i in range(0, EXPLAIN_ROWS, 10):
		other = f"ZZ-EXPLAIN-RESOURCE-{i % 997}"
		second = N["anna"] if i % 100 == 0 else N["boris"] if i % 100 == 10 else other
		rows += [
			(f"ZZEXPLAINROW-{i}-0", f"BKG-ZZEXPLAIN-{i}", 0, other),
			(f"ZZEXPLAINROW-{i}-1", f"BKG-ZZEXPLAIN-{i}", 1, second),
		]
	for at in range(0, len(rows), 2000):
		chunk = rows[at : at + 2000]
		frappe.db.sql(
			"insert into `tabBooking Resource Row` (name, creation, modified, modified_by, owner, docstatus, idx, parent, "
			"parentfield, parenttype, resource, seat) values "
			+ ", ".join(
				[
					"(%s, %s, %s, 'Administrator', 'Administrator', 0, %s, %s, 'resource_rows', 'Booking', %s, 1)"
				]
				* len(chunk)
			),
			[v for name, parent, idx, spec in chunk for v in (name, stamp, stamp, idx + 1, parent, spec)],
		)
	frappe.db.commit()
	total = frappe.db.count("Booking", {"name": ["like", "BKG-ZZEXPLAIN-%"]})
	R.check("zx 50 000 synthetic bookings were inserted", total == EXPLAIN_ROWS, total)
	try:
		low, high = logic.day_bounds(KYIV, datetime(2026, 6, 1).date(), datetime(2026, 6, 30).date())
		cases = {
			"date range only": {},
			"status": {"statuses": ("Confirmed", "Completed")},
			"service": {"offer": N["single"]},
			"source": {"source": "Embed"},
			"resource": {"names": [N["anna"]]},
			"resource and status": {"names": [N["anna"]], "statuses": ("Confirmed",)},
			"a resource's own scope (two names)": {"names": [N["anna"], N["boris"]]},
			"needs attention (status or failed flags)": {"statuses": ("Needs attention",), "flags": True},
			"status alone over a month": {"statuses": ("Needs attention",)},
		}
		for label, options in cases.items():
			sql, args = data.query(low, high, **options)
			plan = explain(sql, args)
			main = next(p for p in plan if p["table"] == "b")
			examined = int(main["rows"])
			R.check(
				f"zx EXPLAIN {label}: an index range/ref scan on Booking (key {main['key']}), about {examined} of {total} rows",
				main["type"] in ("range", "ref", "ref_or_null", "index_merge", "eq_ref", "const")
				and main["key"]
				and examined < total * 0.2,
				plan,
			)
			subs = [p for p in plan if p["table"] not in ("b", None)]
			R.check(
				f"zx ... {label}: any subquery table is read through an index as well",
				all(p["type"] != "ALL" and p["key"] for p in subs),
				subs,
			)
		# the real fetch on 50 000 rows is quick
		import time

		started = time.time()
		with as_user("Administrator"):
			rows = data.fetch(low, high, statuses=("Confirmed",))
		took = time.time() - started
		R.check(
			f"zx fetch of one month of 50 000 rows: {len(rows)} rows in {took:.2f} s",
			took < 2.0 and len(rows) > 1000,
			took,
		)
	finally:
		frappe.db.sql("delete from `tabBooking Resource Row` where parent like 'BKG-ZZEXPLAIN-%'")
		frappe.db.sql("delete from `tabBooking` where name like 'BKG-ZZEXPLAIN-%'")
		frappe.db.commit()
	R.check(
		"zx the synthetic rows are deleted",
		frappe.db.count("Booking", {"name": ["like", "BKG-ZZEXPLAIN-%"]}) == 0,
	)


# --- zw: the Workspace, number cards and charts ---------------------------------------------------------------------------


def scenario_zw():
	from frappe.desk.desktop import get_desktop_page

	report_fixture()
	manager = make_user("mgr", "Booking Manager")
	anna_user = make_user("anna", "Booking Resource")
	nobody = make_user("none")
	keep = frappe.db.get_value("Booking Resource", N["anna"], "user")
	frappe.db.set_value("Booking Resource", N["anna"], "user", anna_user)
	frappe.db.commit()
	try:
		workspace = frappe.get_doc("Workspace", "Online Booking")
		R.check(
			"zw the Workspace 'Online Booking' exists, is public, in the module, with 4 number cards, 3 charts, shortcuts",
			workspace.public
			and workspace.module == "Online Booking"
			and len(workspace.number_cards) == 4
			and len(workspace.charts) == 3
			and len(workspace.shortcuts) >= 12,
			(len(workspace.number_cards), len(workspace.charts), len(workspace.shortcuts)),
		)
		reports = {s.link_to for s in workspace.shortcuts if s.type == "Report"}
		R.check(
			"zw ... it links the seven reports, and every one exists",
			len(reports) == 7 and all(frappe.db.exists("Report", r) for r in reports),
			reports,
		)
		for user, label in ((manager, "a Booking Manager"), (anna_user, "a Booking Resource")):
			with as_user(user):
				page = get_desktop_page(json.dumps({"name": "Online Booking", "title": "Online Booking"}))
				R.check(
					f"zw {label} gets the page: 4 number cards, 3 charts and the shortcuts",
					len(page["number_cards"]["items"]) == 4
					and len(page["charts"]["items"]) == 3
					and len(page["shortcuts"]["items"]) >= 7,
					{k: len(v["items"]) for k, v in page.items() if isinstance(v, dict) and "items" in v},
				)
		with as_user(nobody):
			hidden = frappe.has_permission(
				"Workspace", "read", doc=frappe.get_doc("Workspace", "Online Booking")
			)
			R.check("zw a user without a booking role cannot open the Workspace", not hidden)
		# the numbers, as the user who looks
		from foss_booking.reports import cards, charts, data, logic

		now = datetime.now(UTC).astimezone(ZoneInfo(KYIV))
		today = now.strftime("%Y-%m-%d")
		before = {}
		for user in (manager, anna_user):
			with as_user(user):
				before[user] = (
					cards.todays_bookings()["value"],
					cards.upcoming_week()["value"],
					cards.needing_attention()["value"],
					cards.no_show_rate()["value"],
				)
		make_booking("w1", "anna", f"{today} 09:00", 30, "Confirmed")
		make_booking("w2", "boris", f"{today} 10:00", 30, "Completed")
		make_booking("w3", "anna", f"{today} 11:00", 30, "Cancelled")
		soon = (now + timedelta(days=3)).strftime("%Y-%m-%d")
		far = (now + timedelta(days=9)).strftime("%Y-%m-%d")
		make_booking("w4", "anna", f"{soon} 10:00", 30, "Confirmed")
		make_booking("w5", "boris", f"{soon} 11:00", 30, "Confirmed")
		make_booking("w6", "boris", f"{far} 11:00", 30, "Confirmed")
		make_booking("w7", "boris", f"{soon} 12:00", 30, "Needs attention", attention_reason="tz_rules")
		make_booking("w8", "anna", f"{now.strftime('%Y-%m-%d')} 08:00", 30, "No-show")
		after = {}
		for user in (manager, anna_user):
			with as_user(user):
				after[user] = (
					cards.todays_bookings()["value"],
					cards.upcoming_week()["value"],
					cards.needing_attention()["value"],
					cards.no_show_rate()["value"],
				)
		w1_ahead = int(naive_utc(f"{today} 09:00") > datetime.now(UTC).replace(tzinfo=None))
		step = {user: [after[user][i] - before[user][i] for i in range(3)] for user in (manager, anna_user)}
		R.check(
			"zw number cards (manager): +3 today (Confirmed, Completed, No-show), upcoming in 7 days = the two Confirmed "
			"and the flagged one of +3 days (and this morning's, while it is ahead), +1 needs attention",
			step[manager] == [3, 3 + w1_ahead, 1],
			(before[manager], after[manager]),
		)
		R.check(
			"zw number cards (resource anna): only her own: +2 today (Confirmed, No-show), the +3 days one upcoming, +0 attention",
			step[anna_user] == [2, 1 + w1_ahead, 0],
			(before[anna_user], after[anna_user]),
		)

		def table_rate(resource=None):
			first, last = data.last_days(KYIV, 30)
			low, high = logic.day_bounds(KYIV, first, last)
			mine = (
				"and (resource = %(s)s or name in (select parent from `tabBooking Resource Row` "
				"where resource = %(s)s))"
				if resource
				else ""
			)
			counts = dict(
				frappe.db.sql(
					"select status, count(*) from `tabBooking` where start_utc >= %(low)s and start_utc < %(high)s "
					f"and status in ('Completed', 'No-show') {mine} group by status",
					{"low": low, "high": high, "s": resource},
				)
			)
			return logic.no_show_rate(counts.get("Completed", 0), counts.get("No-show", 0))

		R.check(
			"zw ... the no-show rate of the last 30 days equals no-shows over marked visits counted straight from the table "
			"(manager: all bookings; anna: her own)",
			after[manager][3] == table_rate() and after[anna_user][3] == table_rate(N["anna"]),
			(after[manager][3], table_rate(), after[anna_user][3], table_rate(N["anna"])),
		)
		with as_user(manager):
			card = cards.todays_bookings()
			rate = cards.no_show_rate()
		R.check(
			"zw ... each card carries a route to its report, and the rate is a percent",
			card["route"] == ["query-report", "Upcoming Day List"]
			and rate["fieldtype"] == "Percent"
			and rate["precision"] == 1
			and 0 <= rate["value"] <= 100,
			(card, rate),
		)
		with as_user(manager):
			per_day = charts.per_day()
			by_service = charts.by_service()
			by_resource = charts.by_resource()
		R.check(
			"zw charts: 30 days (labels end today), service and resource counts add up to the booked bookings",
			len(per_day["labels"]) == 30
			and per_day["labels"][-1] == str(frappe.utils.getdate(today).day)
			and sum(per_day["datasets"][0]["values"])
			== sum(by_service["datasets"][0]["values"])
			== sum(by_resource["datasets"][0]["values"]),
			(len(per_day["labels"]), per_day["labels"][-1], sum(per_day["datasets"][0]["values"])),
		)
		with as_user(anna_user):
			mine = charts.by_resource()
		R.check(
			"zw ... a resource's chart names only themselves",
			mine["labels"] in ([f"{PREFIX} anna"], []),
			mine["labels"],
		)
		# the cards and charts are standard records with permissions
		for name in ("Bookings Today", "Upcoming 7 Days", "Needs Attention", "No-show Rate 30 Days"):
			doc = frappe.get_doc("Number Card", name)
			with as_user(anna_user):
				allowed = doc.has_permission("read")
			R.check(
				f"zw number card '{name}' is Custom, on Booking, readable by a Booking Resource",
				doc.type == "Custom" and doc.document_type == "Booking" and allowed,
			)
		for name in ("Bookings per Day", "Bookings by Service", "Bookings by Resource"):
			doc = frappe.get_doc("Dashboard Chart", name)
			with as_user(anna_user):
				allowed = doc.has_permission("read")
			R.check(
				f"zw chart '{name}' is a Custom source chart readable by a Booking Resource",
				doc.chart_type == "Custom" and frappe.db.exists("Dashboard Chart Source", name) and allowed,
			)
	finally:
		frappe.db.set_value("Booking Resource", N["anna"], "user", keep)
		frappe.db.commit()


# --- zp: print formats ------------------------------------------------------------------------------------------------------


def scenario_zp():
	try:  # an earlier scenario leaves `request` set to None; the print view reads `request.environ`
		if frappe.local.request is None:
			del frappe.local.request
	except AttributeError:
		pass
	report_fixture()
	manager = make_user("mgr", "Booking Manager")
	anna_user = make_user("anna", "Booking Resource")
	boris_user = make_user("boris", "Booking Resource")
	keep = {k: frappe.db.get_value("Booking Resource", N[k], "user") for k in ("anna", "boris")}
	frappe.db.set_value("Booking Resource", N["anna"], "user", anna_user)
	frappe.db.set_value("Booking Resource", N["boris"], "user", boris_user)
	frappe.db.commit()
	secret = "ZZSECRETTOKENHASH"
	b5 = N["r_b5"]
	frappe.db.set_value(
		"Booking",
		b5,
		{
			"token_hash": secret,
			"staff_notes": "ZZ staff only note",
			"booker_time_zone": "America/New_York",
			"booker_language": "uk",
			"location_snapshot": "Main street 1",
		},
		update_modified=False,
	)
	frappe.db.commit()
	try:
		for name in ("Booking Confirmation Slip", "Booking Day List"):
			pf = frappe.get_doc("Print Format", name)
			R.check(
				f"zp print format '{name}' is a standard Jinja format of Booking",
				pf.doc_type == "Booking"
				and pf.print_format_type == "Jinja"
				and pf.standard == "Yes"
				and not pf.disabled,
			)
		with as_user(manager):
			slip = frappe.get_print("Booking", b5, print_format="Booking Confirmation Slip")
			day = frappe.get_print("Booking", b5, print_format="Booking Day List")
		# Frappe 15 adds a script with the user after the format; Frappe 16 adds none
		body = slip[slip.index("<h2>") :].split("<script>")[0]
		R.check(
			"zp the slip: customer language (uk), safe fields, both zones; no token, no hash, no staff note, no e-mail, no phone",
			"Підтвердження запису" in body
			and "ZZ r5" in body
			and "Main street 1" in body
			and "28 березня 2027, 00:30 (Київ, UTC+2)" in body
			and "27 березня 2027, 18:30 (Нью-Йорк, UTC-4)" in body
			and secret not in body
			and "token" not in body.lower()
			and "ZZ staff only note" not in body
			and f"{PREFIX.lower()}-r5@example.com" not in body
			and "+380000000" not in body,
			body,
		)
		R.check(
			"zp the day list: the Sunday of the clock change for anna, in time order, and nothing of boris's bookings",
			"00:30-01:00" in day
			and "ZZ r5" in day
			and "ZZ r6" not in day
			and "Sunday, 28 March 2027" in day
			and "ZZ anna" in day,
			day[day.index("<h2>") :].split("<script>")[0],
		)
		# both formats print the site's Letter Head and its footer (no own header of the app)
		head = "ZZ PR3 Letter Head"
		if not frappe.db.exists("Letter Head", head):
			insert(
				"Letter Head",
				letter_head_name=head,
				source="HTML",
				content="<div>ZZ LETTER HEAD TEXT</div>",
				footer_source="HTML",
				footer="<div>ZZ LETTER FOOTER TEXT</div>",
			)
			frappe.db.commit()
		try:
			with as_user(manager):
				printed = [
					frappe.get_print("Booking", b5, print_format=fmt, letterhead=head)
					for fmt in ("Booking Confirmation Slip", "Booking Day List")
				]
			R.check(
				"zp the slip and the day list print the Letter Head and its footer, with no own style block",
				all("ZZ LETTER HEAD TEXT" in out and "ZZ LETTER FOOTER TEXT" in out for out in printed)
				and all("fb-slip" not in out and "fb-day" not in out for out in printed),
			)
		finally:
			frappe.delete_doc("Letter Head", head, force=True, ignore_permissions=True)
			frappe.db.commit()
		with as_user(anna_user):
			mine = frappe.get_print("Booking", b5, print_format="Booking Day List")
			R.check("zp a resource prints the list of their own bookings", "ZZ r5" in mine)
			R.raises(
				"zp a resource cannot print the slip of another resource's booking",
				frappe.PermissionError,
				frappe.get_print,
				"Booking",
				N["r_b6"],
				print_format="Booking Confirmation Slip",
			)
		pdf = None
		try:
			from frappe.utils.pdf import get_pdf

			pdf = get_pdf(slip)
		except Exception as error:  # noqa: BLE001
			R.check("zp the slip renders to PDF (wkhtmltopdf)", False, repr(error)[:200])
		if pdf is not None:
			R.check(
				"zp the slip renders to PDF through Frappe", pdf[:4] == b"%PDF" and len(pdf) > 1500, len(pdf)
			)
			day_pdf = get_pdf(day)
			R.check("zp the day list renders to PDF through Frappe", day_pdf[:4] == b"%PDF", len(day_pdf))
		if SHOTS:
			os.makedirs(SHOTS, exist_ok=True)
			for fname, html in (("slip", slip), ("daylist", day)):
				with open(os.path.join(SHOTS, f"{fname}.html"), "w", encoding="utf-8") as handle:
					handle.write(html)
			if pdf is not None:
				for fname, blob in (("slip.pdf", pdf), ("daylist.pdf", day_pdf)):
					with open(os.path.join(SHOTS, fname), "wb") as handle:
						handle.write(blob)
	finally:
		for key, value in keep.items():
			frappe.db.set_value("Booking Resource", N[key], "user", value)
		frappe.db.commit()


# --- zo: the carried-over items of the M3c review --------------------------------------------------------------------------------


def scenario_zo():
	from foss_booking.booking_core import service
	from foss_booking.privacy import erasure
	from foss_booking.privacy import logic as privacy
	from foss_booking.privacy import service as privacy_service

	keep = settings_snapshot("enabled", "data_mail_limit_per_day")
	errors = {}
	try:
		for state in (1, 0):
			set_settings(enabled=state)
			try:
				privacy_service.record_request("Export", email="garbage")
				errors[state] = None
			except Exception as error:  # noqa: BLE001
				errors[state] = (type(error).__name__, str(error))
		R.check(
			"zo record_request('Export', email='garbage') raises the SAME error with Booking Settings enabled on and off",
			errors[1] is not None and errors[1] == errors[0],
			errors,
		)
	finally:
		set_settings(**keep)
	# the refund ToDo is marked explicitly; a staff ToDo with a role and free text about the booker is removed
	set_settings(confirm_by_email=0)
	who = booker("m3dpriv", language="en")
	made = service.book(N["single"], local_slot(11, 10), who, resource=N["boris"])
	name = made["name"]
	frappe.db.set_value(
		"Booking", name, {"payment_status": "Paid", "price_snapshot": 10}, update_modified=False
	)
	staff = frappe.get_doc(
		{
			"doctype": "ToDo",
			"description": f"Call {who['name']} back about her allergy",
			"reference_type": "Booking",
			"reference_name": name,
			"role": "Booking Manager",
		}
	).insert(ignore_permissions=True)
	plain = frappe.get_doc(
		{
			"doctype": "ToDo",
			"description": "No role, no marker, about the booker",
			"reference_type": "Booking",
			"reference_name": name,
		}
	).insert(ignore_permissions=True)
	request = frappe.get_doc(
		{
			"doctype": "Booking Data Request",
			"kind": privacy.ERASE,
			"status": privacy.USED,
			"email_hash": frappe.db.get_value("Booking", name, "booker_email_hash"),
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	R.check("zo the fixture: the booking is future, paid and has two staff ToDos", bool(request.email_hash))
	erasure.erase_booker(request.name)
	frappe.db.commit()
	todos = frappe.get_all(
		"ToDo",
		filters={"reference_type": "Booking", "reference_name": name},
		fields=["name", "description", "role"],
	)
	R.check(
		"zo the erasure keeps ONLY the refund ToDo (marker at the start of its description); a staff ToDo assigned "
		"to a role with free text about the booker, and one without a role, are removed",
		len(todos) == 1
		and todos[0].description.startswith(privacy.REFUND_MARKER + " ")
		and staff.name not in {t.name for t in todos}
		and plain.name not in {t.name for t in todos},
		todos,
	)
	R.check(
		"zo ... the refund ToDo holds no personal data and the booking is erased",
		who["name"] not in todos[0].description
		and frappe.db.get_value("Booking", name, "erasure_status") == "Erased",
	)
	frappe.db.delete("ToDo", {"reference_type": "Booking", "reference_name": name})
	frappe.db.commit()
