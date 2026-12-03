# AGENTS.md

Rules for AI coding agents and humans working in this repository. The design and the milestones of the app are in
`docs/booking/plan.md` of `tasmail/erpnext-infra` (to be added with the Press row); the rules of that repository's
`AGENTS.md` apply here too.

## Scope and status

`foss_booking` ("Online Booking") is our own scheduler for Frappe and ERPNext v15, MIT licence, `required_apps = ["frappe"]`
only: ERPNext, `payments`, `wayforpay` and `frappe_guard` are optional and detected at run time. The booking
(`Booking`) is our DocType and the source of truth, stored as UTC instants; the ERPNext `Event` is a mirror.

Built: the skeleton (milestone M0): hooks, the module, `Booking Settings` with `enabled`, the roles `Booking Manager` and
`Booking Specialist`, uk and ru translation files, CI; the pure engine (milestone M1, `foss_booking/engine/`: slots, DST policy, team modes, ICS, tokens; no `frappe` import). The data model and Desk (milestone M2): all DocTypes of plan 1.2, the pure validation rules (`foss_booking/rules.py`), default e-mail texts in uk, ru and en, roles and Desk permissions, and the read-only "Preview slots" of Booking Settings (`foss_booking/preview_core.py`, `online_booking/preview.py`); there is no public route and no booking logic yet. Release 1 = milestones M0 to M5; payments (M6), Google (M7) and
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
