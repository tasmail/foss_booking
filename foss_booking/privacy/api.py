"""The guest endpoints of the data rights (plan 5, 6): POST only, open to guests, rate limited per IP by Frappe's
limiter and per address by the counters of `service.record_request`. GET is refused by the whitelist, so no link in a
mail can change anything by being fetched (a mail scanner, a link preview).

`email` OR (`public_id` and `token`, from the manage page of a booking) names the booker; the answer is the same
neutral text for a known and an unknown address. `lang` (uk, ru, en) picks the language of the texts.
"""

import frappe
from frappe.rate_limiter import rate_limit

from foss_booking.privacy import logic, service

REQUESTS_PER_HOUR = 10  # per IP, all four endpoints each
HOUR = 3600


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=REQUESTS_PER_HOUR, seconds=HOUR)
def request_my_data(email=None, public_id=None, token=None, lang=None):
	"""Ask for the export of the data kept about an address; the link is mailed if bookings exist."""
	return service.record_request(logic.EXPORT, email, public_id, token, lang)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=REQUESTS_PER_HOUR, seconds=HOUR)
def request_erasure(email=None, public_id=None, token=None, lang=None):
	"""Ask for the erasure of the data kept about an address; the confirmation link is mailed if bookings exist."""
	return service.record_request(logic.ERASE, email, public_id, token, lang)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=REQUESTS_PER_HOUR * 2, seconds=HOUR)
def download_my_data(nonce=None, lang=None):
	"""Use the one-time export link: returns the JSON export of the address the link was mailed to."""
	return service.download(nonce, lang)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=REQUESTS_PER_HOUR * 2, seconds=HOUR)
def confirm_erasure(nonce=None, lang=None):
	"""Use the one-time erasure link: the erasure of the address's data is queued."""
	return service.confirm_erasure(nonce, lang)
