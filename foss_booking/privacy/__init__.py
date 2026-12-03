"""Guest data rights and retention (milestone M3c, plan 5): the export of a booker's own data, its erasure, and the
`purge_old_data` job.

Pure part (no Frappe): `logic` (one-time links, expiry, retention maths, the redaction values, the export format).
Parts that use the database: `service` (the requests, the links), `erasure` (`erase_booker`), `jobs`
(`purge_old_data`, `process_data_requests`), `api` (the whitelisted guest endpoints, POST only).
"""
