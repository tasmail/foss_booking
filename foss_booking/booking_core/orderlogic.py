"""The pure part of the order of an approved rental (no Frappe): which unit and conversion the order line gets, a
Customer name that does not clash, and the words of the interval. The ERPNext calls are in `order.py`."""

HOUR = "Hour"


def line_unit(stock_uom, conversions):
	"""`(uom, conversion_factor)` of the order line whose quantity is the billable hours. `conversions` is
	`{uom: stock units in one uom}` (the Item's UOM table). An Item counted in Hour, or with an Hour row, is sold in
	Hour; any other Item is sold in its stock unit with the hours as the quantity (its price is then read as per
	hour, as the price lookup does), so the order never needs a conversion the Item does not have."""
	if stock_uom == HOUR:
		return HOUR, 1
	factor = (conversions or {}).get(HOUR)
	if factor:
		return HOUR, float(factor)
	return stock_uom, 1


def customer_name(booker_name, email, taken):
	"""The Customer name for a booker: his name; when another Customer has it (`taken(name)`), the name with the
	address, then with a number. Never empty."""
	base = (booker_name or "").strip() or (email or "").strip() or "Customer"
	candidates = [base, f"{base} ({email})"] if email else [base]
	for candidate in candidates:
		if not taken(candidate):
			return candidate
	number = 2
	while taken(f"{candidates[-1]} {number}"):
		number += 1
	return f"{candidates[-1]} {number}"


def interval_text(start, end, number):
	"""The words of the order line: the rental interval in the business zone (`start`, `end` are
	`YYYY-MM-DD HH:MM`) and the booking number."""
	return f"Rental from {start} until {end}. Booking {number}."
