"""The pure-Python booking engine: slots, DST policy, team scheduling, ICS, tokens.

Standard library only: nothing in this package imports `frappe`. See `tz.py` for the DST policy and `slots.py` for the
slot rules.
"""

from foss_booking.engine.ics import Attendee, IcsEvent, parse_ics, write_ics
from foss_booking.engine.slots import (
	Booked,
	Rules,
	Schedule,
	Slot,
	Specialist,
	expand_windows,
	get_slots,
	pick_specialist,
)
from foss_booking.engine.tokens import IssuedToken, hash_token, issue_token, new_token, verify_token
from foss_booking.engine.tz import first_instant, load_zone, resolve_zone

__all__ = [
	"Attendee",
	"Booked",
	"IcsEvent",
	"IssuedToken",
	"Rules",
	"Schedule",
	"Slot",
	"Specialist",
	"expand_windows",
	"first_instant",
	"get_slots",
	"hash_token",
	"issue_token",
	"load_zone",
	"new_token",
	"parse_ics",
	"pick_specialist",
	"resolve_zone",
	"verify_token",
	"write_ics",
]
