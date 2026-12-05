"""The site part of the rental demo (ERPNext and Webshop): three cranes as Items with Website Items and an hourly Item Price,
their machines, the working-hours template of the 25 t and three rental services. The plan is pure and lives in `demo.py`
(`rental_plan`); everything made here is registered in the demo registry, so `demo.remove_demo` deletes it again. Needs a site:
covered by `tests/integration` (scenarios `da` and `dr`)."""

import frappe

from foss_booking import demo


def conflicts(rplan, prefix):
	"""The code, address part or title of a real record that the rental demo would collide with, or None."""
	for crane in rplan["cranes"]:
		code = demo.item_code(prefix, crane["key"])
		if frappe.db.exists("Item", code):
			return code
		for kind in ("Booking Event Type",):
			if frappe.db.exists(kind, prefix + crane["key"]) or frappe.db.exists(
				kind, {"slug": prefix + crane["key"]}
			):
				return prefix + crane["key"]
		for number in range(1, len(crane["units"]) + 1):
			slug = f"{prefix}{crane['key']}-{number}"
			if frappe.db.exists("Booking Specialist", slug) or frappe.db.exists(
				"Booking Specialist", {"slug": slug}
			):
				return slug
	title = rplan["schedule"]["title"]
	return title if frappe.db.exists("Booking Availability Schedule", title) else None


def make(reg, rplan, prefix, zone, currency):
	"""Three cranes as Items with Website Items and an hourly Item Price, their machines, the working-hours template of the
	25 t and three rental services. Everything is registered, so `remove_demo` deletes it again."""
	from webshop.webshop.doctype.website_item.website_item import make_website_item

	from foss_booking.rules import WEEKDAYS

	texts = rplan["texts"]
	company = frappe.defaults.get_global_default("company")
	currency = (company and frappe.db.get_value("Company", company, "default_currency")) or currency
	group = texts["group"]
	if not frappe.db.exists("Item Group", group):
		demo._insert(
			reg,
			"Item Group",
			item_group_name=group,
			parent_item_group="All Item Groups",
			is_group=0,
			show_in_website=1,
		)
	listing = texts["list"]
	if not frappe.db.exists("Price List", listing):
		demo._insert(reg, "Price List", price_list_name=listing, currency=currency, selling=1, enabled=1)
	lists = [listing]
	webshop_list = frappe.db.get_single_value("Webshop Settings", "price_list")
	if webshop_list and webshop_list not in lists:
		lists.append(webshop_list)  # the product page shows the price of the shop's own list too
	settings = frappe.get_doc("Booking Settings")
	if not settings.rental_price_list:
		reg["before"]["rental_price_list"] = ""
		demo._save(reg)
		frappe.db.set_single_value("Booking Settings", "rental_price_list", listing)
		frappe.clear_cache(doctype="Booking Settings")
	uom = "Hour" if frappe.db.exists("UOM", "Hour") else "Nos"
	events = {}
	for crane in rplan["cranes"]:
		code = demo.item_code(prefix, crane["key"])
		item = demo._insert(
			reg,
			"Item",
			item_code=code,
			item_name=crane["title"],
			item_group=group,
			stock_uom=uom,
			is_stock_item=0,
			description=crane["description"],
		)
		for price_list in lists:
			if frappe.db.get_value("Price List", price_list, "currency") == currency:
				demo._insert(
					reg,
					"Item Price",
					item_code=code,
					price_list=price_list,
					price_list_rate=crane["rate"],
					currency=currency,
				)
		web = make_website_item(item, save=False)
		web.update(
			{
				"published": 1,
				"web_item_name": crane["title"],
				"short_description": crane["description"],
				"website_warehouse": None,
			}
		)
		for label, value in crane["specs"]:
			web.append("website_specifications", {"label": label, "description": value})
		web.insert(ignore_permissions=True)
		demo._remember(reg, "Website Item", web.name)
		people = []
		for number, title in enumerate(crane["units"], start=1):
			unit = demo._insert(
				reg,
				"Booking Specialist",
				title=title,
				slug=f"{prefix}{crane['key']}-{number}",
				kind="Resource",
				capacity=1,
				active=1,
			)
			people.append(unit.name)
		event = demo._insert(
			reg,
			"Booking Event Type",
			title=crane["title"],
			slug=prefix + crane["key"],
			is_published=1,
			description=crane["description"],
			booking_mode="Rental",
			duration_minutes=60,
			slot_step_minutes=60,
			rental_min_hours=crane["min_hours"],
			rental_max_hours=crane["max_hours"],
			min_notice_minutes=0,
			horizon_days=180,
			location_type="In person",
			location_text=texts["site"],
			confirm_mode="Owner approves",
			price=crane["rate"],
			currency=currency,
			payment_mode="None",
			item_doctype="Item",
			item=code,
			specialists=[{"specialist": name} for name in people],
			translations=[
				{"language": lang, "field": field, "text": text}
				for lang, (title, description) in crane["translations"].items()
				for field, text in (("title", title), ("description", description))
			],
		)
		events[crane["key"]] = event.name
	spec = rplan["schedule"]
	demo._insert(
		reg,
		"Booking Availability Schedule",
		title=spec["title"],
		time_zone=zone,
		weekly=[
			{"weekday": WEEKDAYS[day], "from_time": start, "to_time": end}
			for day, (start, end) in sorted(spec["days"].items())
		],
		applies_to=[{"scope_type": "Product", "product": events[spec["applies_to"]]}],
	)
	frappe.db.commit()


def orders_of(items):
	"""How many orders and quotations (real documents of the owner) use a demo Item: they keep it from being removed."""
	if not items or not frappe.db.table_exists("Sales Order Item"):
		return 0
	total = 0
	for table in ("Sales Order Item", "Quotation Item", "Sales Invoice Item"):
		if frappe.db.table_exists(table):
			total += frappe.db.sql(
				f"select count(*) from `tab{table}` where item_code in %s", (tuple(items),)
			)[0][0]
	return total
