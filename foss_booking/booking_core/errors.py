"""Errors of the booking core. Every message is a `MSG_*` template (a translatable source string, see `rules.py`)."""

from foss_booking.rules import RuleError

MSG_SLOT_TAKEN = "This time is no longer available. Please choose another time."
MSG_BUSY = "The booking system is busy. Please try again in a moment."
MSG_HOLD_ENDED = "This time was taken or the hold ended. Please choose another time."
MSG_TRANSITION = "A booking that is {current} cannot become {target}."
MSG_EMAIL = "Enter a valid e-mail address."
MSG_NAME = "Enter your name."
MSG_EMAIL_DAY_LIMIT = "Too many bookings were made with this e-mail address today."
MSG_RENTAL_BUSY = "This machine has too many open requests at the moment. Please try again later."
MSG_EMAIL_OPEN_LIMIT = "This e-mail address already has the largest number of open bookings."
MSG_QUESTION_REQUIRED = "Please answer: {question}"
MSG_CUTOFF = "This booking can no longer be changed online. Please contact the business."
MSG_NOT_CHANGEABLE = "A booking that is {current} cannot be rescheduled."
MSG_NOT_STARTED = "A booking can be marked as done only after it has started."
MSG_NOT_BOOKABLE = "This service is not available for booking."
MSG_NO_APPROVAL = "This booking is not waiting for approval."
MSG_DECISION_EXPIRED = "This request has expired: the time to decide on it is over."
MSG_NOT_PERMITTED = "You may act only on bookings of your own."
MSG_NO_SPECIALIST = "Choose a specialist."
MSG_NO_ZONE = "Choose the business time zone first."
MSG_PHONE = "Enter a valid phone number."
MSG_TIME = "Enter a valid date and time."
MSG_ANSWERS = "The answers are not valid."
MSG_NO_EVENT = "This service does not exist."
MSG_CORE_ONLY = (
	"A booking is changed with the buttons Approve, Reschedule booking, Cancel booking, Mark as completed and Mark as no-show; "
	"its status, time, specialist and seat cannot be edited."
)
MSG_DELETE = "Only a cancelled or completed booking can be deleted."
MSG_VIA_CORE = "Create a booking with the New booking button of the booking list."


class BookingError(RuleError):
	"""A refused booking operation. `http_status` is the answer the public routes give (M4)."""

	http_status = 400


class SlotTaken(BookingError):
	"""The wanted time is not free (a clash on the cell table, or the engine does not offer it): HTTP 409."""

	http_status = 409

	def __init__(self, template=MSG_SLOT_TAKEN, **params):
		super().__init__(template, **params)


class HoldEnded(SlotTaken):
	"""A confirmation came after the hold ended and the time is gone: HTTP 409, the booker chooses again."""

	def __init__(self):
		super().__init__(MSG_HOLD_ENDED)


class Busy(BookingError):
	"""A lock wait timeout, or a second deadlock: HTTP 503, the caller may try again."""

	http_status = 503

	def __init__(self):
		super().__init__(MSG_BUSY)


class Deadlock(Exception):
	"""Internal: the database chose this transaction as a deadlock victim. The caller retries once, then `Busy`."""


class NotAllowed(BookingError):
	"""The actor may not do this (or not any more): HTTP 403."""

	http_status = 403
