# AGENTS.md

Rules for AI coding agents and humans working in this repository. The design and the milestones of the app are in
`docs/booking/plan.md` of `tasmail/erpnext-infra` (to be added with the Press row); the rules of that repository's
`AGENTS.md` apply here too.

## Scope and status

`foss_booking` ("Online Booking") is our own scheduler for Frappe and ERPNext v15, MIT licence, `required_apps = ["frappe"]`
only: ERPNext, `payments`, `wayforpay` and `frappe_guard` are optional and detected at run time. The booking
(`Booking`) is our DocType and the source of truth, stored as UTC instants; the ERPNext `Event` is a mirror.

Built: the skeleton (milestone M0): hooks, the module, `Booking Settings` with `enabled`, the roles `Booking Manager` and
`Booking Specialist`, uk and ru translation files, CI; the pure engine (milestone M1, `foss_booking/engine/`: slots, DST policy, team modes, ICS, tokens; no `frappe` import). The data model and Desk (milestone M2): all DocTypes of plan 1.2, the pure validation rules (`foss_booking/rules.py`), default e-mail texts in uk, ru and en, roles and Desk permissions, and the read-only "Preview slots" of Booking Settings (`foss_booking/preview_core.py`, `online_booking/preview.py`). The booking core (milestone M3a, `foss_booking/booking_core/`): the cell table with its UNIQUE key (`unique_booking_cell`, made by `after_install` and `after_migrate`), `get_free_slots`, `book` (single, round robin, collective, seats), holds and `activate_booking`, cancel, reschedule, manual approval, the `expire_holds` job, tokens, the ERPNext link (Lead, customer, one `Event` mirror) and the webhook payload helper, and the Desk actions (staff "New booking", Specialist actions). `booking_core/cells.py` is the ONLY module that writes `Booking Slot Cell`. The e-mails (milestone M3b, `foss_booking/notify/`): `content` (pure: kinds, language fallback, texts through `render_text` only, links, the ICS of each kind, reminder window, rate limit, purge cutoff), `send` (`send_for(booking, kind)` and the hooks the booking core calls after its commit; queued through Frappe's mail queue with `now=False`, the calendar file attached as `invite.ics`), the jobs `send_reminders` (every ten minutes, one `Booking Reminder Log` row per booking, offset and start) and `purge_mail_bodies` (daily). The calendar feed and the data rights (milestone M3c): `foss_booking/calendars/` (pure: `netguard` address rules, `fetch` the SSRF-safe fetcher with an injectable network layer, `busy` the iCal busy-time reader with RRULE expansion, `schedule` cache, backoff and jitter, `provider` the interface; with the database: `connections` refresh, test and the pre-booking re-check that `service.book` calls, `ics_feed`, the job `refresh_calendars`, the Desk button "Test connection"); `foss_booking/privacy/` (pure `logic`; `service` the guest requests and one-time links, `erasure` `erase_booker`, `jobs` `purge_old_data` and `process_data_requests`, `api` the whitelisted POST-only guest endpoints `request_my_data`, `download_my_data`, `request_erasure`, `confirm_erasure`); `booking_core/tzrecheck.py` the daily `recheck_future_bookings`. The feed address is a secret (a Password field) and there is no setting that allows `http`, a private address or a certificate that is not trusted. No public route, no webhook sending and no Google or Microsoft connection exist yet.

Design, e-mails, reports (milestone M3d). `foss_booking/design/tokens.py` (pure) is the ONE set of design tokens (colours with light and dark values, radius, spacing, system font stacks, no external font; WCAG AA contrast helpers; `apply_brand` takes the owner's brand colour and logo from Booking Settings and darkens or lightens the colour until every text pair keeps AA; `css_variables` is the output for the public pages of M4; `email_palette` the inline values of the mails); it does not depend on `website_kit`. `foss_booking/notify/layout.py` (pure) is the ONE responsive HTML layout of every text kind (header with logo or business name, headline, the rendered text, booking summary in the booker's and the business zone, buttons, policy line, footer, preheader, dark-mode block, plain-text alternative made from the same parts in the same order); `content.build_mail` is its entry point (`to_html` stays the escape-and-link-own-addresses helper); `layout_texts` holds the fixed words in uk, ru and en; `sample` makes the sample booking of the "Preview e-mail" button. `notify/send._queue` uses a `QueueBuilder` subclass (`DesignedBuilder`) because `frappe.sendmail` wraps every message in its own container and derives the text part from the HTML; it reads private attributes of Frappe's builder (checked on Frappe 15.123), so the integration scenarios `zm` and `r` must pass before any Frappe upgrade. The report columns that hold free text go through `reports.logic.csv_safe` (CSV injection is closed here, not by the Frappe patch level). The footer of the mails is three fields (`footer_text_uk`, `footer_text_ru`, `footer_text_en`) with the default language as the fallback; the logo must be PNG, JPG, GIF or WEBP (no SVG) and at most 1 MB. Reports: `foss_booking/reports/` (`logic` pure: periods, counts, rates, lead time, available and booked minutes; `data` the permission-aware indexed query; `cards`, `charts`, `printing`) and the seven script reports, the Workspace "Online Booking", its number cards and charts and the two print formats under `foss_booking/online_booking/`. A Booking Specialist sees only own rows (main or participant), a Booking Manager all; dates are in the business zone; a collective booking is counted once in lists and counts and for every participant in the load. Indexes for the reports are made by `after_migrate` (`ensure_schema`). The refund ToDo of the erasure carries the reserved description prefix `[foss_booking:refund]`; the erasure removes every other ToDo of a booking.

Operational notes of M3c. The feed fetcher never uses a proxy: `HTTP_PROXY` and `HTTPS_PROXY` of the environment are ignored on purpose (a proxy would connect to an address the fetcher did not check). The per-IP limit of the guest endpoints uses Frappe's `frappe.local.request_ip`, which comes from `X-Forwarded-For`: the reverse proxy in front of the site MUST overwrite that header with the real client address (not append to what the client sent), or the limit can be dodged. `Booking.notes` is the booker's own note (exported to the booker, erased, editable by managers only); `Booking.staff_notes` is the staff's internal note (editable by a Booking Specialist, never exported, erased). Notes written before `staff_notes` existed stay in `notes`: a staff remark and a booker's note typed there cannot be told apart, so the export of an old booking may include a staff remark.  Release 1 = milestones M0 to M5; payments (M6), Google (M7) and
Microsoft (M8) are later releases and need their own word. Nothing may be public while `Booking Settings.enabled` is off.

## How work is done

Every task, however small, goes through: analysis, grilling of open decisions, a written plan, an independent plan review, a
branch, a pull request reviewed on its exact head by an independent reviewer (a PR comment naming the head SHA), a green CI,
merge of that head only, and a deploy only on the owner's explicit command. Each change has tests and one real run.

## Code rules

- Tabs, line length 110 (`ruff format`, `ruff check`), Python 3.10 and up. Comments and strings in code are English.
- Every customer-visible string is a translatable string with an entry in `foss_booking/translations/uk.csv` and `foss_booking/translations/ru.csv`
  (a test checks the coverage). Customer texts carry no technical details.
- No time estimates in any document. No AI attribution or session links anywhere.
- Never override core DocTypes or whitelisted methods; never store local wall-clock time without its zone (see the plan,
  section 2.2); no secret in logs.
- Unit tests of pure logic run without Frappe (the stub in `tests/conftest.py`); integration checks run on a site of the dev
  bench of `tasmail/erpnext-infra`.

## Tests

- Unit tier (`pytest`, no Frappe, no site): `pytest --cov` (coverage must be at least 90 percent). The modules of the booking core and of the e-mails that need a
  database (`actions`, `cells`, `erp`, `jobs`, `loader`, `service`, `tzrecheck`, `notify/send`, `notify/reminders`, `notify/purge`, `calendars/connections`, `calendars/ics_feed`, `calendars/jobs`, `calendars/actions`, `reports/data`, `reports/cards`, `reports/charts`, `reports/printing`, the report modules, `privacy/service`, `privacy/erasure`, `privacy/jobs`, `privacy/api`) are left out of this measure (`[tool.coverage.run] omit`) because
  the integration tier covers them; the pure parts (`errors`, `logic`, `payload`) are measured.
- Integration tier (`tests/integration/`, a real MariaDB, NOT run by the pytest CI): install the app on a throw-away site of a dev
  bench (copy the app to `apps/foss_booking`, `pip install -e apps/foss_booking --no-deps`, add it to `sites/apps.txt`,
  `bench --site <site> install-app foss_booking`; the site needs ERPNext for the `Event`/Lead scenarios), then run from the `sites`
  folder of the bench:

  ```
  cd <bench>/sites && ../env/bin/python ../apps/foss_booking/tests/integration/run_all.py <site> [--only a,b,c] [--rounds N]
  ```

  It builds its own fixtures (everything is named `ZZ ...`), runs the scenarios (concurrent processes, injected errors,
  real lock waits, holds, reschedule, seats, the ERPNext link, DST days, Specialist actions, the job) and removes what it made.
  The feed scenarios (`w`, `x`) start a local HTTPS server with a throw-away CA (the `openssl` command is needed); no packet leaves the container and mail only reaches the Email Queue.
  Exit code 1 means a failed check. Never run it on a site with real data: it takes the settings of Booking Settings.

## Verification of a change to the booking core

Every pull request that touches `foss_booking/booking_core/`, `foss_booking/notify/`, `foss_booking/reports/`, `foss_booking/calendars/`, `foss_booking/privacy/`, the `Booking`, `Booking Slot Cell` or `Booking Reminder Log` DocTypes, or `hooks.py` must have the
integration tier (`tests/integration/run_all.py`) run on its EXACT head, with all checks passing, and a PR comment that names the head SHA and
the result (checks passed and failed). Run it on a dev bench as above, or start the manual workflow `integration` (`workflow_dispatch`,
`.github/workflows/integration.yml`) on that head; it is not a required check. A new commit makes the earlier result stale.

The booking core's lock order is written in the docstring of `booking_core/cells.py`; a change that takes a lock must keep it.
