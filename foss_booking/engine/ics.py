"""A small RFC 5545 writer and parser for booking invitations. Standard library only, no Frappe.

The writer emits one VEVENT in a VCALENDAR: CRLF line ends, lines folded at 75 octets (UTF-8, never inside a
character), UTC times (`...Z`, no VTIMEZONE), escaped text, one ATTENDEE per participant; the organizer is the
business. `METHOD:CANCEL` writes `STATUS:CANCELLED`. The parser reads what the writer writes (round-trip tests).
"""

from dataclasses import dataclass
from datetime import datetime, timezone

CRLF = "\r\n"
_UTC_FORMAT = "%Y%m%dT%H%M%SZ"
METHODS = ("REQUEST", "CANCEL")
PARTSTATS = ("NEEDS-ACTION", "ACCEPTED", "DECLINED", "TENTATIVE")


@dataclass(frozen=True)
class Attendee:
	"""A participant. `partstat`: NEEDS-ACTION (booker copy) or ACCEPTED (specialist copy)."""

	email: str
	name: str = ""
	partstat: str = "NEEDS-ACTION"
	rsvp: bool = True


@dataclass(frozen=True)
class IcsEvent:
	"""A booking invitation. `start`, `end`, `stamp` are aware datetimes (written in UTC); `sequence` starts at 0 and
	grows by one on every change and on cancellation; `uid` never changes for a booking."""

	uid: str
	sequence: int
	method: str
	start: datetime
	end: datetime
	stamp: datetime
	summary: str
	organizer_email: str
	organizer_name: str = ""
	location: str = ""
	description: str = ""
	attendees: tuple = ()
	tentative: bool = False  # STATUS:TENTATIVE (a booking that waits for the owner); ignored for CANCEL


def escape_text(value):
	"""Escape a TEXT value: backslash, semicolon, comma, and line breaks (as `\\n`)."""
	value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
	return value.replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")


def unescape_text(value):
	"""Reverse `escape_text`."""
	out, i = [], 0
	while i < len(value):
		ch = value[i]
		if ch == "\\" and i + 1 < len(value):
			i += 1
			out.append("\n" if value[i] in "nN" else value[i])
		else:
			out.append(ch)
		i += 1
	return "".join(out)


def _quote_param(value):
	value = value.replace('"', "'").replace("\r", " ").replace("\n", " ")
	return f'"{value}"' if any(c in value for c in ",;:") else value


def fold_line(line):
	"""Fold a content line so that no physical line exceeds 75 octets (UTF-8); continuations start with a space."""
	parts, current, size, limit = [], [], 0, 75
	for ch in line:
		width = len(ch.encode("utf-8"))
		if size + width > limit:
			parts.append("".join(current))
			current, size, limit = [], 1, 75  # the leading space of a continuation counts
		current.append(ch)
		size += width
	parts.append("".join(current))
	return (CRLF + " ").join(parts)


def _utc(value):
	if value.tzinfo is None or value.utcoffset() is None:
		raise ValueError("ICS times must be timezone-aware")
	return value.astimezone(timezone.utc).strftime(_UTC_FORMAT)


def _raw(value, label):
	"""Return a value that is written without escaping (an e-mail address); no control character or whitespace."""
	if not value or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
		raise ValueError(f"{label} must be non-empty and contain no whitespace or control character")
	return value


def write_ics(event):
	"""Return the RFC 5545 text of the invitation (CRLF line ends, ends with a final CRLF).

	Raises `ValueError` for an unknown method or part status, `end <= start`, a negative sequence, or an e-mail
	address that is empty or holds whitespace or control characters (header injection)."""
	if event.method not in METHODS:
		raise ValueError(f"unknown method: {event.method!r}")
	if event.sequence < 0:
		raise ValueError("sequence must not be negative")
	if _utc(event.end) <= _utc(event.start):
		raise ValueError("end must be after start")
	_raw(event.organizer_email, "organizer_email")
	for person in event.attendees:
		_raw(person.email, "attendee email")
		if person.partstat not in PARTSTATS:
			raise ValueError(f"unknown partstat: {person.partstat!r}")
	org = f"ORGANIZER;CN={_quote_param(event.organizer_name)}" if event.organizer_name else "ORGANIZER"
	lines = [
		"BEGIN:VCALENDAR",
		"VERSION:2.0",
		"PRODID:-//FOSS//foss_booking//EN",
		"CALSCALE:GREGORIAN",
		f"METHOD:{event.method}",
		"BEGIN:VEVENT",
		f"UID:{escape_text(event.uid)}",
		f"SEQUENCE:{int(event.sequence)}",
		f"DTSTAMP:{_utc(event.stamp)}",
		f"DTSTART:{_utc(event.start)}",
		f"DTEND:{_utc(event.end)}",
		f"SUMMARY:{escape_text(event.summary)}",
	]
	if event.location:
		lines.append(f"LOCATION:{escape_text(event.location)}")
	if event.description:
		lines.append(f"DESCRIPTION:{escape_text(event.description)}")
	lines.append(f"{org}:mailto:{event.organizer_email}")
	for person in event.attendees:
		cn = f"CN={_quote_param(person.name)};" if person.name else ""
		rsvp = "TRUE" if person.rsvp else "FALSE"
		lines.append(f"ATTENDEE;{cn}PARTSTAT={person.partstat};RSVP={rsvp}:mailto:{person.email}")
	status = "CANCELLED" if event.method == "CANCEL" else "TENTATIVE" if event.tentative else "CONFIRMED"
	lines.append(f"STATUS:{status}")
	lines += ["END:VEVENT", "END:VCALENDAR"]
	return "".join(fold_line(line) + CRLF for line in lines)


def _unfold(text):
	lines = []
	for raw in text.replace("\r\n", "\n").split("\n"):
		if raw[:1] in (" ", "\t") and lines:
			lines[-1] += raw[1:]
		elif raw:
			lines.append(raw)
	return lines


def _split(line):
	"""Split a content line into `(name, {param: value}, value)`; quoted parameter values may hold `,;:`."""
	name_end, in_quote = len(line), False
	for i, ch in enumerate(line):
		if ch == '"':
			in_quote = not in_quote
		elif ch == ":" and not in_quote:
			name_end = i
			break
	head, value = line[:name_end], line[name_end + 1 :]
	pieces, buf, in_quote = [], "", False
	for ch in head:
		if ch == '"':
			in_quote = not in_quote
		elif ch == ";" and not in_quote:
			pieces.append(buf)
			buf = ""
		else:
			buf += ch
	pieces.append(buf)
	params = dict(p.split("=", 1) for p in pieces[1:] if "=" in p)
	return pieces[0].upper(), params, value


def parse_ics(text):
	"""Parse the text produced by `write_ics` back into an `IcsEvent`. Minimal on purpose: one VEVENT, UTC times."""
	method, fields, attendees, org = "", {}, [], ("", "")
	for line in _unfold(text):
		name, params, value = _split(line)
		if name == "METHOD":
			method = value
		elif name == "ORGANIZER":
			org = (params.get("CN", ""), value.removeprefix("mailto:"))
		elif name == "ATTENDEE":
			attendees.append(
				Attendee(
					email=value.removeprefix("mailto:"),
					name=params.get("CN", ""),
					partstat=params.get("PARTSTAT", "NEEDS-ACTION"),
					rsvp=params.get("RSVP", "FALSE") == "TRUE",
				)
			)
		else:
			fields[name] = value

	def moment(key):
		return datetime.strptime(fields[key], _UTC_FORMAT).replace(tzinfo=timezone.utc)

	return IcsEvent(
		uid=unescape_text(fields["UID"]),
		sequence=int(fields["SEQUENCE"]),
		method=method,
		start=moment("DTSTART"),
		end=moment("DTEND"),
		stamp=moment("DTSTAMP"),
		summary=unescape_text(fields["SUMMARY"]),
		organizer_email=org[1],
		organizer_name=org[0],
		location=unescape_text(fields.get("LOCATION", "")),
		description=unescape_text(fields.get("DESCRIPTION", "")),
		attendees=tuple(attendees),
	)
