"""The site part of the rental demo (ERPNext and Webshop): three cranes as Items with Website Items, a picture, an hourly
Item Price and the prices of a day, a week and a month, their machines, the working-hours template of the 25 t and three
rental services. The plan is pure and lives in `demo.py` (`rental_plan`); everything made here is registered in the demo
registry, so `demo.remove_demo` deletes it again. Needs a site: covered by `tests/integration` (scenarios `da` and `dr`)."""

import frappe

from foss_booking import demo


def conflicts(rplan, prefix):
	"""The code, address part or title of a real record that the rental demo would collide with, or None."""
	for crane in rplan["cranes"]:
		code = demo.item_code(prefix, crane["key"])
		if frappe.db.exists("Item", code):
			return code
		for kind in ("Booking Offer",):
			if frappe.db.exists(kind, prefix + crane["key"]) or frappe.db.exists(
				kind, {"slug": prefix + crane["key"]}
			):
				return prefix + crane["key"]
		for number in range(1, len(crane["units"]) + 1):
			slug = f"{prefix}{crane['key']}-{number}"
			if frappe.db.exists("Booking Resource", slug) or frappe.db.exists(
				"Booking Resource", {"slug": slug}
			):
				return slug
	title = rplan["schedule"]["title"]
	return title if frappe.db.exists("Booking Availability Schedule", title) else None


def _make_unit(reg, name, hours):
	"""A time unit the site lacks (fractions allowed), registered, with its conversion of `hours` Hour when the site has
	ERPNext's Hour and its category."""
	demo._insert(reg, "UOM", uom_name=name, must_be_whole_number=0, enabled=1)
	if frappe.db.exists("UOM", "Hour") and frappe.db.exists("UOM Category", "Time"):
		demo._insert(reg, "UOM Conversion Factor", category="Time", from_uom=name, to_uom="Hour", value=hours)


def hour_unit(reg, name):
	"""The time unit of the cranes: ERPNext's "Hour" in every language (a unit name is master data in one language; the
	shop translates it when it shows it). A unit the site already has is used as it is and never registered; a missing
	one is made (fractions allowed, one of it is one Hour) and registered, so `remove_demo` deletes it again unless a
	real record uses it by then. A site without the Hour unit counts in "Nos"."""
	if frappe.db.exists("UOM", name):
		return name
	if name == "Hour":
		return "Nos"
	_make_unit(reg, name, 1)
	return name


def offer_translations(crane):
	"""The Booking Translation rows of a rental service: title, description and the place text in the other two languages."""
	return [
		{"language": lang, "field": field, "text": text}
		for lang, (title, description, site) in crane["translations"].items()
		for field, text in (("title", title), ("description", description), ("location_text", site))
	]


def tier_unit(reg, name, hours):
	"""The unit of a day, week or month price in the demo language (one of it is `hours` Hour): used as it is when the
	site has it (ERPNext has "Day" and "Week", no "Month"), else made and registered like the hour unit."""
	if not frappe.db.exists("UOM", name):
		_make_unit(reg, name, hours)
	return name


def picture(reg, key):
	"""The address of a demo illustration (a crane, a service or a person): a copy of the app's picture in the site's
	public files, made as a File and registered, so `remove_demo` deletes the row and the copy. A PNG (drawn from the SVG
	next to it): Webshop makes a thumbnail of a product image and refuses an SVG."""
	path = frappe.get_app_path("foss_booking", "public", "images", "demo", f"{key}.png")
	with open(path, "rb") as source:
		content = source.read()
	return demo._insert(reg, "File", file_name=f"{key}.png", content=content, is_private=0).file_url


def make(reg, rplan, prefix, zone, currency):
	"""Three cranes as Items with Website Items, a picture and an hourly Item Price, their machines, the working-hours
	template of the 25 t and three rental services, in the language of the plan. Everything is registered, so
	`remove_demo` deletes it again."""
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
	uom = hour_unit(reg, texts["uom"])
	tiers = {
		unit: tier_unit(reg, texts["tier_uoms"][unit], demo.TIER_HOURS[unit]) for unit in demo.TIER_HOURS
	}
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
			image=picture(reg, crane["key"]),
			# the unit of a tier price must be in the Item's UOM table, with its hours as the conversion factor
			uoms=[{"uom": uom, "conversion_factor": 1}]
			+ [{"uom": tiers[unit], "conversion_factor": demo.TIER_HOURS[unit]} for unit in tiers],
		)
		for price_list in lists:
			if frappe.db.get_value("Price List", price_list, "currency") == currency:
				# the hourly row first: Webshop's own price block shows the first row of the list (oldest edit first)
				for unit, rate in (("hour", crane["rate"]), *crane["tiers"].items()):
					demo._insert(
						reg,
						"Item Price",
						item_code=code,
						price_list=price_list,
						price_list_rate=rate,
						currency=currency,
						uom=uom if unit == "hour" else tiers[unit],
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
		for number, machine in enumerate(crane["units"], start=1):
			unit = demo._insert(
				reg,
				"Booking Resource",
				title=machine["title"],
				slug=f"{prefix}{crane['key']}-{number}",
				kind="Resource",
				capacity=1,
				active=1,
				translations=[
					{"language": lang, "field": "title", "text": text}
					for lang, text in machine["translations"].items()
				],
			)
			people.append(unit.name)
		event = demo._insert(
			reg,
			"Booking Offer",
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
			item=code,
			resources=[{"resource": name} for name in people],
			translations=offer_translations(crane),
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
		applies_to=[{"scope_type": "Offer", "offer": events[spec["applies_to"]]}],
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
