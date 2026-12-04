"""The cell table and the hold protocol (plan 2.3). The ONLY module that writes `Booking Slot Cell` rows.

Lock order of every path (one global order, so no two paths wait on each other in opposite order):
1. the named lock of the booker's e-mail hash (`named_lock`, connection level; only `book`, only when a per-address
   limit is set, taken before any row lock and released in `finally`);
2. `Booking Specialist` rows in `name` order (`lock_specialists`, only `book` and only when a daily limit applies);
3. `Booking` rows in `name` order (hold protocol H2, `lock_bookings`, or the Booking being changed);
4. cells (the unique key), always inserted in (cell start, specialist, seat) order.
Step A (expire the over-due holds) is a transaction of its own that is committed before step B starts.

Every function runs inside the caller's transaction unless it says otherwise; `unit_of_work` is the transaction
wrapper (short lock wait, commit, explicit rollback, error classes). Needs a site: covered by `tests/integration`.
"""

from contextlib import contextmanager

import frappe

from foss_booking.booking_core import logic
from foss_booking.booking_core.errors import Busy, Deadlock, SlotTaken

UNIQUE_NAME = "unique_booking_cell"
CELL_COLUMNS = ("specialist", "cell_start_utc", "seat")
CELL_FIELDS = (
	"name",
	"creation",
	"modified",
	"modified_by",
	"owner",
	"docstatus",
	"idx",
	"specialist",
	"cell_start_utc",
	"seat",
	"booking",
)
LOCK_WAIT_SECONDS = 5
_STAMP = "%Y-%m-%d %H:%M:%S.%f"


# --- schema (patch / after_migrate only: `add_unique` and `add_index` COMMIT) ------------------------------------


def unique_indexes(table):
	"""`{index name: [columns in order]}` of the unique indexes of a table, read from the catalog."""
	rows = frappe.db.sql(
		"""select index_name, column_name from information_schema.statistics
		where table_schema = database() and table_name = %s and non_unique = 0
		order by index_name, seq_in_index""",
		(table,),
	)
	found = {}
	for name, column in rows:
		found.setdefault(name, []).append(column)
	return found


def ensure_cell_constraint():
	"""Create the UNIQUE (specialist, cell_start_utc, seat) key once. Safe to run again. When a unique key with these
	columns but another name exists, stop with a clear message instead of adding a second one."""
	for name, columns in unique_indexes("tabBooking Slot Cell").items():
		if set(columns) == set(CELL_COLUMNS):
			if name == UNIQUE_NAME:
				return False
			raise RuntimeError(
				f"Booking Slot Cell already has a unique key {name} on {', '.join(columns)}; "
				f"drop it or rename it to {UNIQUE_NAME} by hand"
			)
	frappe.db.add_unique("Booking Slot Cell", list(CELL_COLUMNS), constraint_name=UNIQUE_NAME)
	return True


REMINDER_UNIQUE = "unique_booking_reminder"
SCOPE_UNIQUE = "unique_schedule_scope"  # one product or item group belongs to one schedule


def ensure_schema():
	"""The unique key of the cell table, the `(status, start_utc)` index of the jobs, the `start_utc`,
	`(specialist, start_utc)` and `(event_type, start_utc)` indexes of the reports (a date range is their main
	filter), the index of the busy intervals and the unique key of the reminder log (one reminder per booking, offset
	and start); all idempotent."""
	ensure_cell_constraint()
	frappe.db.add_index("Booking", ["status", "start_utc"])
	frappe.db.add_index("Booking", ["start_utc"])
	frappe.db.add_index("Booking", ["specialist", "start_utc"])
	frappe.db.add_index("Booking", ["event_type", "start_utc"])
	frappe.db.add_index("Booking Specialist Row", ["specialist", "parent"])
	frappe.db.add_index("Booking Busy Interval", ["connection", "start_utc"])
	frappe.db.add_unique("Booking Schedule Scope", ["scope_type", "target"], constraint_name=SCOPE_UNIQUE)
	frappe.db.add_unique(
		"Booking Reminder Log", ["booking", "offset_minutes", "start_utc"], constraint_name=REMINDER_UNIQUE
	)


# --- transactions ------------------------------------------------------------------------------------------------


@contextmanager
def short_lock_wait(seconds=LOCK_WAIT_SECONDS):
	"""A short `innodb_lock_wait_timeout` for this connection, restored on EVERY exit path: the connection is reused
	by later requests of the worker."""
	previous = int(frappe.db.sql("select @@session.innodb_lock_wait_timeout")[0][0])
	frappe.db.sql(f"set session innodb_lock_wait_timeout = {int(seconds)}")
	try:
		yield
	finally:
		frappe.db.sql(f"set session innodb_lock_wait_timeout = {previous}")


@contextmanager
def unit_of_work(seconds=LOCK_WAIT_SECONDS):
	"""One short transaction: commit on success, explicit rollback on ANY failure (so nothing that was queued for the
	commit, such as a webhook or a mail, fires for a booking that does not exist). A deadlock victim becomes
	`Deadlock` (the caller retries once), a lock wait timeout becomes `Busy` (HTTP 503)."""
	with short_lock_wait(seconds):
		try:
			yield
			frappe.db.commit()
		except BaseException as exc:
			frappe.db.rollback()
			kind = logic.classify_db_error(exc)
			if kind == logic.DEADLOCK:
				raise Deadlock from exc
			if kind == logic.TIMEOUT:
				raise Busy from exc
			raise


@contextmanager
def named_lock(name, seconds=LOCK_WAIT_SECONDS):
	"""A MariaDB named lock (`GET_LOCK`, held by the connection, not by the transaction) for the whole block; `Busy`
	when it is not free in `seconds`. Always released in `finally`: the connection is reused by later requests."""
	got = frappe.db.sql("select get_lock(%s, %s)", (name, int(seconds)))[0][0]
	if not got:
		raise Busy
	try:
		yield
	finally:
		frappe.db.sql("select release_lock(%s)", (name,))


def lock_specialists(names):
	"""Lock Booking Specialist rows in `name` order, so bookings of one specialist are counted one at a time."""
	if names:
		frappe.db.sql(
			"select name from `tabBooking Specialist` where name in %(names)s order by name for update",
			{"names": tuple(sorted(set(names)))},
		)


def retry_deadlock(function, *args, **kwargs):
	"""Run `function` (one unit of work); a deadlock is retried ONCE, a second one is `Busy`."""
	for attempt in (1, 2):
		try:
			return function(*args, **kwargs)
		except Deadlock as exc:
			if attempt == 2:
				raise Busy from exc


# --- the cells ---------------------------------------------------------------------------------------------------


def insert_cells(booking, participants, start, end):
	"""Write all cells of a booking in ONE multi-row INSERT (atomic in InnoDB). A clash with another booking's cell
	is `SlotTaken`; the caller rolls back. The classification of the three kinds of error is `classify_db_error`."""
	stamp = frappe.utils.now()
	user = frappe.session.user
	values = [
		(
			logic.cell_name(specialist, cell, seat),
			stamp,
			stamp,
			user,
			user,
			0,
			0,
			specialist,
			cell.strftime(_STAMP),
			seat,
			booking,
		)
		for cell, specialist, seat in logic.cell_rows(participants, start, end)
	]
	try:
		frappe.db.bulk_insert("Booking Slot Cell", list(CELL_FIELDS), values)
	except Exception as exc:
		kind = logic.classify_db_error(exc)
		if kind == logic.DUPLICATE:
			raise SlotTaken from exc
		if kind == logic.DEADLOCK:
			raise Deadlock from exc
		if kind == logic.TIMEOUT:
			raise Busy from exc
		raise


def delete_cells(bookings):
	"""Release every cell of the bookings (all participants of a collective booking too)."""
	if bookings:
		frappe.db.sql(
			"delete from `tabBooking Slot Cell` where booking in %(names)s", {"names": tuple(bookings)}
		)


# --- holds: the lock order H1 - H3 of plan 2.3 -------------------------------------------------------------------


def expired_holds_over(specialists, start, end, now, own=None):
	"""H1, no locks: the names of hold bookings whose hold is over and whose cells lie in `[start, end)` for one of
	the specialists. Uses the unique key (specialist, cell_start_utc, seat)."""
	cells = logic.cell_starts(start, end)
	return frappe.db.sql_list(
		"""select distinct b.name from `tabBooking` b
		join `tabBooking Slot Cell` c on c.booking = b.name
		where b.status in %(holds)s and b.hold_expires_at is not null and b.hold_expires_at < %(now)s
		and c.specialist in %(specialists)s and c.cell_start_utc >= %(low)s and c.cell_start_utc <= %(high)s
		and b.name != %(own)s""",
		{
			"holds": logic.HOLDS,
			"now": now,
			"specialists": tuple(specialists),
			"low": cells[0],
			"high": cells[-1],
			"own": own or "",
		},
	)


def lock_bookings(names):
	"""H2: lock Booking rows with ONE statement in `name` order (a single global order for every path), and return
	`{name: (status, hold_expires_at)}` as they are inside the lock."""
	if not names:
		return {}
	rows = frappe.db.sql(
		"""select name, status, hold_expires_at from `tabBooking` where name in %(names)s
		order by name for update""",
		{"names": tuple(sorted(set(names)))},
	)
	return {name: (status, hold) for name, status, hold in rows}


def expire_locked(locked, now, skip=None):
	"""H3: of the locked rows, those that are STILL a hold and STILL over (re-checked inside the lock) lose their
	cells and become Expired. Returns their names."""
	expired = sorted(
		name
		for name, (status, hold) in locked.items()
		if name != skip and status in logic.HOLDS and hold is not None and hold < now
	)
	if expired:
		delete_cells(expired)
		frappe.db.sql(
			"update `tabBooking` set status = %(status)s, hold_expires_at = null, modified = %(modified)s "
			"where name in %(names)s",
			{"status": logic.EXPIRED, "modified": frappe.utils.now(), "names": tuple(expired)},
		)
	return expired


def expire_overlapping_holds(specialists, start, end, now, own=None):
	"""Step A and the first half of `activate_booking`: expire the over-due holds that lie on the range, in the
	H1 - H3 order. With `own` (the caller's Booking) that row is locked too, in the same `name` order, and its locked
	`(status, hold_expires_at)` is returned. Returns `(expired names, own's locked row or None)`."""
	names = expired_holds_over(specialists, start, end, now, own)
	locked = lock_bookings([*names, own] if own else names)
	return expire_locked(locked, now, skip=own), locked.get(own)
