"""Which working-hours template a rental machine uses (pure Python, no Frappe).

A schedule ("template") lists what it `Applies to` (a product, or an item group) and may be the `default_for_all`.
For a unit that is a Resource of a Rental service the first hit wins:
1. the schedule chosen on the unit itself (unchanged);
2. a schedule that applies to this product;
3. a schedule that applies to the item group of the product's item, else to its parent, and so on upward (the nearest
   ancestor wins; the walk is bounded and cannot loop);
4. the schedule that is the default for all;
5. none (a rental is then available round the clock).
Everything else (a Person, an Appointment service) keeps the unit's own link: the resolver never changes Release 1.
"""

from foss_booking.rules import RuleError

PRODUCT, GROUP = "Product", "Item Group"
MAX_DEPTH = 50  # the longest chain of item groups that is walked

MSG_TWICE = "{scope} {target} is listed twice."
MSG_OTHER = "{scope} {target} already applies to the schedule {other}."
MSG_TWO_DEFAULTS = "Only one schedule can be the default for all products; {other} is."
MSG_NEEDS_ERPNEXT = "Item groups need ERPNext."
MSG_CHOOSE_TARGET = "Choose the product or the item group in every row of Applies to."


def group_chain(item_group, parent_of):
	"""`[group, parent, grandparent, ...]` from an item group upward: `parent_of(name)` gives the parent or None; a
	loop or a chain longer than `MAX_DEPTH` stops the walk."""
	chain, seen = [], set()
	while item_group and item_group not in seen and len(chain) < MAX_DEPTH:
		chain.append(item_group)
		seen.add(item_group)
		item_group = parent_of(item_group)
	return chain


def resolve(unit_schedule, resolvable, event, rows, chain, default):
	"""`(schedule, source)`: `schedule` is a name or None; `source` is `unit`, `product`, `group` (with the group as
	the third item of the tuple), `default` or `none`. `resolvable` says that the unit is a Resource of a Rental
	service (else the unit's own link is returned as it is); `rows` are `(schedule, scope_type, target)`, `chain` the
	item group and its parents, `default` the default schedule or None."""
	if unit_schedule or not resolvable:
		return unit_schedule, "unit", None
	product = {schedule for schedule, kind, target in rows if kind == PRODUCT and target == event}
	if product:
		return min(product), "product", None
	by_group = {target: schedule for schedule, kind, target in rows if kind == GROUP}
	for group in chain:
		if group in by_group:
			return by_group[group], "group", group
	if default:
		return default, "default", None
	return None, "none", None


def check_scopes(own, elsewhere, erpnext, default_flag, other_default):
	"""The rules of one schedule's `Applies to` rows. `own`: `[(scope_type, target)]`; `elsewhere`: `{(scope_type,
	target): schedule}` of the rows other schedules already have; `other_default`: the other schedule that is the
	default, or None. Raises `RuleError` naming the schedule that is in the way."""
	seen = set()
	for kind, target in own:
		if (kind, target) in seen:
			raise RuleError(MSG_TWICE, scope=kind, target=target)
		seen.add((kind, target))
		if kind == GROUP and not erpnext:
			raise RuleError(MSG_NEEDS_ERPNEXT)
		if (kind, target) in elsewhere:
			raise RuleError(MSG_OTHER, scope=kind, target=target, other=elsewhere[(kind, target)])
	if default_flag and other_default:
		raise RuleError(MSG_TWO_DEFAULTS, other=other_default)
