"""A transcription, for the unit tests, of what Webshop and ERPNext do to the rate of a Quotation line, so that the tier
price of a rental line is tested against their order of work and not against the idea of it (no site, no Frappe).

Sources (ERPNext version-15 @ 15.128.0, Webshop develop @ a355cda):
- `webshop/shopping_cart/cart.py` `set_price_list_and_rate`: clears `price_list_rate`, `discount_percentage`, `rate` and
  `amount` of every line and refetches them;
- `erpnext/controllers/accounts_controller.py` `set_missing_item_details` and `apply_pricing_rule_on_items`: a value
  fetched for the line is written only where the line has none, then the rule's discount is applied to the list rate;
- `erpnext/accounts/doctype/pricing_rule/pricing_rule.py` `apply_price_discount_rule`, `apply_pricing_rule_margin`:
  the discount (of the list rate with the margin) and the margin of a rule;
- `erpnext/controllers/taxes_and_totals.py` `calculate_item_values`, `calculate_margin`: the rate and amount of the line.
Only what a rental line with one pricing rule meets is transcribed.
"""

import json
from types import SimpleNamespace


def flt(value, precision=None):
	value = float(value or 0)
	return round(value, precision) if precision is not None else value


def line(**values):
	"""A Quotation Item: a missing field is None."""
	fields = dict.fromkeys(
		(
			"price_list_rate",
			"rate",
			"amount",
			"discount_percentage",
			"discount_amount",
			"margin_type",
			"margin_rate_or_amount",
			"pricing_rules",
			"quotation_item",
		)
	)
	return SimpleNamespace(**{**fields, "item_code": "CRANE", **values})


def get(row):
	return lambda name, default=None: getattr(row, name, default)


def rule_details(list_rate, rule):
	"""What `get_pricing_rule_for_item` returns for a rule on a line whose list rate is `list_rate`: `rule` is
	`{"discount_percentage": 10}`, `{"discount_amount": 500}` or `{"margin_type": "Percentage", "margin_rate_or_amount": 20}`."""
	details = {"pricing_rules": json.dumps(["PRLE-0001"])}
	margin_type = rule.get("margin_type")
	margin = flt(rule.get("margin_rate_or_amount"))
	discount_rate = list_rate
	if margin_type == "Percentage":
		discount_rate *= 1 + margin / 100
	elif margin_type == "Amount":
		discount_rate += margin
	if margin_type:
		details.update(margin_type=margin_type, margin_rate_or_amount=margin)
	if rule.get("discount_percentage"):  # since 15.1xx a percentage is kept as an amount of the rate too
		details["discount_amount"] = discount_rate * rule["discount_percentage"] / 100
		details["discount_percentage"] = details["discount_amount"] / discount_rate * 100
	if rule.get("discount_amount"):
		details["discount_amount"] = rule["discount_amount"]
		details["discount_percentage"] = 0.0
	return details


def set_missing_item_details(row, list_rate, rule=None, precision=2):
	"""`accounts_controller.set_missing_item_details` of one line: the list rate of the Item Price and the details of the
	rule are written where the line has no value (`pricing_rules` always); then the rule's discount is applied."""
	listed = row.price_list_rate if row.price_list_rate is not None else list_rate
	found = {"price_list_rate": list_rate, **(rule_details(listed, rule) if rule else {})}
	for field, value in found.items():
		if value is not None and (getattr(row, field) is None or field == "pricing_rules"):
			setattr(row, field, value)
	if rule:  # apply_pricing_rule_on_items
		row.discount_percentage = found.get("discount_percentage")
		row.discount_amount = found.get("discount_amount")
		if row.price_list_rate:
			row.rate = flt(row.price_list_rate * (1.0 - flt(row.discount_percentage) / 100.0), precision)
			if row.discount_amount:
				row.rate = row.price_list_rate - row.discount_amount


def calculate_item_values(row, qty, precision=2):
	"""`taxes_and_totals.calculate_item_values` of one line (the discount and margin branches)."""
	has_rules = bool(row.pricing_rules) and row.pricing_rules != "[]"
	base_rate = flt(row.price_list_rate)
	discount = flt(row.discount_percentage)
	if discount == 100:
		row.rate = 0.0
	elif base_rate:
		if not row.rate or (has_rules and discount > 0):
			row.rate = flt(base_rate * (1.0 - discount / 100.0), precision)
			row.discount_amount = base_rate * (discount / 100.0)
		elif row.discount_amount and has_rules:
			row.rate = base_rate - row.discount_amount
	with_margin = 0.0
	if base_rate:  # calculate_margin
		if (
			not has_rules and flt(row.rate) > base_rate
		):  # a rate typed above the list rate becomes an amount margin
			row.margin_type, row.margin_rate_or_amount = "Amount", flt(row.rate - base_rate, precision)
			row.discount_amount = row.discount_percentage = 0.0
			with_margin = row.rate
		elif row.margin_type and row.margin_rate_or_amount:
			value = (
				row.margin_rate_or_amount
				if row.margin_type == "Amount"
				else base_rate * row.margin_rate_or_amount / 100
			)
			with_margin = base_rate + value
	if with_margin > 0:
		row.rate = flt(with_margin * (1.0 - discount / 100.0), precision)
		if row.discount_amount and not row.discount_percentage:
			row.rate = with_margin - row.discount_amount
		else:
			row.discount_amount = with_margin - row.rate
	row.amount = flt(row.rate * qty, 2)


def webshop_cart_save(row, list_rate, rule, qty, precision=2):
	"""`apply_cart_settings` of Webshop as `add_to_cart` calls it: clear the line, refetch it with the rule, then
	`calculate_taxes_and_totals`; the `quotation.save()` that follows runs the hooks of the app first."""
	row.price_list_rate = row.discount_percentage = row.rate = row.amount = None
	set_missing_item_details(row, list_rate, rule, precision)
	calculate_item_values(row, qty, precision)


def validate(row, list_rate, rule, qty, precision=2):
	"""What the validate of the saved Quotation does with the line (after `before_validate`)."""
	set_missing_item_details(row, list_rate, rule, precision)
	calculate_item_values(row, qty, precision)
