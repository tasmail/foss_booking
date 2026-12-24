"""Demo data (milestone M5): a believable small business for the documentation screenshots and the QA demo site.

`demo_plan` is pure: the same plan for the same language and week (no randomness, no Frappe), unit-tested. `create_demo`
and `remove_demo` need a site: they write ordinary records (marked in a registry kept in the global defaults, and the
bookings by a staff note), send no mail at all (`frappe.flags.foss_booking_no_mail`) and `remove_demo` deletes
everything they made and puts the settings back. Only a System Manager or a Booking Manager may run them, and a site
that already has real bookings is refused unless the caller says `force`. The Desk action makes the demo in a background
job (some hundred bookings do not fit one web request) and shows its progress and then its answer to the user who asked.
"""

import json
from contextlib import contextmanager
from datetime import datetime, time, timedelta

import frappe
from frappe import _

LANGUAGES = ("uk", "ru", "en")
MSG_EXISTS = "A service, a resource or a schedule named {name} already exists. The demo data was not created."
MSG_IN_USE = "Real bookings or orders use the demo services, resources or rental products. The demo data was not removed."
MSG_NO_ZONE = "Choose the business time zone in Booking Settings first."  # the demo never sets it
MSG_NO_RENTALS = "Demo data created. The rental products were not created: they need the Webshop app, which is not installed on this site."
MSG_RUNNING = "The demo data is being created or removed right now. Try again when it is done."
MSG_FAILED = "The demo data could not be created; nothing of it was kept. The reason is in the Error Log."
MSG_PROGRESS = "Creating demo data"
MARK = "[foss_booking:demo]"  # the staff note of every demo booking
REGISTRY = "foss_booking_demo"
LOCK = ":foss_booking_demo"  # after the database name: one demo run at a time per site (a MariaDB named lock)
JOB = "foss_booking_demo"  # the job id of the Desk action: queued once
EVENT = "foss_booking_demo"  # the realtime event that brings the answer of the job to the Desk
MANAGERS = frozenset({"System Manager", "Booking Manager"})
RESOURCES = (  # (address part, the name in each language)
	("olena-kovalenko", {"uk": "Олена Коваленко", "ru": "Елена Коваленко", "en": "Olena Kovalenko"}),
	("andriy-shevchenko", {"uk": "Андрій Шевченко", "ru": "Андрей Шевченко", "en": "Andriy Shevchenko"}),
	("maria-bondar", {"uk": "Марія Бондар", "ru": "Мария Бондарь", "en": "Maria Bondar"}),
)
LANGUAGE_NAMES = {
	"uk": "Українська",
	"ru": "Русский",
	"en": "English",
}  # each in its own language, never translated
BOOKERS = (  # (English, Ukrainian, Russian): the English one makes the e-mail address, the others are shown
	("Iryna Melnyk", "Ірина Мельник", "Ирина Мельник"),
	("Oleksandr Tkachenko", "Олександр Ткаченко", "Александр Ткаченко"),
	("Natalia Kravchenko", "Наталія Кравченко", "Наталья Кравченко"),
	("Dmytro Boyko", "Дмитро Бойко", "Дмитрий Бойко"),
	("Svitlana Moroz", "Світлана Мороз", "Светлана Мороз"),
	("Taras Polishchuk", "Тарас Поліщук", "Тарас Полищук"),
	("Yulia Lysenko", "Юлія Лисенко", "Юлия Лысенко"),
	("Viktor Savchenko", "Віктор Савченко", "Виктор Савченко"),
	("Kateryna Hnatiuk", "Катерина Гнатюк", "Екатерина Гнатюк"),
	("Bohdan Rudenko", "Богдан Руденко", "Богдан Руденко"),
	("Halyna Shapoval", "Галина Шаповал", "Галина Шаповал"),
	("Roman Kovalchuk", "Роман Ковальчук", "Роман Ковальчук"),
	("Oksana Vasylenko", "Оксана Василенко", "Оксана Василенко"),
	("Mykola Zhuk", "Микола Жук", "Николай Жук"),
	("Anastasia Petrenko", "Анастасія Петренко", "Анастасия Петренко"),
	("Serhiy Marchenko", "Сергій Марченко", "Сергей Марченко"),
	("Lesia Kharchenko", "Леся Харченко", "Леся Харченко"),
	("Pavlo Yarema", "Павло Ярема", "Павел Ярема"),
	("Larysa Ostapenko", "Лариса Остапенко", "Лариса Остапенко"),
	("Maksym Dubovyi", "Максим Дубовий", "Максим Дубовой"),
	("Viktoriia Sydorenko", "Вікторія Сидоренко", "Виктория Сидоренко"),
	("Ihor Fedorenko", "Ігор Федоренко", "Игорь Федоренко"),
	("Tetiana Honchar", "Тетяна Гончар", "Татьяна Гончар"),
	("Artem Kuzmenko", "Артем Кузьменко", "Артём Кузьменко"),
	("Daryna Lytvyn", "Дарина Литвин", "Дарина Литвин"),
	("Vasyl Romaniuk", "Василь Романюк", "Василий Романюк"),
	("Sofiia Danylenko", "Софія Даниленко", "София Даниленко"),
	("Yaroslav Oliinyk", "Ярослав Олійник", "Ярослав Олейник"),
	("Alina Pavlenko", "Аліна Павленко", "Алина Павленко"),
)
# (week from this week's Monday, weekday 0-4, start, service, resource or None for the team, outcome). The weeks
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
FILLER_WEEKS = (-2, -1)  # the two weeks before this one, and the days of this week before today
FILLER = {  # resource -> (service, the usual start times of an ordinary day)
	"olena-kovalenko": ("consultation", ("09:30", "10:30", "11:30", "12:30", "14:00", "15:00", "16:00")),
	"andriy-shevchenko": ("haircut", ("09:00", "10:00", "11:30", "13:00", "14:30", "16:30")),
	"maria-bondar": ("haircut", ("09:30", "10:30", "12:00", "13:30", "15:00", "17:00")),
}
SOURCES = ("Page", "Page", "Embed", "Page", "Staff", "Page", "Embed")
LEAD_DAYS = (1, 3, 6, 2, 9, 4, 12, 5)  # how long before the start a booking was made

TEXTS = {
	"en": {
		"place": "Our studio",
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
				"A small-group workshop for a team of up to five people: a practical hour with two of our people, "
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
		"place": "Наша студія",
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
				"Воркшоп для невеликої команди до п'яти людей: практична година з двома нашими співробітниками, "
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
		"place": "Наша студия",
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
				"Воркшоп для небольшой команды до пяти человек: практический час с двумя нашими сотрудниками, "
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

# the services: key -> duration, step, buffer after, price, team mode, resources
SERVICES = {
	"consultation": (30, 30, 0, 600, "Customer chooses", ("olena-kovalenko", "andriy-shevchenko")),
	"haircut": (45, 15, 10, 450, "Customer chooses", ("andriy-shevchenko", "maria-bondar")),
	"workshop": (60, 60, 0, 2400, "Collective", ("olena-kovalenko", "maria-bondar")),
}
COLOURS = {
	"consultation": "#1d6f7a",
	"haircut": "#b4621f",
	"workshop": "#6b4fa0",
}  # the colour of a service in the Desk
QUESTIONS = {  # service -> ((key, field type, required), ...)
	"consultation": (("q_discuss", "Small Text", 1),),
	"haircut": (("q_length", "Select", 1), ("q_style", "Data", 0)),
	"workshop": (("q_people", "Select", 1), ("q_invoice", "Check", 0)),
}


# --- the rental demo (only with ERPNext and Webshop): three cranes with their hourly price and price tiers ------------

TIER_FACTORS = (
	("day", 8),
	("week", 40),
	("month", 120),
)  # a day costs 8 hours, a week 40, a month 120 (tier prices)
TIER_HOURS = {
	"day": 24,
	"week": 168,
	"month": 720,
}  # the conversion factor of each tier unit to the hour unit
RENTALS = (  # key -> capacity (t), boom (m), hook height (m), hourly rate, minimum hours, units (machines)
	("crane-25", 25, 32, 30, 3500, 1, 1),
	("crane-50", 50, 45, 42, 6500, 2, 2),
	("crane-100", 100, 52, 50, 12000, 4, 1),
)
RENTAL_TEXTS = {
	"en": {
		"names": {
			"crane-25": "Mobile crane 25 t",
			"crane-50": "Mobile crane 50 t",
			"crane-100": "Mobile crane 100 t",
		},
		"description": "A mobile crane with an operator's cab, rented by the hour. Tell us where it will work.",
		"labels": ("Maximum capacity", "Boom length", "Hook height"),
		"units": ("t", "m", "m"),
		"machine": "machine",
		"group": "Demo rental",
		"list": "Demo rental",
		"schedule": "Demo working hours",
		"site": "Rental yard",
		"uom": "Hour",
		"tier_uoms": {"day": "Day", "week": "Week", "month": "Month"},
	},
	"uk": {
		"names": {"crane-25": "Автокран 25 т", "crane-50": "Автокран 50 т", "crane-100": "Автокран 100 т"},
		"description": "Автокран з кабіною оператора, оренда погодинно. Вкажіть, де він працюватиме.",
		"labels": ("Вантажопідйомність", "Довжина стріли", "Висота підйому гака"),
		"units": ("т", "м", "м"),
		"machine": "машина",
		"group": "Демо оренда",
		"list": "Демо оренда",
		"schedule": "Демо робочі години",
		"site": "Майданчик оренди",
		"uom": "Hour",
		"tier_uoms": {"day": "День", "week": "Тиждень", "month": "Місяць"},
	},
	"ru": {
		"names": {"crane-25": "Автокран 25 т", "crane-50": "Автокран 50 т", "crane-100": "Автокран 100 т"},
		"description": "Автокран с кабиной оператора, аренда почасово. Укажите, где он будет работать.",
		"labels": ("Грузоподъёмность", "Длина стрелы", "Высота подъёма крюка"),
		"units": ("т", "м", "м"),
		"machine": "машина",
		"group": "Демо аренда",
		"list": "Демо аренда",
		"schedule": "Демо рабочие часы",
		"site": "Площадка аренды",
		"uom": "Hour",
		"tier_uoms": {"day": "День", "week": "Неделя", "month": "Месяц"},
	},
}
RENTAL_MAX_HOURS = 744  # 31 days, the longest rental there is: the week and month prices can be reached


def rental_plan(language):
	"""The rental demo as plain data, in the language: the cranes (names, texts, specifications, rate, tier prices of a day,
	a week and a month, minimum hours),
	their machines (the 50 t has two) and the working-hours template for the 25 t only (the others work round the clock:
	both modes are shown). Pure."""
	language = site_language(language)
	texts = RENTAL_TEXTS[language]
	cranes = []
	for key, capacity, boom, hook, rate, minimum, units in RENTALS:
		name = texts["names"][key]
		cranes.append(
			{
				"key": key,
				"title": name,
				"description": texts["description"],
				"specs": [
					(label, f"{value} {unit}")
					for label, unit, value in zip(
						texts["labels"], texts["units"], (capacity, boom, hook), strict=True
					)
				],
				"rate": rate,
				"tiers": {unit: rate * factor for unit, factor in TIER_FACTORS},
				"min_hours": minimum,
				"max_hours": RENTAL_MAX_HOURS,
				"units": [
					{
						"title": f"{name}, {texts['machine']} {number}",
						"translations": {
							code: f"{RENTAL_TEXTS[code]['names'][key]}, {RENTAL_TEXTS[code]['machine']} {number}"
							for code in LANGUAGES
							if code != language
						},
					}
					for number in range(1, units + 1)
				],
				"translations": {
					code: (
						RENTAL_TEXTS[code]["names"][key],
						RENTAL_TEXTS[code]["description"],
						RENTAL_TEXTS[code]["site"],
					)
					for code in LANGUAGES
					if code != language
				},
			}
		)
	return {
		"language": language,
		"texts": texts,
		"cranes": cranes,
		"schedule": {
			"title": texts["schedule"],
			"days": {d: ("08:00", "20:00") for d in range(5)},
			"applies_to": "crane-25",
		},
	}


def site_language(value):
	"""One of uk, ru, en for a language code of the site (`uk`, `ru-RU`, `en-US`, ...); English for anything else."""
	code = str(value or "").lower().replace("_", "-").split("-")[0]
	return code if code in LANGUAGES else "en"


def creator_language():
	"""uk, ru or en: the language of the user who runs the demo (the language set on that user, else the language of the
	site); English for any other language. The demo is made in this language, not in the one of System Settings."""
	from frappe.translate import get_user_lang

	return site_language(get_user_lang())


def week_start(today):
	"""The Monday of the week of `today`."""
	return today - timedelta(days=today.weekday())


def _clock(text):
	hours, minutes = text.split(":")
	return time(int(hours), int(minutes))


def _row(index, day, clock, service, resource, outcome, name_index=None):
	"""One demo booking as a dict (`start` is the naive wall clock of the business zone)."""
	position = index if name_index is None else name_index
	name = BOOKERS[position % len(BOOKERS)][0]  # English: `demo_plan` shows it in the language of the demo
	return {
		"start": datetime.combine(day, _clock(clock)),
		"service": service,
		"resource": resource,
		"outcome": outcome,
		"booker": name,
		"email": name.lower().replace(" ", ".") + "@example.com",
		"phone": f"+380 67 123 45 {10 + position % len(BOOKERS):02d}",
		"source": SOURCES[index % len(SOURCES)],
		"lead_days": LEAD_DAYS[index % len(LEAD_DAYS)],
		"answer": index,
	}


def _busy(row):
	"""`[(resource, start, end)]` the booking blocks, the buffer after it included (the team for a workshop)."""
	length, _step, after, _price, _mode, team = SERVICES[row["service"]]
	people = team if row["resource"] is None else (row["resource"],)
	end = row["start"] + timedelta(minutes=length + after)
	return [(slug, row["start"], end) for slug in people]


def _window(slug, weekday):
	"""The working minutes `(from, to)` of a resource on a weekday: a short Wednesday for Andriy."""
	return (540, 840) if slug == "andriy-shevchenko" and weekday == 2 else (540, 1080)


def filler_rows(monday, taken, first_index, today=None):
	"""The ordinary weeks before this one: four or five bookings a day for every resource at fixed times, leaving out a time that clashes with a booking in `taken` or is outside the working hours.
	Most are done, a few cancelled or missed, so the load of the resources is believable."""
	busy = [item for row in taken for item in _busy(row)]
	rows = []
	for week in FILLER_WEEKS + ((0,) if today else ()):  # this week too, but only its days before today
		for weekday in range(5):
			day = monday + timedelta(days=7 * week + weekday)
			if week == 0 and day >= today:
				continue
			for slug, (service, times) in FILLER.items():
				for clock in times:
					index = first_index + len(rows)
					outcome = "cancelled" if index % 17 == 5 else "noshow" if index % 41 == 9 else "done"
					row = _row(index, day, clock, service, slug, outcome)
					low, high = _window(slug, weekday)
					start_minute = row["start"].hour * 60 + row["start"].minute
					length = SERVICES[service][0]
					if start_minute < low or start_minute + length > high:
						continue
					mine = _busy(row)
					if any(a == b and s < e2 and e > s2 for (a, s, e) in mine for (b, s2, e2) in busy):
						continue
					busy += mine
					rows.append(row)
	return rows


def current_week_rows(monday, today, first_index):
	"""This week: two bookings this afternoon (the last working day when today is a weekend) and one earlier or later
	in the week, so that "today" and the day list are not empty."""
	weekend = today.weekday() >= 5
	day = monday + timedelta(days=4) if weekend else today
	outcome = "done" if weekend else "ok"
	other = monday + timedelta(days=1 if day.weekday() > 1 else 3)
	plan = (
		(day, "15:30", "haircut", "maria-bondar", outcome),
		(day, "16:30", "consultation", "olena-kovalenko", outcome),
		(other, "11:00", "consultation", "andriy-shevchenko", "done" if other < day else "ok"),
	)
	return [_row(first_index + i, d, c, s, p, o) for i, (d, c, s, p, o) in enumerate(plan)]


def booking_rows(monday, today=None):
	"""The demo bookings as dicts: `start` (naive wall clock of the business zone), `service`, `resource` (None for
	the team), `outcome`, `booker`, `email`, `phone`, `source`, `lead_days`, `answer` (index into the sample answers).
	The hand-made weeks first, then this week, then the ordinary days before today."""
	rows = [
		_row(index, monday + timedelta(days=7 * week + weekday), clock, service, resource, outcome)
		for index, (week, weekday, clock, service, resource, outcome) in enumerate(BOOKINGS)
	]
	if today is not None:
		rows += current_week_rows(monday, today, len(rows))
	rows += filler_rows(monday, rows, len(rows), today)
	return rows


def holidays(monday):
	"""Two days off for the whole team: the Fridays of the second and the third week ahead."""
	return [monday + timedelta(days=7 * 2 + 4), monday + timedelta(days=7 * 3 + 4)]


def time_off(monday):
	"""Maria's training: Monday and Tuesday of the third week ahead, as `(from, to)` wall-clock times."""
	first = monday + timedelta(days=7 * 3)
	return (datetime.combine(first, time(0, 0)), datetime.combine(first + timedelta(days=1), time(23, 59)))


def booker_name(english, language):
	"""The name of a demo booker in the language (Cyrillic for uk and ru); `english` is the one `booking_rows` made."""
	names = next(row for row in BOOKERS if row[0] == english)
	return names[("en", "uk", "ru").index(language)]


def demo_plan(language, today):
	"""Everything `create_demo` writes, as plain data, in the language: the texts (with the other two languages as
	translations), the schedules, the services with their questions, the resources, the holidays and the bookings."""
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
		"resources": [
			{
				"slug": slug,
				"title": names[language],
				"translations": {code: name for code, name in names.items() if code != language},
				"schedule": "short" if slug == "andriy-shevchenko" else "week",
				"picture": f"avatar-{slug}",
			}
			for slug, names in RESOURCES
		],
		"services": SERVICES,
		"pictures": {key: f"service-{key}" for key in SERVICES},  # the drawn picture of each service
		"questions": QUESTIONS,
		"holidays": holidays(monday),
		"time_off": time_off(monday),
		"bookings": [
			{**row, "booker": booker_name(row["booker"], language)} for row in booking_rows(monday, today)
		],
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
	"""Write the registry and commit. Only the first write goes through `set_global`: it clears the whole cache of the
	site, so a call per demo record (several hundred) cost a rebuild of that cache each time, minutes on a busy site.
	The registry is read from the table (`registry`), never from that cache, so later writes update the row in place."""
	value = json.dumps(reg, default=str)
	where = {"defkey": REGISTRY, "parent": "__global"}
	if frappe.db.exists("DefaultValue", where):
		frappe.db.set_value("DefaultValue", where, "defvalue", value, update_modified=False)
	else:
		frappe.db.set_global(REGISTRY, value)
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


def _offer_fields(texts, key):
	"""The translated fields of a service, in the language of `texts`: the place too, as the mails print it."""
	return [("title", texts[key][0]), ("description", texts[key][1]), ("location_text", texts["place"])]


def _conflicts(plan, prefix):
	"""The address part or the title of a real record that the demo would collide with, or None."""
	for slug, _title in RESOURCES:
		if frappe.db.exists("Booking Resource", {"slug": prefix + slug}) or frappe.db.exists(
			"Booking Resource", prefix + slug
		):
			return prefix + slug
	for key in SERVICES:
		if frappe.db.exists("Booking Offer", {"slug": prefix + key}) or frappe.db.exists(
			"Booking Offer", prefix + key
		):
			return prefix + key
	for key in plan["schedules"]:
		title = plan["schedules"][key]["title"]
		if frappe.db.exists("Booking Availability Schedule", title):
			return title
	return None


def rentals_available():
	"""The rental demo needs ERPNext (Items, prices) and Webshop (the product pages); without both it is skipped."""
	apps = frappe.get_installed_apps()
	return "erpnext" in apps and "webshop" in apps


def item_code(prefix, key):
	return f"{prefix.upper()}DEMO-{key.upper()}"


@contextmanager
def _alone():
	"""True while this connection holds the demo lock of the site, False when another process holds it (it is making or
	removing the demo). The lock belongs to the database connection, so a killed worker frees it at once."""
	got = frappe.db.sql("select get_lock(concat(database(), %s), 0)", (LOCK,))[0][0]
	try:
		yield bool(got)
	finally:
		if got:
			frappe.db.sql("select release_lock(concat(database(), %s))", (LOCK,))


def _queued():
	"""The job of the Desk action waits in the queue or runs."""
	from frappe.utils.background_jobs import is_job_enqueued

	return is_job_enqueued(JOB)


def running():
	"""The demo is being made or removed right now, or the job that makes it waits in the queue."""
	if _queued():
		return True
	return bool(frappe.db.sql("select is_used_lock(concat(database(), %s))", (LOCK,))[0][0])


def create_demo(prefix="", force=False, language=None, today=None, now=None, progress=None, queue=False):
	"""Make the demo business, all or nothing, in `language` (default: the language of the user who runs it, see
	`creator_language`). Idempotent (a finished demo answers "exists"); a demo that a killed run left half-made (its
	registry still says `building` and no run holds the lock) is removed and made again. Refuses a site that has real
	bookings unless `force`, and a site that already has a service, a resource or a schedule with the same address
	part or title (it never touches that record). Sends no mail. `progress(done, total)` is called while the bookings
	are written; with `queue` the checks run here and the making is left to the background job of the Desk action.
	Returns `{"status": "created" | "queued" | "running" | "exists" | "refused", ...}`; a refusal carries a translated
	`message`."""
	_check_manager()
	with _alone() as alone:
		if not alone:
			return {"status": "running", "message": _(MSG_RUNNING)}
		reg = registry()
		if reg and not reg.get("building"):
			return {"status": "exists"}
		if reg:  # half-made by a run that was killed: nothing holds the lock any more
			count = _in_use(reg)
			if count:  # its services were published: a real booking or order on them is never orphaned
				return {"status": "refused", "reason": "in_use", "bookings": count, "message": _(MSG_IN_USE)}
			frappe.flags.foss_booking_no_mail = True
			try:
				_remove(reg)
			finally:
				frappe.flags.foss_booking_no_mail = False
		return _create(prefix, force, language, today, now, progress, queue)


def _create(prefix, force, language, today, now, progress, queue):
	if not frappe.db.get_single_value("Booking Settings", "business_time_zone"):
		return {"status": "refused", "reason": "zone", "message": _(MSG_NO_ZONE)}
	count = real_bookings()
	if count and not force:
		return {"status": "refused", "reason": "bookings", "bookings": count}
	from datetime import timezone

	today = today or frappe.utils.getdate()
	now = now or datetime.now(timezone.utc)
	language = site_language(language) if language else creator_language()
	plan = demo_plan(language, today)
	taken = _conflicts(plan, prefix)
	rentals = rentals_available()
	rplan = rental_plan(language) if rentals else None
	if rplan:
		from foss_booking import demo_rentals

		taken = taken or demo_rentals.conflicts(rplan, prefix)
	if taken:
		return {"status": "refused", "reason": "exists", "message": _(MSG_EXISTS).format(name=taken)}
	if queue:
		frappe.enqueue(
			"foss_booking.demo.create_in_background",
			queue="long",
			job_id=JOB,
			deduplicate=True,
			enqueue_after_commit=True,  # after the lock is released: the job takes it
			force=force,
			language=language,
		)
		return {"status": "queued"}
	reg = {"names": {}, "before": {}, "started": str(frappe.utils.now_datetime()), "building": True}
	_save(reg)
	frappe.flags.foss_booking_no_mail = True
	try:
		_make_all(reg, plan, prefix, now, rplan, progress)
		del reg["building"]
		_save(reg)
	except (
		frappe.DuplicateEntryError,
		frappe.UniqueValidationError,
	) as error:  # a record made since the check: nothing partial stays
		frappe.db.rollback()
		_remove(reg)
		name = str(error.args[1]) if len(error.args) > 1 else ""
		return {"status": "refused", "reason": "exists", "message": _(MSG_EXISTS).format(name=name[:60])}
	except Exception:
		frappe.db.rollback()
		_remove(reg)
		raise
	finally:
		frappe.flags.foss_booking_no_mail = False
	answer = {
		"status": "created",
		"bookings": len(reg["names"].get("Booking", [])),
		"rentals": len(rplan["cranes"]) if rplan else 0,
		"rentals_skipped": not rentals,
	}
	if not rentals:
		answer["message"] = _(MSG_NO_RENTALS)
	return answer


def _make_all(reg, plan, prefix, now, rplan=None, progress=None):
	from foss_booking import demo_rentals

	texts = plan["texts"]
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

	zone = frappe.db.get_single_value("Booking Settings", "business_time_zone")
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
	for person in plan["resources"]:
		extra = {}
		if person["slug"] == "maria-bondar":
			first, last = plan["time_off"]
			extra["time_off"] = [
				{"from_datetime": first, "to_datetime": last, "all_day": 1, "reason": texts["time_off"]}
			]
		doc = _insert(
			reg,
			"Booking Resource",
			title=person["title"],
			slug=prefix + person["slug"],
			photo=demo_rentals.picture(reg, person["picture"]),
			schedule=schedules[person["schedule"]],
			capacity=1,
			active=1,
			translations=[
				{"language": code, "field": "title", "text": text}
				for code, text in person["translations"].items()
			],
			**extra,
		)
		people[person["slug"]] = doc.name
	currency = "UAH" if frappe.db.exists("Currency", "UAH") else None
	events = {}
	for key, (minutes, step, after, price, mode, team) in SERVICES.items():
		title, description = texts[key]
		doc = _insert(
			reg,
			"Booking Offer",
			title=title,
			slug=prefix + key,
			is_published=1,
			color=COLOURS[key],
			image=demo_rentals.picture(reg, plan["pictures"][key]),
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
			resources=[{"resource": people[slug]} for slug in team],
			questions=[
				{"question": questions[name], "required": required}
				for name, _kind, required in QUESTIONS[key]
			],
			translations=_translations(plan, lambda t, key=key: _offer_fields(t, key)),
		)
		events[key] = doc.name
	if rplan:
		demo_rentals.make(reg, rplan, prefix, zone, currency)
	_bookings(reg, plan, events, people, questions, zone, now, progress)


def _settings_versions():
	return frappe.get_all("Version", filters={"ref_doctype": "Booking Settings"}, pluck="name")


def _bookings(reg, plan, events, people, questions, zone, now, progress=None):
	from foss_booking.booking_core import cells, logic, service
	from foss_booking.engine.tz import first_instant, load_zone

	salt = service._salt()
	tz = load_zone(zone)
	total = len(plan["bookings"])
	for done, row in enumerate(sorted(plan["bookings"], key=lambda r: r["start"])):
		if progress and done % 10 == 0:
			progress(done, total)
		start = first_instant(tz, row["start"])
		booker = logic.check_booker(
			{
				"name": row["booker"],
				"email": row["email"],
				"phone": row["phone"],
				"time_zone": zone,
				"language": plan["language"],
				"consent": True,
			}
		)
		booker["email_hash"] = logic.email_hash(booker["email"], salt)
		answers = [{"question": questions[key], "value": value} for key, value in answer_for(plan, row)]
		resource = people[row["resource"]] if row["resource"] else None
		result = cells.retry_deadlock(
			service._book_once,
			events[row["service"]],
			start,
			booker,
			resource,
			answers,
			"Staff",
			"Desk",
			True,
			now,
		)
		name = result["name"]
		_remember(reg, "Booking", name)
		outcome = row["outcome"]
		finished = {"done": logic.COMPLETED, "noshow": logic.NO_SHOW}.get(outcome)
		if finished:  # what `service.mark_done` does, without the document save that makes it slow in bulk
			cells.delete_cells([name])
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
		if finished:
			values["status"] = finished
		if outcome == "attention":
			values.update({"status": logic.NEEDS_ATTENTION, "attention_reason": logic.TZ_RULES})
		frappe.db.set_value("Booking", name, values, update_modified=False)
		frappe.db.commit()
	if progress:
		progress(total, total)


def _in_use(reg):
	"""How many real bookings (not marked as demo) use a demo service or a demo resource."""
	events = reg.get("names", {}).get("Booking Offer", [])
	people = reg.get("names", {}).get("Booking Resource", [])
	if not events and not people:
		return 0
	from foss_booking import demo_rentals

	orders = demo_rentals.orders_of(reg.get("names", {}).get("Item", []))
	marks = {"mark": MARK, "events": tuple(events) or ("",), "people": tuple(people) or ("",)}
	bookings = frappe.db.sql(
		"""select count(distinct b.name) from `tabBooking` b
		where coalesce(b.staff_notes, '') != %(mark)s and (b.offer in %(events)s or b.resource in %(people)s
			or exists (select 1 from `tabBooking Resource Row` r where r.parent = b.name and r.resource in %(people)s))""",
		marks,
	)[0][0]
	return bookings + orders


def remove_demo():
	"""Delete everything the demo made and put the settings back; safe to call twice. Refused (nothing deleted) while a
	real booking uses a demo service or resource. Deletes by the registry and the marker, never by a name, and leaves
	no copy behind (no Deleted Document, no Version, no Comment)."""
	_check_manager()
	with _alone() as alone:
		if not alone or _queued():
			return {"status": "refused", "reason": "running", "message": _(MSG_RUNNING)}
		reg = registry()
		count = _in_use(reg or {})
		if count:
			return {"status": "refused", "reason": "in_use", "bookings": count, "message": _(MSG_IN_USE)}
		frappe.flags.foss_booking_no_mail = True
		try:
			removed = _remove(reg or {})
		finally:
			frappe.flags.foss_booking_no_mail = False
		return {"status": "removed", "bookings": removed}


def _remove(reg):
	names = list(reg.get("names", {}).get("Booking", []))
	names += [
		n for n in frappe.get_all("Booking", filters={"staff_notes": MARK}, pluck="name") if n not in names
	]
	if names:
		from foss_booking.booking_core import cells

		cells.delete_cells(names)
	for name in names:
		frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
	_detach_real_files(reg)
	for doctype in (
		"Website Item",
		"Item Price",
		"Item",
		"Booking Offer",
		"Booking Resource",
		"Booking Question",
		"Booking Availability Schedule",
	):
		for name in reg.get("names", {}).get(doctype, []):
			if frappe.db.exists(doctype, name):
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True, delete_permanently=True)
	if reg.get("before"):
		seen = set(_settings_versions())
		_restore(reg)
		reg["settings_versions"] = [*reg.get("settings_versions", []), *set(_settings_versions()) - seen]
	for doctype in (
		"Price List",
		"Item Group",
		"File",
	):  # after the settings are back: nothing points to them any more
		for name in reg.get("names", {}).get(doctype, []):
			if frappe.db.exists(doctype, name):
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True, delete_permanently=True)
	_remove_unit(reg)
	_forget(reg, names)
	frappe.db.delete("DefaultValue", {"defkey": REGISTRY, "parent": "__global"})
	frappe.db.commit()
	return len(names)


def _detach_real_files(reg):
	"""Frappe gives the demo picture the address of an existing File with the same content and attaches the first
	unattached File with that address to the demo record: that may be the owner's own File. Deleting the record would
	delete it (row and file), so every File attached to a demo Item, Website Item, service or resource that is older
	than the demo is detached first and stays as it was."""
	started = reg.get("started")
	for doctype in ("Item", "Website Item", "Booking Offer", "Booking Resource"):
		names = reg.get("names", {}).get(doctype)
		if started and names:
			frappe.db.set_value(
				"File",
				{
					"attached_to_doctype": doctype,
					"attached_to_name": ["in", names],
					"creation": ["<", started],
				},
				{"attached_to_doctype": None, "attached_to_name": None, "attached_to_field": None},
				update_modified=False,
			)


def _remove_unit(reg):
	"""The time unit the demo made and its 1 = 1 Hour conversion: both go, or both stay when a real record uses the unit
	by now (it is the site's own then)."""
	names = reg.get("names", {})
	frappe.db.savepoint("foss_booking_demo_unit")
	for name in names.get("UOM Conversion Factor", []):
		if frappe.db.exists("UOM Conversion Factor", name):
			frappe.delete_doc(
				"UOM Conversion Factor", name, force=True, ignore_permissions=True, delete_permanently=True
			)
	for name in names.get("UOM", []):
		if frappe.db.exists("UOM", name) and not _delete_unless_used("UOM", name):
			frappe.db.rollback(save_point="foss_booking_demo_unit")
			return


def _delete_unless_used(doctype, name):
	"""Delete a record the demo made unless a real record links to it by now; False when it stays."""
	log = frappe.local.message_log
	size = len(log)
	try:
		frappe.delete_doc(doctype, name, ignore_permissions=True, delete_permanently=True)
	except frappe.LinkExistsError:  # the expected answer, not a message for the person who removes the demo
		del log[size:]
		return False
	return True


def _forget(reg, bookings):
	"""The Version and Comment rows of the demo records and of the settings the demo changed."""
	named = {"Booking": bookings, **{d: n for d, n in reg.get("names", {}).items() if d != "Booking"}}
	for doctype, docnames in named.items():
		if docnames:
			frappe.db.delete("Version", {"ref_doctype": doctype, "docname": ["in", docnames]})
			frappe.db.delete("Comment", {"reference_doctype": doctype, "reference_name": ["in", docnames]})
			frappe.db.delete(  # the "Deleted" comment of some doctypes (Item, Price List) names the record in its subject
				"Comment",
				{
					"comment_type": "Deleted",
					"reference_doctype": doctype,
					"subject": ["in", [f"{doctype} {name}" for name in docnames]],
				},
			)
			frappe.db.delete(
				"Deleted Document", {"deleted_doctype": doctype, "deleted_name": ["in", docnames]}
			)
	if reg.get("settings_versions"):
		frappe.db.delete("Version", {"name": ["in", reg["settings_versions"]]})


def _restore(reg):
	"""Put back the settings the demo changed: today only an empty `rental_price_list`. A registry made by an earlier
	version of the demo also holds the look fields, the translations and the offered languages it wrote: they are put
	back too, and only then (a registry without them never touches the owner's rows). The price list is put back the way
	it was set, without saving the whole form (a site whose settings do not validate yet, such as one with no offered
	language, can still remove the demo)."""
	if "before_translations" not in reg and "before_offered" not in reg:
		for key, value in reg.get("before", {}).items():
			frappe.db.set_single_value("Booking Settings", key, value)
		frappe.clear_cache(doctype="Booking Settings")
		return
	settings = frappe.get_doc("Booking Settings")
	for key, value in reg.get("before", {}).items():
		settings.set(key, value)
	if "before_translations" in reg:
		settings.set("translations", reg["before_translations"])
	if "before_offered" in reg and not reg["before_offered"]:
		settings.set("languages_offered", [])
	settings.save(ignore_permissions=True)


def status():
	"""`{"demo": bool, "running": bool, "bookings": number of real bookings, "language", "language_name"}` for the Desk
	buttons and the scripts that wait for the job: `demo` is a finished demo (a half-made one is not), `running` a demo
	being made or removed now; the language is the one a demo made now would have."""
	_check_manager()
	language = creator_language()
	reg = registry()
	return {
		"demo": bool(reg) and not reg.get("building"),
		"running": running(),
		"bookings": real_bookings(),
		"language": language,
		"language_name": LANGUAGE_NAMES[language],
	}


def _flag(value):
	"""`True` for 1, "1", "true" ...; `False` for 0, "", None ...; `None` for anything else (refused, never an error)."""
	text = str(value if value is not None else "").strip().lower()
	if text in ("1", "true", "yes", "on"):
		return True
	return False if text in ("", "0", "false", "no", "off", "none") else None


@frappe.whitelist(methods=["POST"])
def create_demo_data(force=0):
	"""The Desk action "Create demo data": the checks answer at once ("refused", "exists"), the making is a background
	job ("queued"; "running" while one is queued or runs). The job sends its answer to the user as the realtime event
	`EVENT`; `demo_status` tells a script when it is done."""
	forced = _flag(force)
	if forced is None:
		return {"status": "refused", "reason": "force", "message": _("The confirmation was not understood.")}
	_check_manager()
	if _queued():
		return {"status": "running", "message": _(MSG_RUNNING)}
	return create_demo(force=forced, language=creator_language(), queue=True)


def create_in_background(force, language):
	"""The job of the Desk action: makes the demo with a progress bar, then sends the answer (or the failure) to the
	user who asked. A failure leaves nothing behind (`create_demo`) and is raised, so the job and the Error Log show it."""
	from frappe.translate import get_user_lang

	user = frappe.session.user
	frappe.local.lang = get_user_lang(user)  # the answer and the progress title in the language of that user

	def progress(done, total):
		frappe.publish_progress(done * 100 / total, title=_(MSG_PROGRESS))

	try:
		answer = create_demo(force=force, language=language, progress=progress)
	except Exception:
		frappe.publish_realtime(EVENT, {"status": "failed", "message": _(MSG_FAILED)}, user=user)
		raise
	frappe.publish_realtime(EVENT, answer, user=user)


@frappe.whitelist(methods=["POST"])
def remove_demo_data():
	"""The Desk action "Remove demo data"."""
	return remove_demo()


@frappe.whitelist(methods=["GET"])
def demo_status():
	return status()
