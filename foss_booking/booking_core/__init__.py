"""The booking core (milestone M3a): the only code that writes `Booking Slot Cell` rows (plan 2.3).

Pure parts (no Frappe): `errors`, `logic`, `payload`. Parts that use the database: `cells` (the cell table, locks,
holds), `loader` (engine input from the database), `service` (book, activate, cancel, reschedule, ...), `erp` (the
ERPNext link), `actions` (whitelisted Desk actions), `jobs` (scheduler). The database parts are covered by the
integration scripts in `tests/integration`, the pure parts by the unit tests.
"""
