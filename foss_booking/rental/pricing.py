"""The price of a rental: whole hours, a minimum, hours x hourly rate. Pure Python (standard library), no Frappe.

`hours = ceil(elapsed minutes / 60)` (a started hour is billed), `billable = max(hours, min_hours)`,
`net = billable x rate`. The rate is the NET hourly rate; VAT is added by the invoice, never here. Money is `Decimal`
and is exact, never rounded: the currency rounding belongs to the caller (Frappe knows the currency precision).

Price tiers (FB-5): an Item may also have a price per day, week and month. `tier_quote` prices the billable hours as
the cheapest combination of whole units counted from the start (months of 30 days, weeks of 7 days, days of 24 hours,
hours); the line of a cart or order keeps the billable hours as its quantity and takes `effective_rate` as its rate."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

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


HOUR = "Hour"


def hourly_rate(rate, price_uom, stock_uom, conversions=None):
	"""The hourly rate of an Item Price. `rate` is per `price_uom` (the Item Price's own UOM, else the Item's
	`stock_uom`); `conversions` is `{uom: stock units in one uom}` (the Item's UOM table). A price in Hour is used as it
	is; a price in another UOM is converted through the Hour row of the table when there is one (a unit that is hired
	per hour); with no Hour row the price is taken as the hourly price (the owner's convention: the Item's price is
	what one hour costs)."""
	rate = to_rate(rate)
	price_uom = price_uom or stock_uom
	if price_uom == HOUR:
		return rate
	conversions = {uom: to_rate(factor) for uom, factor in (conversions or {}).items() if factor}
	per_hour = conversions.get(HOUR)
	if not per_hour:
		return rate
	own = Decimal(1) if price_uom == stock_uom else conversions.get(price_uom)
	if not own:
		return rate
	return rate / own * per_hour


# --- price tiers ----------------------------------------------------------------------------------------------------

TIERS = (("month", 720), ("week", 168), ("day", 24))  # the units above the hour, largest first, in hours
TIER_HOURS = dict(TIERS)
HOUR_UNIT = "hour"


def unit_hours(price_uom, stock_uom, conversions=None):
	"""How many hours one `price_uom` is, or None when the Item's UOM table does not say. The table (`{uom: stock
	units in one uom}`) is read as `hourly_rate` reads it: with an "Hour" row the stock unit is whatever that row says,
	without one the stock unit is the hour. A price row is a tier of the day, week or month when this is exactly
	24, 168 or 720 (the unit is told by its conversion factor, never by its name, so any language works)."""
	price_uom = price_uom or stock_uom
	if price_uom == HOUR:
		return Decimal(1)
	table = {uom: to_rate(factor) for uom, factor in (conversions or {}).items() if factor}
	own = Decimal(1) if price_uom == stock_uom else table.get(price_uom)
	if not own:
		return None
	return own / table[HOUR] if table.get(HOUR) else own


def split_rows(rows, stock_uom, conversions=None):
	"""`(base, tiers)` of the price rows of an Item in the order they apply (each has `.uom`): `base` is the first row that
	is not a day, week or month price (the hourly price, as before the tiers), else the first row; `tiers` is
	`{"day"|"week"|"month": row}`, the first row of each. A site with one row gets exactly that row as `base`."""
	by_hours = {}
	for row in rows:
		hours = unit_hours(row.uom, stock_uom, conversions)
		unit = next((name for name, size in TIERS if hours == size), None)
		by_hours.setdefault(unit, []).append(row)
	base = (by_hours.get(None) or rows or [None])[0]
	tiers = {unit: found[0] for unit, found in by_hours.items() if unit and found[0] is not base}
	return base, tiers


@dataclass(frozen=True)
class Tiered:
	"""`hours` priced as the cheapest combination: its exact `total` (no rounding yet), the `hourly` rate it started from
	and its `parts`, the units billed from the largest, `(("week", 1), ("day", 2), ("hour", 3))`; a level billed as one whole larger unit is
	counted in that unit."""

	hours: int
	total: Decimal
	parts: tuple
	hourly: Decimal

	@property
	def cheaper(self):
		"""Whether a day, week or month price makes the period cheaper than `hours x` the hourly rate."""
		return self.total < self.hourly * self.hours


def _cheapest(hours, rates, level):
	"""`(total, {unit: count})` of `hours` priced with the units from `level` on (index into `TIERS`, then the hour)."""
	if level == len(TIERS):
		return rates[HOUR_UNIT] * hours, ({HOUR_UNIT: hours} if hours else {})
	unit, size = TIERS[level]
	best = _cheapest(hours, rates, level + 1)  # this unit is not used
	if unit not in rates:
		return best
	whole, rest = divmod(hours, size)
	total, counts = Decimal(whole) * rates[unit], {unit: whole} if whole else {}
	if rest:  # the part left: the smaller units, or one more whole unit when that is cheaper
		small = _cheapest(rest, rates, level + 1)
		if small[0] < rates[unit]:
			total, counts = total + small[0], {**counts, **small[1]}
		else:
			total, counts = total + rates[unit], {unit: whole + 1}
	return (total, counts) if total <= best[0] else best


def tier_quote(hours, rates):
	"""The cheapest price of `hours` (a positive whole number, the billable hours): `rates` is `{"hour": rate}` plus the
	price of one `"day"`, `"week"` and `"month"` that the Item has (a unit it does not have is skipped). For every
	level from the month down, the whole units are counted from the start, and the part left is billed as the smaller
	units or as one more whole unit of the level, whichever costs less; a level may also be skipped when the
	smaller units alone are cheaper, so the result is never above `hours x` the hourly rate. With only the hour, the
	total is exactly `hours x rate`. A day is 24 hours of elapsed time, a month 30 days, whatever the clocks did."""
	if not isinstance(hours, int) or isinstance(hours, bool) or hours < 1:
		raise PricingError("the billable hours must be a whole number of at least 1")
	rates = {unit: to_rate(rate) for unit, rate in rates.items() if unit in TIER_HOURS or unit == HOUR_UNIT}
	rates = {
		unit: rate for unit, rate in rates.items() if rate or unit == HOUR_UNIT
	}  # a tier of 0 is not a price
	if HOUR_UNIT not in rates:
		raise PricingError("the hourly rate is needed")
	total, counts = _cheapest(hours, rates, 0)
	order = [unit for unit, _size in TIERS] + [HOUR_UNIT]
	return Tiered(
		hours, total, tuple((unit, counts[unit]) for unit in order if unit in counts), rates[HOUR_UNIT]
	)


def _places(places):
	return Decimal(1).scaleb(-places)


def effective_rate(total, hours, places):
	"""The rate per billable hour that a line of `hours` takes so that its amount is `total`: `total / hours` rounded
	half up to `places` decimals (the precision of the rate field). A line amount is `hours x rate`, rounded to the
	currency, so it differs from `total` by at most `hours x 10^-places / 2`."""
	with localcontext() as context:
		context.prec = 60
		return (to_rate(total) / hours).quantize(_places(places), rounding=ROUND_HALF_UP)


def line_amount(hours, rate, places):
	"""The amount of a line as ERPNext makes it: `hours x rate` rounded half up to the currency's `places`."""
	with localcontext() as context:
		context.prec = 60
		return (to_rate(rate) * hours).quantize(_places(places), rounding=ROUND_HALF_UP)
