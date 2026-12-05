"""The fixed words of the booking values in Ukrainian, Russian and English (labels of the booking summary, button
labels of the shipped mail templates, the cancel and reschedule policy, durations, month and day names) and the date
helpers that use them. Pure: standard library and the engine only. The mails, the print formats and the pages show
the same date format; the mail texts themselves are Email Template records (`notify/templates.py`)."""

from foss_booking.engine.tz import UTC, resolve_zone

STRINGS = {
	"uk": {
		"open_address": "Якщо кнопка не працює, відкрийте цю адресу:",
		"button": {
			"confirm": "Підтвердити адресу",
			"manage": "Керувати записом",
			"cancel": "Скасувати запис",
			"reschedule": "Перенести запис",
			"export": "Завантажити дані",
			"erase": "Підтвердити видалення",
			"desk": "Відкрити в системі",
		},
		"label": {
			"service": "Послуга",
			"resource": "Ресурс",
			"resources": "Ресурси",
			"machine": "Техніка",
			"when": "Дата й час",
			"when_business": "Час у нашому поясі",
			"duration": "Тривалість",
			"place": "Місце проведення",
			"number": "Номер запису",
			"from": "Від",
			"until": "До",
			"billed": "До оплати, год",
			"total": "Сума (без ПДВ)",
			"decide_by": "Рішення до",
		},
		"minutes": "{n} хв",
		"days": "{n} дн",
		"hours": "{n} год",
		"policy_same": "Ви можете скасувати або перенести запис не пізніше ніж за {n} год до початку.",
		"policy_same_zero": "Ви можете скасувати або перенести запис до початку.",
		"policy_diff": "Можна {cancel}, {move} до початку.",
		"cancel_until": "скасувати будь-коли",
		"cancel_up_to": "скасувати за {n} год",
		"move_until": "перенести будь-коли",
		"move_up_to": "перенести за {n} год",
		"months": [
			"січня",
			"лютого",
			"березня",
			"квітня",
			"травня",
			"червня",
			"липня",
			"серпня",
			"вересня",
			"жовтня",
			"листопада",
			"грудня",
		],
		"weekdays": ["понеділок", "вівторок", "середа", "четвер", "пʼятниця", "субота", "неділя"],
	},
	"ru": {
		"open_address": "Если кнопка не работает, откройте этот адрес:",
		"button": {
			"confirm": "Подтвердить адрес",
			"manage": "Управлять записью",
			"cancel": "Отменить запись",
			"reschedule": "Перенести запись",
			"export": "Скачать данные",
			"erase": "Подтвердить удаление",
			"desk": "Открыть в системе",
		},
		"label": {
			"service": "Услуга",
			"resource": "Ресурс",
			"resources": "Ресурсы",
			"machine": "Техника",
			"when": "Дата и время",
			"when_business": "Время в нашем поясе",
			"duration": "Длительность",
			"place": "Место проведения",
			"number": "Номер записи",
			"from": "С",
			"until": "До",
			"billed": "К оплате, ч",
			"total": "Сумма (без НДС)",
			"decide_by": "Решение до",
		},
		"minutes": "{n} мин",
		"days": "{n} дн",
		"hours": "{n} ч",
		"policy_same": "Вы можете отменить или перенести запись не позднее чем за {n} ч до начала.",
		"policy_same_zero": "Вы можете отменить или перенести запись до начала.",
		"policy_diff": "Можно {cancel}, {move} до начала.",
		"cancel_until": "отменить в любое время",
		"cancel_up_to": "отменить за {n} ч",
		"move_until": "перенести в любое время",
		"move_up_to": "перенести за {n} ч",
		"months": [
			"января",
			"февраля",
			"марта",
			"апреля",
			"мая",
			"июня",
			"июля",
			"августа",
			"сентября",
			"октября",
			"ноября",
			"декабря",
		],
		"weekdays": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"],
	},
	"en": {
		"open_address": "If the button does not work, open this address:",
		"button": {
			"confirm": "Confirm e-mail address",
			"manage": "Manage booking",
			"cancel": "Cancel booking",
			"reschedule": "Reschedule booking",
			"export": "Download my data",
			"erase": "Confirm deletion",
			"desk": "Open in the Desk",
		},
		"label": {
			"service": "Service",
			"resource": "Resource",
			"resources": "Resources",
			"machine": "Machine",
			"when": "Date and time",
			"when_business": "Time in our zone",
			"duration": "Duration",
			"place": "Place",
			"number": "Booking number",
			"from": "From",
			"until": "Until",
			"billed": "Billed hours",
			"total": "Total (without VAT)",
			"decide_by": "Decide by",
		},
		"minutes": "{n} min",
		"days": "{n} d",
		"hours": "{n} h",
		"policy_same": "You can cancel or reschedule up to {n} h before the start.",
		"policy_same_zero": "You can cancel or reschedule until the booking starts.",
		"policy_diff": "You can {cancel} and {move}.",
		"cancel_until": "cancel until the booking starts",
		"cancel_up_to": "cancel up to {n} h before the start",
		"move_until": "reschedule until the booking starts",
		"move_up_to": "reschedule up to {n} h before the start",
		"months": [
			"January",
			"February",
			"March",
			"April",
			"May",
			"June",
			"July",
			"August",
			"September",
			"October",
			"November",
			"December",
		],
		"weekdays": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
	},
}


def words(language):
	return STRINGS.get(language) or STRINGS["en"]


def duration_phrase(minutes, text):
	"""The length of a booking in words of `text` (one language of `STRINGS`): `90 min` below a day, as ever; from a
	day on `2 d 3 h` or `3 d` (a rental can last days)."""
	if minutes < 1440:
		return text["minutes"].format(n=minutes)
	days, rest = divmod(minutes, 1440)
	hours, minutes = divmod(rest, 60)
	parts = [text["days"].format(n=days)]
	if hours:
		parts.append(text["hours"].format(n=hours))
	if minutes:
		parts.append(text["minutes"].format(n=minutes))
	return " ".join(parts)


def zone_label(zone, instant):
	"""A friendly name of a zone at an instant, never the raw IANA id: the city and the UTC offset, `London, UTC+0`,
	`Kyiv, UTC+2`, `Kolkata, UTC+5:30`; `UTC` for UTC; the offset alone (`UTC-5`) for an `Etc/` zone."""
	if zone.key == "UTC":
		return "UTC"
	minutes = int(instant.astimezone(zone).utcoffset().total_seconds() // 60)
	sign, minutes = ("+" if minutes >= 0 else "-"), abs(minutes)
	offset = f"UTC{sign}{minutes // 60}" + (f":{minutes % 60:02d}" if minutes % 60 else "")
	if zone.key.startswith(
		"Etc/"
	):  # `Etc/GMT+5` is a fixed offset, not a place: the offset alone is the label
		return offset if minutes else "UTC"
	return f"{zone.key.rsplit('/', 1)[-1].replace('_', ' ')}, {offset}"


def format_day(day, language):
	"""`Monday, 1 March 2027` in the language."""
	text = words(language)
	return f"{text['weekdays'][day.weekday()]}, {day.day} {text['months'][day.month - 1]} {day.year}"


def format_when(instant, zone_name, fallback, language):
	"""`Monday, 1 March 2027, 14:00 (Kyiv, UTC+2)` in the language: the ONE date format of a mail, a slip and a list;
	the fallback zone when the name is unknown."""
	zone = resolve_zone(zone_name, fallback)
	local = instant.astimezone(zone)
	return f"{format_day(local.date(), language)}, {local:%H:%M} ({zone_label(zone, instant)})"


def _wall(instant, zone_name, fallback):
	return instant.astimezone(resolve_zone(zone_name, fallback)).strftime("%Y-%m-%d %H:%M")


def policy_line(language, cancel_hours, move_hours):
	"""The cancel and reschedule line from the cutoffs of the service; empty when they are not known."""
	if cancel_hours is None or move_hours is None:
		return ""
	text = words(language)
	cancel_hours, move_hours = int(cancel_hours), int(move_hours)
	if cancel_hours == move_hours:
		if not cancel_hours:
			return text["policy_same_zero"]
		return text["policy_same"].format(n=cancel_hours)
	cancel = text["cancel_up_to"].format(n=cancel_hours) if cancel_hours else text["cancel_until"]
	move = text["move_up_to"].format(n=move_hours) if move_hours else text["move_until"]
	return text["policy_diff"].format(cancel=cancel, move=move)


def summary_rows(
	language,
	*,
	service,
	resources,
	start,
	end,
	booker_zone,
	business_zone,
	duration_minutes=0,
	place="",
	video_link="",
	number="",
	rental=False,
	billed_hours=0,
	total_text="",
	decide_by=None,
):
	"""The rows `(label, value, href)` of the booking summary of a mail, in the language: the service, the resources
	(a rental's unit is a machine), the time in the booker's zone (and in the business zone when the wall time
	differs), the length, the place (a link only for an https video room), for the owner of a rental the billed hours,
	the total and the decision deadline, and the booking number. `start`, `end`, `decide_by` are aware."""
	label = words(language)["label"]
	rows = []
	if service:
		rows.append((label["service"], service, ""))
	names = [name for name in resources if name]
	if names:
		key = "machine" if rental else "resource" if len(names) == 1 else "resources"
		rows.append((label[key], ", ".join(names), ""))
	fallback = business_zone or "UTC"
	start = start.astimezone(UTC)
	mine = booker_zone or fallback
	rows.append((label["from" if rental else "when"], format_when(start, mine, fallback, language), ""))
	if rental:
		rows.append((label["until"], format_when(end.astimezone(UTC), mine, fallback, language), ""))
	if business_zone and _wall(start, mine, fallback) != _wall(start, fallback, fallback):
		rows.append((label["when_business"], format_when(start, fallback, fallback, language), ""))
	if duration_minutes:
		rows.append((label["duration"], duration_phrase(duration_minutes, words(language)), ""))
	if place:
		link = video_link if video_link.startswith("https://") else ""
		rows.append((label["place"], place, link if link == place else ""))
	if rental and billed_hours:
		rows.append((label["billed"], str(billed_hours), ""))
	if rental and total_text:
		rows.append((label["total"], total_text, ""))
	if rental and decide_by:
		rows.append(
			(label["decide_by"], format_when(decide_by.astimezone(UTC), fallback, fallback, language), "")
		)
	if number:
		rows.append((label["number"], number, ""))
	return rows
