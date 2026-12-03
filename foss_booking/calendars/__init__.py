"""Calendar sync without OAuth (milestone M3c, plan 3): the busy times of a specialist come from the secret iCal
feed address of the specialist's own calendar.

Pure parts (no Frappe): `netguard` (address classification and URL rules), `fetch` (the SSRF-safe fetcher with an
injectable network layer), `busy` (the iCal busy-time reader), `schedule` (cache time, backoff, jitter), `provider`
(the provider interface). Parts that use the database: `connections` (refresh, test, the pre-booking re-check),
`ics_feed` (the provider), `jobs` (`refresh_calendars`), `actions` (the Desk "Test connection" button).
"""
