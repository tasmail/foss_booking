"""Demo data (milestone M5): a believable small business for the documentation screenshots and the QA demo site.

`demo_plan` is pure: the same plan for the same language and week (no randomness, no Frappe), unit-tested. `create_demo`
and `remove_demo` need a site: they write ordinary records (marked in a registry kept in the global defaults, and the
bookings by a staff note), send no mail at all (`frappe.flags.foss_booking_no_mail`) and `remove_demo` deletes
everything they made and puts the settings back. Only a System Manager or a Booking Manager may run them, and a site
that already has real bookings is refused unless the caller says `force`.
"""

import json
from datetime import datetime, time, timedelta

import frappe
from frappe import _

LANGUAGES = ("uk", "ru", "en")
MARK = "[foss_booking:demo]"  # the staff note of every demo booking
REGISTRY = "foss_booking_demo"
ZONE = "Europe/Kyiv"
MANAGERS = frozenset({"System Manager", "Booking Manager"})
SPECIALISTS = (
	("olena-kovalenko", "Olena Kovalenko"),
	("andriy-shevchenko", "Andriy Shevchenko"),
	("maria-bondar", "Maria Bondar"),
)
BOOKERS = (
	"Iryna Melnyk",
	"Oleksandr Tkachenko",
	"Natalia Kravchenko",
	"Dmytro Boyko",
	"Svitlana Moroz",
	"Taras Polishchuk",
	"Yulia Lysenko",
	"Viktor Savchenko",
	"Kateryna Hnatiuk",
	"Bohdan Rudenko",
	"Halyna Shapoval",
	"Roman Kovalchuk",
	"Oksana Vasylenko",
	"Mykola Zhuk",
	"Anastasia Petrenko",
	"Serhiy Marchenko",
	"Lesia Kharchenko",
	"Pavlo Yarema",
	"Larysa Ostapenko",
	"Maksym Dubovyi",
	"Viktoriia Sydorenko",
	"Ihor Fedorenko",
	"Tetiana Honchar",
	"Artem Kuzmenko",
	"Daryna Lytvyn",
	"Vasyl Romaniuk",
	"Sofiia Danylenko",
	"Yaroslav Oliinyk",
	"Alina Pavlenko",
)
# (week from this week's Monday, weekday 0-4, start, service, specialist or None for the team, outcome). The weeks
# before this one are past (done, cancelled, noshow), the weeks after it are future (ok, cancelled, attention).
BOOKINGS = (
	(-3, 0, "10:00", "consultation", "olena-kovalenko", "done"),
	(-3, 1, "11:00", "haircut", "andriy-shevchenko", "done"),
	(-3, 3, "15:00", "workshop", None, "done"),
	(-3, 4, "12:30", "haircut", "maria-bondar", "done"),
	(-3, 0, "09:30", "consultation", "andriy-shevchenko", "done"),
	(-3, 2, "10:00", "haircut", "andriy-shevchenko", "done"),
	(-3, 3, "14:00", "haircut", "maria-bondar", "cancelled"),
	(-3, 4, "16:00", "consultation", "olena-kovalenko", "done"),
	(-2, 1, "10:30", "consultation", "olena-kovalenko", "done"),
	(-2, 1, "13:00", "haircut", "maria-bondar", "done"),
	(-2, 3, "15:00", "workshop", None, "done"),
	(-2, 4, "11:00", "haircut", "andriy-shevchenko", "noshow"),
	(-1, 0, "12:00", "consultation", "andriy-shevchenko", "done"),
	(-1, 1, "15:30", "haircut", "andriy-shevchenko", "done"),
	(-1, 2, "11:00", "haircut", "maria-bondar", "done"),
	(-1, 3, "10:00", "consultation", "olena-kovalenko", "cancelled"),
	(-1, 4, "14:30", "haircut", "maria-bondar", "done"),
	(1, 0, "11:00", "consultation", "olena-kovalenko", "ok"),
	(1, 1, "10:00", "haircut", "andriy-shevchenko", "ok"),
	(1, 1, "11:30", "consultation", "andriy-shevchenko", "ok"),
	(1, 1, "14:00", "haircut", "andriy-shevchenko", "ok"),
	(1, 3, "15:00", "workshop", None, "ok"),
	(1, 4, "13:30", "haircut", "maria-bondar", "ok"),
	(2, 2, "11:30", "haircut", "andriy-shevchenko", "ok"),
	(2, 3, "16:00", "haircut", "maria-bondar", "cancelled"),
	(3, 1, "14:00", "consultation", "olena-kovalenko", "ok"),
	(3, 3, "15:00", "workshop", None, "ok"),
	(3, 2, "10:00", "haircut", "maria-bondar", "attention"),
	(4, 0, "10:30", "consultation", "olena-kovalenko", "ok"),
)
SOURCES = ("Page", "Page", "Embed", "Page", "Staff", "Page", "Embed")
LEAD_DAYS = (1, 3, 6, 2, 9, 4, 12, 5)  # how long before the start a booking was made

TEXTS = {
	"en": {
		"business": "Studio Lumina",
		"place": "12 Khreshchatyk St, Kyiv",
		"footer": "12 Khreshchatyk St, Kyiv - Monday to Friday, 09:00 to 18:00",
		"consent": "I agree that Studio Lumina keeps my name and contact details to arrange this booking.",
		"holiday": "Public holiday",
		"time_off": "Training",
		"week": "Standard week",
		"short": "Short Wednesday",
		"consultation": (
			"Consultation",
			(
				"A one-to-one conversation to understand your goals and suggest a plan. Bring your questions; "
				"we will agree on the next steps together."
			),
		),
		"haircut": (
			"Haircut",
			(
				"A haircut with a short consultation: wash, cut and styling. Tell us the length you prefer and "
				"we will take care of the rest."
			),
		),
		"workshop": (
			"Team workshop",
			(
				"A small-group workshop for a team of up to five people: a practical hour with two specialists, "
				"tailored to your team."
			),
		),
		"q_discuss": "What would you like to discuss?",
		"q_length": "How long is your hair now, in cm?",
		"q_length_options": ("5-10", "10-25", "25+"),
		"q_style": "Do you have a style in mind? A link to a photo helps.",
		"q_people": "How many people will come?",
		"q_people_options": ("2", "3", "4", "5"),
		"q_invoice": "We need an invoice for the company",
		"a_discuss": (
			"I would like to plan a skincare routine for the winter.",
			"I want to talk about a colour change and how to keep it healthy.",
			"I need advice on a hairstyle for a wedding in the spring.",
		),
		"a_style": ("A soft bob, a little shorter at the back.", "Just a tidy-up, keep the length.", ""),
	},
	"uk": {
		"business": "Студія Lumina",
		"place": "вул. Хрещатик, 12, Київ",
		"footer": "вул. Хрещатик, 12, Київ - з понеділка по п'ятницю, 09:00-18:00",
		"consent": "Погоджуюсь, що Студія Lumina зберігає моє ім'я та контакти для організації цього запису.",
		"holiday": "Святковий день",
		"time_off": "Навчання",
		"week": "Звичайний тиждень",
		"short": "Скорочена середа",
		"consultation": (
			"Консультація",
			(
				"Індивідуальна розмова, щоб зрозуміти ваші цілі й запропонувати план. Підготуйте запитання, "
				"а наступні кроки ми узгодимо разом."
			),
		),
		"haircut": (
			"Стрижка",
			(
				"Стрижка з короткою консультацією: миття, стрижка та укладання. Скажіть, яку довжину ви "
				"хочете, а решту ми зробимо самі."
			),
		),
		"workshop": (
			"Командний воркшоп",
			(
				"Воркшоп для невеликої команди до п'яти людей: практична година з двома спеціалістами, "
				"підлаштована під вашу команду."
			),
		),
		"q_discuss": "Що б ви хотіли обговорити?",
		"q_length": "Яка зараз довжина волосся, у см?",
		"q_length_options": ("5-10", "10-25", "25+"),
		"q_style": "Чи є у вас на думці зачіска? Посилання на фото допоможе.",
		"q_people": "Скільки людей прийде?",
		"q_people_options": ("2", "3", "4", "5"),
		"q_invoice": "Нам потрібен рахунок для компанії",
		"a_discuss": (
			"Хочу скласти план догляду за шкірою на зиму.",
			"Хочу обговорити зміну кольору та як зберегти волосся здоровим.",
			"Потрібна порада щодо зачіски на весілля навесні.",
		),
		"a_style": ("М'яке каре, ззаду трохи коротше.", "Просто підрівняти, довжину залишити.", ""),
	},
	"ru": {
		"business": "Студия Lumina",
		"place": "ул. Крещатик, 12, Киев",
		"footer": "ул. Крещатик, 12, Киев - с понедельника по пятницу, 09:00-18:00",
		"consent": "Соглашаюсь, что Студия Lumina хранит моё имя и контакты для организации этой записи.",
		"holiday": "Праздничный день",
		"time_off": "Обучение",
		"week": "Обычная неделя",
		"short": "Сокращённая среда",
		"consultation": (
			"Консультация",
			(
				"Индивидуальный разговор, чтобы понять ваши цели и предложить план. Подготовьте вопросы, "
				"а следующие шаги мы согласуем вместе."
			),
		),
		"haircut": (
			"Стрижка",
			(
				"Стрижка с короткой консультацией: мытьё, стрижка и укладка. Скажите, какую длину вы хотите, "
				"а остальное мы сделаем сами."
			),
		),
		"workshop": (
			"Командный воркшоп",
			(
				"Воркшоп для небольшой команды до пяти человек: практический час с двумя специалистами, "
				"подстроенный под вашу команду."
			),
		),
		"q_discuss": "Что бы вы хотели обсудить?",
		"q_length": "Какая сейчас длина волос, в см?",
		"q_length_options": ("5-10", "10-25", "25+"),
		"q_style": "Есть ли у вас в мыслях причёска? Ссылка на фото поможет.",
		"q_people": "Сколько человек придёт?",
		"q_people_options": ("2", "3", "4", "5"),
		"q_invoice": "Нам нужен счёт для компании",
		"a_discuss": (
			"Хочу составить план ухода за кожей на зиму.",
			"Хочу обсудить смену цвета и как сохранить волосы здоровыми.",
			"Нужен совет по причёске на свадьбу весной.",
		),
		"a_style": ("Мягкое каре, сзади чуть короче.", "Просто подровнять, длину оставить.", ""),
	},
}

# the services: key -> duration, step, buffer after, price, team mode, specialists
SERVICES = {
	"consultation": (30, 30, 0, 600, "Customer chooses", ("olena-kovalenko", "andriy-shevchenko")),
	"haircut": (45, 15, 10, 450, "Customer chooses", ("andriy-shevchenko", "maria-bondar")),
	"workshop": (60, 60, 0, 2400, "Collective", ("olena-kovalenko", "maria-bondar")),
}
QUESTIONS = {  # service -> ((key, field type, required), ...)
	"consultation": (("q_discuss", "Small Text", 1),),
	"haircut": (("q_length", "Select", 1), ("q_style", "Data", 0)),
	"workshop": (("q_people", "Select", 1), ("q_invoice", "Check", 0)),
}


def site_language(value):
	"""One of uk, ru, en for a language code of the site (`uk`, `ru-RU`, `en-US`, ...); English for anything else."""
	code = str(value or "").lower().replace("_", "-").split("-")[0]
	return code if code in LANGUAGES else "en"


def week_start(today):
	"""The Monday of the week of `today`."""
	return today - timedelta(days=today.weekday())


def _clock(text):
	hours, minutes = text.split(":")
	return time(int(hours), int(minutes))


def booking_rows(monday):
	"""The demo bookings as dicts: `start` (naive wall clock of the business zone), `service`, `specialist` (None for
	the team), `outcome`, `booker`, `email`, `source`, `lead_days`, `answers` (index into the sample answers)."""
	rows = []
	for index, (week, weekday, clock, service, specialist, outcome) in enumerate(BOOKINGS):
		day = monday + timedelta(days=7 * week + weekday)
		name = BOOKERS[index % len(BOOKERS)]
		rows.append(
			{
				"start": datetime.combine(day, _clock(clock)),
				"service": service,
				"specialist": specialist,
				"outcome": outcome,
				"booker": name,
				"email": name.lower().replace(" ", ".") + "@example.com",
				"phone": f"+380 67 123 45 {10 + index:02d}",
				"source": SOURCES[index % len(SOURCES)],
				"lead_days": LEAD_DAYS[index % len(LEAD_DAYS)],
				"answer": index,
			}
		)
	return rows


def holidays(monday):
	"""Two days off for the whole team: the Fridays of the second and the third week ahead."""
	return [monday + timedelta(days=7 * 2 + 4), monday + timedelta(days=7 * 3 + 4)]


def time_off(monday):
	"""Maria's training: Monday and Tuesday of the third week ahead, as `(from, to)` wall-clock times."""
	first = monday + timedelta(days=7 * 3)
	return (datetime.combine(first, time(0, 0)), datetime.combine(first + timedelta(days=1), time(23, 59)))


def demo_plan(language, today):
	"""Everything `create_demo` writes, as plain data, in the language: the texts (with the other two languages as
	translations), the schedules, the services with their questions, the specialists, the holidays and the bookings."""
	language = site_language(language)
	monday = week_start(today)
	texts = TEXTS[language]
	return {
		"language": language,
		"texts": texts,
		"translations": {code: TEXTS[code] for code in LANGUAGES if code != language},
		"monday": monday,
		"schedules": {
			"week": {"title": texts["week"], "days": {d: ("09:00", "18:00") for d in range(5)}},
			"short": {
				"title": texts["short"],
				"days": {**{d: ("09:00", "18:00") for d in range(5)}, 2: ("09:00", "14:00")},
			},
		},
		"specialists": [
			{"slug": slug, "title": title, "schedule": "short" if slug == "andriy-shevchenko" else "week"}
			for slug, title in SPECIALISTS
		],
		"services": SERVICES,
		"questions": QUESTIONS,
		"holidays": holidays(monday),
		"time_off": time_off(monday),
		"bookings": booking_rows(monday),
	}


def answer_for(plan, row):
	"""The answers `[(question key, value)]` a demo booker gave for the service of the row."""
	texts, index = plan["texts"], row["answer"]
	given = []
	for key, kind, _required in QUESTIONS[row["service"]]:
		if key == "q_discuss":
			value = texts["a_discuss"][index % 3]
		elif key == "q_length":
			value = texts["q_length_options"][index % 3]
		elif key == "q_style":
			value = texts["a_style"][index % 3]
		elif key == "q_people":
			value = texts["q_people_options"][index % 4]
		else:
			value = "1" if index % 2 else "0"
		given.append((key, value))
	return given


# --- the site part ----------------------------------------------------------------------------------------------------


def _check_manager():
	if not MANAGERS & set(frappe.get_roles()):
		frappe.throw(_("Only a System Manager or a Booking Manager can do this."), frappe.PermissionError)


def registry():
	"""What the demo made, `{"names": {doctype: [name]}, "before": {field: value}}`, or None when there is no demo."""
	raw = frappe.db.get_value(
		"DefaultValue", {"defkey": REGISTRY, "parent": "__global"}, "defvalue"
	)  # no cache
	return json.loads(raw) if raw else None


def _save(reg):
	frappe.db.set_global(REGISTRY, json.dumps(reg, default=str))
	frappe.db.commit()


def _remember(reg, doctype, name):
	reg["names"].setdefault(doctype, []).append(name)
	_save(reg)


def real_bookings():
	"""The number of bookings that are not demo bookings."""
	return frappe.db.sql("select count(*) from `tabBooking` where coalesce(staff_notes, '') != %s", MARK)[0][
		0
	]


def _insert(reg, doctype, **values):
	doc = frappe.get_doc({"doctype": doctype, **values}).insert(ignore_permissions=True)
	_remember(reg, doctype, doc.name)
	return doc


def _translations(plan, getter):
	return [
		{"language": code, "field": field, "text": text}
		for code, texts in plan["translations"].items()
		for field, text in getter(texts)
		if text
	]


def create_demo(prefix="", force=False, language=None, today=None, now=None):
	"""Make the demo business. Idempotent (a second call does nothing); refuses a site that has real bookings unless
	`force`. Sends no mail. Returns `{"status": "created" | "exists" | "refused", ...}`."""
	_check_manager()
	if registry():
		return {"status": "exists"}
	count = real_bookings()
	if count and not force:
		return {"status": "refused", "bookings": count}
	from datetime import timezone

	today = today or frappe.utils.getdate()
	now = now or datetime.now(timezone.utc)
	language = language or site_language(frappe.db.get_single_value("System Settings", "language"))
	plan = demo_plan(language, today)
	reg = {"names": {}, "before": {}}
	_save(reg)
	frappe.flags.foss_booking_no_mail = True
	try:
		_make_all(reg, plan, prefix, now)
	except Exception:
		frappe.db.rollback()
		remove_demo()
		raise
	finally:
		frappe.flags.foss_booking_no_mail = False
	return {"status": "created", "bookings": len(reg["names"].get("Booking", []))}


def _make_all(reg, plan, prefix, now):
	texts = plan["texts"]
	_settings(reg, plan)
	questions = {}
	for key in dict.fromkeys(key for rows in QUESTIONS.values() for key, _kind, _required in rows):
		kind = next(k for rows in QUESTIONS.values() for name, k, _required in rows if name == key)
		doc = _insert(
			reg,
			"Booking Question",
			label=texts[key],
			field_type=kind,
			required=0,
			options="\n".join(texts.get(key + "_options", ())),
			translations=_translations(plan, lambda t, key=key: [("label", t[key])]),
		)
		questions[key] = doc.name
	from foss_booking.rules import WEEKDAYS

	zone = frappe.db.get_single_value("Booking Settings", "business_time_zone") or ZONE
	schedules = {}
	for key, spec in plan["schedules"].items():
		doc = _insert(
			reg,
			"Booking Availability Schedule",
			title=spec["title"],
			time_zone=zone,
			weekly=[
				{"weekday": WEEKDAYS[day], "from_time": start, "to_time": end}
				for day, (start, end) in sorted(spec["days"].items())
			],
			closed_days=[{"date": day, "reason": texts["holiday"]} for day in plan["holidays"]],
		)
		schedules[key] = doc.name
	people = {}
	for person in plan["specialists"]:
		extra = {}
		if person["slug"] == "maria-bondar":
			first, last = plan["time_off"]
			extra["time_off"] = [
				{"from_datetime": first, "to_datetime": last, "all_day": 1, "reason": texts["time_off"]}
			]
		doc = _insert(
			reg,
			"Booking Specialist",
			title=person["title"],
			slug=prefix + person["slug"],
			schedule=schedules[person["schedule"]],
			capacity=1,
			active=1,
			**extra,
		)
		people[person["slug"]] = doc.name
	currency = "UAH" if frappe.db.exists("Currency", "UAH") else None
	events = {}
	for key, (minutes, step, after, price, mode, team) in SERVICES.items():
		title, description = texts[key]
		doc = _insert(
			reg,
			"Booking Event Type",
			title=title,
			slug=prefix + key,
			is_published=1,
			description=description,
			duration_minutes=minutes,
			slot_step_minutes=step,
			buffer_before=0,
			buffer_after=after,
			min_notice_minutes=120,
			horizon_days=60,
			daily_limit=0,
			cancel_cutoff_hours=24,
			reschedule_cutoff_hours=12,
			location_type="In person",
			location_text=texts["place"],
			assignment=mode,
			confirm_mode="Automatic",
			price=price,
			currency=currency,
			payment_mode="None",
			specialists=[{"specialist": people[slug]} for slug in team],
			questions=[
				{"question": questions[name], "required": required}
				for name, _kind, required in QUESTIONS[key]
			],
			translations=_translations(
				plan, lambda t, key=key: [("title", t[key][0]), ("description", t[key][1])]
			),
		)
		events[key] = doc.name
	_bookings(reg, plan, events, people, questions, zone, now)


def _settings(reg, plan):
	texts = plan["texts"]
	settings = frappe.get_doc("Booking Settings")
	fields = {
		"business_name": texts["business"],
		"brand_colour": "#1d6f7a",
		"consent_text": texts["consent"],
		"default_language": plan["language"],
		"footer_text_en": TEXTS["en"]["footer"],
		"footer_text_uk": TEXTS["uk"]["footer"],
		"footer_text_ru": TEXTS["ru"]["footer"],
	}
	if not settings.business_time_zone:
		fields["business_time_zone"] = ZONE
	if not settings.contact_email:
		fields["contact_email"] = "hello@example.com"
	reg["before"] = {key: settings.get(key) for key in fields}
	reg["before_offered"] = [row.language for row in settings.languages_offered]
	reg["before_translations"] = [
		{"language": row.language, "field": row.field, "text": row.text} for row in settings.translations
	]
	for code, other in plan["translations"].items():
		settings.append("translations", {"language": code, "field": "consent_text", "text": other["consent"]})
	for key, value in fields.items():
		settings.set(key, value)
	if not settings.languages_offered:
		for code in LANGUAGES:
			settings.append("languages_offered", {"language": code})
	settings.save(ignore_permissions=True)
	frappe.db.commit()


def _bookings(reg, plan, events, people, questions, zone, now):
	from foss_booking.booking_core import cells, logic, service
	from foss_booking.engine.tz import first_instant, load_zone

	salt = service._salt()
	tz = load_zone(zone)
	for row in sorted(plan["bookings"], key=lambda r: r["start"]):
		start = first_instant(tz, row["start"])
		booker = logic.check_booker(
			{
				"name": row["booker"],
				"email": row["email"],
				"phone": row["phone"],
				"time_zone": ZONE,
				"language": plan["language"],
				"consent": True,
			}
		)
		booker["email_hash"] = logic.email_hash(booker["email"], salt)
		answers = [{"question": questions[key], "value": value} for key, value in answer_for(plan, row)]
		specialist = people[row["specialist"]] if row["specialist"] else None
		result = cells.retry_deadlock(
			service._book_once,
			events[row["service"]],
			start,
			booker,
			specialist,
			answers,
			"Staff",
			"Desk",
			True,
			now,
		)
		name = result["name"]
		_remember(reg, "Booking", name)
		outcome = row["outcome"]
		if outcome == "done":
			service.mark_done(name, logic.COMPLETED, now=now)
		elif outcome == "noshow":
			service.mark_done(name, logic.NO_SHOW, now=now)
		elif outcome == "cancelled":
			service.cancel_booking(name, by="Staff", now=now)
		made = logic.to_db(start - timedelta(days=row["lead_days"], hours=2))
		values = {
			"staff_notes": MARK,
			"source": row["source"],
			"created_through": "Desk" if row["source"] == "Staff" else "Public",
			"created_utc": made,
			"creation": made,
		}
		if outcome == "attention":
			values.update({"status": logic.NEEDS_ATTENTION, "attention_reason": logic.TZ_RULES})
		frappe.db.set_value("Booking", name, values, update_modified=False)
		frappe.db.commit()


def remove_demo():
	"""Delete everything the demo made and put the settings back. Safe to call twice."""
	_check_manager()
	reg = registry()
	frappe.flags.foss_booking_no_mail = True
	try:
		names = list((reg or {}).get("names", {}).get("Booking", []))
		names += [
			n
			for n in frappe.get_all("Booking", filters={"staff_notes": MARK}, pluck="name")
			if n not in names
		]
		if names:
			from foss_booking.booking_core import cells

			cells.delete_cells(names)
		for name in names:
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True)
		for doctype in (
			"Booking Event Type",
			"Booking Specialist",
			"Booking Question",
			"Booking Availability Schedule",
		):
			for name in (reg or {}).get("names", {}).get(doctype, []):
				if frappe.db.exists(doctype, name):
					frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
		if reg:
			_restore(reg)
		frappe.db.delete("DefaultValue", {"defkey": REGISTRY, "parent": "__global"})
		frappe.db.commit()
	finally:
		frappe.flags.foss_booking_no_mail = False
	return {"status": "removed", "bookings": len(names)}


def _restore(reg):
	settings = frappe.get_doc("Booking Settings")
	for key, value in reg.get("before", {}).items():
		settings.set(key, value)
	settings.set("translations", reg.get("before_translations", []))
	if not reg.get("before_offered"):
		settings.set("languages_offered", [])
	settings.save(ignore_permissions=True)


def status():
	"""`{"demo": bool, "bookings": number of real bookings}` for the Desk buttons."""
	_check_manager()
	return {"demo": bool(registry()), "bookings": real_bookings()}


@frappe.whitelist(methods=["POST"])
def create_demo_data(force=0):
	"""The Desk action "Create demo data"."""
	return create_demo(force=bool(int(force or 0)))


@frappe.whitelist(methods=["POST"])
def remove_demo_data():
	"""The Desk action "Remove demo data"."""
	return remove_demo()


@frappe.whitelist(methods=["GET"])
def demo_status():
	return status()
