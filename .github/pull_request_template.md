## Scope

## Verification

- [ ] Unit tier: `pytest --cov` (Python 3.10 and 3.12), `ruff format --check`, `ruff check`
- [ ] If `booking_core`, the Booking or Booking Slot Cell DocTypes or `hooks.py` changed: integration tier run on the exact head (`tests/integration/run_all.py`), SHA and result in a PR comment
