"""The price of a rental: whole hours, a minimum, hours x hourly rate. Pure Python (standard library), no Frappe.

`hours = ceil(elapsed minutes / 60)` (a started hour is billed), `billable = max(hours, min_hours)`,
`net = billable x rate`. The rate is the NET hourly rate; VAT is added by the invoice, never here. Money is `Decimal`
and is exact, never rounded: the currency rounding belongs to the caller (Frappe knows the currency precision)."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

MAX_RATE = Decimal(10) ** 12


class PricingError(ValueError):
	"""A rate or a duration that cannot be priced."""


@dataclass(frozen=True)
class Quote:
	"""`minutes` of real elapsed time, the `hours` they round up to, the `billable_hours` (not below the minimum),
	the hourly `rate` and the `net` total."""

	minutes: int
	hours: int
	billable_hours: int
	rate: Decimal
	net: Decimal


def hours_of(minutes):
	"""Whole hours billed for `minutes` of elapsed time: rounded up; `minutes` must be positive."""
	if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
		raise PricingError("the rental must last a positive whole number of minutes")
	return -(-minutes // 60)


def billable_hours(minutes, min_hours=1):
	"""`max(hours, min_hours)`; `min_hours` is a whole number >= 1."""
	if not isinstance(min_hours, int) or isinstance(min_hours, bool) or min_hours < 1:
		raise PricingError("the minimum hours must be a whole number of at least 1")
	return max(hours_of(minutes), min_hours)


def to_rate(value):
	"""The hourly rate as a `Decimal` (from a number or text), never negative, never from a float's binary error."""
	try:
		rate = Decimal(str(value))
	except (InvalidOperation, ValueError, TypeError) as exc:
		raise PricingError("the hourly rate is not a number") from exc
	if not rate.is_finite() or rate < 0 or rate >= MAX_RATE:
		raise PricingError("the hourly rate must be a number that is not negative and below a trillion")
	return rate


def quote(minutes, rate, min_hours=1):
	"""The `Quote` of a rental of `minutes` at the hourly `rate`."""
	rate = to_rate(rate)
	hours = hours_of(minutes)
	billable = billable_hours(minutes, min_hours)
	with localcontext() as context:  # exact: enough digits for the product, whatever the default context says
		context.prec = len(rate.as_tuple().digits) + len(str(billable)) + 2
		net = rate * billable
	return Quote(minutes, hours, billable, rate, net)
