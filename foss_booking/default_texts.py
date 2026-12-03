"""Default e-mail texts in Ukrainian, Russian and English, nine kinds each (plan 1.2 and 5). Pure data.

The owner edits them in Booking Settings; the installer adds only the missing (kind, language) pairs, so an edit is
never overwritten. Placeholders are Jinja variables filled when the mail is built: `booker_name`, `event_title`,
`start_local` (in the booker's zone), `location`, `specialist`, `business_name`, `manage_link`, `confirm_link`.
"""

from foss_booking.rules import KINDS, LANGUAGES

_FOOT = "{{ business_name }}"

TEXTS = {
	"uk": {
		"confirmation": (
			"Ваш запис підтверджено",
			"Вітаємо, {{ booker_name }}!\n\nВаш запис підтверджено: {{ event_title }}, {{ start_local }}.\n"
			"{{ location }}\n\nСкасувати або перенести запис можна за посиланням: {{ manage_link }}\n\n"
			+ _FOOT,
		),
		"reminder": (
			"Нагадування про запис",
			"Вітаємо, {{ booker_name }}!\n\nНагадуємо про ваш запис: {{ event_title }}, {{ start_local }}.\n"
			"{{ location }}\n\nКерувати записом: {{ manage_link }}\n\n" + _FOOT,
		),
		"cancelled": (
			"Ваш запис скасовано",
			"Вітаємо, {{ booker_name }}!\n\nЗапис скасовано: {{ event_title }}, {{ start_local }}.\n\n"
			+ _FOOT,
		),
		"rescheduled": (
			"Ваш запис перенесено",
			"Вітаємо, {{ booker_name }}!\n\nЗапис перенесено на новий час: {{ event_title }}, "
			"{{ start_local }}.\n{{ location }}\n\nКерувати записом: {{ manage_link }}\n\n" + _FOOT,
		),
		"owner_new": (
			"Новий запис: {{ event_title }}",
			(
				"Новий запис: {{ event_title }}, {{ start_local }}.\nКлієнт: {{ booker_name }}.\n"
				"Спеціаліст: {{ specialist }}."
			),
		),
		"owner_cancelled": (
			"Запис скасовано: {{ event_title }}",
			(
				"Запис скасовано: {{ event_title }}, {{ start_local }}.\nКлієнт: {{ booker_name }}.\n"
				"Спеціаліст: {{ specialist }}."
			),
		),
		"owner_update": (
			"Запис підтверджено: {{ event_title }}",
			(
				"Запис підтверджено: {{ event_title }}, {{ start_local }}.\nКлієнт: {{ booker_name }}.\nСпеціаліст: {{ specialist }}."
			),
		),
		"confirm_link": (
			"Підтвердіть вашу адресу",
			"Вітаємо, {{ booker_name }}!\n\nЩоб завершити запис ({{ event_title }}, {{ start_local }}), "
			"підтвердьте адресу за посиланням: {{ confirm_link }}\n\n" + _FOOT,
		),
		"manage_link": (
			"Посилання для керування записом",
			"Вітаємо, {{ booker_name }}!\n\nКерувати записом ({{ event_title }}, {{ start_local }}) "
			"можна за посиланням: {{ manage_link }}\n\n" + _FOOT,
		),
		"export_link": (
			"Ваші дані із запису",
			"Вітаємо, {{ booker_name }}!\n\nВи попросили надіслати дані, які ми зберігаємо про ваші записи. "
			"Завантажити їх можна за посиланням (діє одну добу): {{ data_link }}\n\n"
			"Якщо це були не ви, просто проігноруйте цей лист.\n\n" + _FOOT,
		),
		"erase_link": (
			"Підтвердіть видалення ваших даних",
			"Вітаємо, {{ booker_name }}!\n\nВи попросили видалити дані, які ми зберігаємо про ваші записи. "
			"Підтвердити видалення можна за посиланням (діє одну добу): {{ data_link }}\n\n"
			"Майбутні записи буде скасовано. Якщо це були не ви, просто проігноруйте цей лист.\n\n" + _FOOT,
		),
		"owner_attention": (
			"Запис потребує уваги: {{ event_title }}",
			(
				"Запис потребує уваги: {{ event_title }}, {{ start_local }}.\nКлієнт: {{ booker_name }}.\n"
				"Спеціаліст: {{ specialist }}.\nЗапис потребує вашої уваги: наприклад, правила часового поясу "
				"змінилися і час запису міг зсунутися, або видалення даних клієнта не завершилося. "
				"Перевірте запис у списку."
			),
		),
	},
	"ru": {
		"confirmation": (
			"Ваша запись подтверждена",
			"Здравствуйте, {{ booker_name }}!\n\nВаша запись подтверждена: {{ event_title }}, {{ start_local }}.\n"
			"{{ location }}\n\nОтменить или перенести запись можно по ссылке: {{ manage_link }}\n\n" + _FOOT,
		),
		"reminder": (
			"Напоминание о записи",
			"Здравствуйте, {{ booker_name }}!\n\nНапоминаем о вашей записи: {{ event_title }}, "
			"{{ start_local }}.\n{{ location }}\n\nУправлять записью: {{ manage_link }}\n\n" + _FOOT,
		),
		"cancelled": (
			"Ваша запись отменена",
			"Здравствуйте, {{ booker_name }}!\n\nЗапись отменена: {{ event_title }}, {{ start_local }}.\n\n"
			+ _FOOT,
		),
		"rescheduled": (
			"Ваша запись перенесена",
			"Здравствуйте, {{ booker_name }}!\n\nЗапись перенесена на новое время: {{ event_title }}, "
			"{{ start_local }}.\n{{ location }}\n\nУправлять записью: {{ manage_link }}\n\n" + _FOOT,
		),
		"owner_new": (
			"Новая запись: {{ event_title }}",
			(
				"Новая запись: {{ event_title }}, {{ start_local }}.\nКлиент: {{ booker_name }}.\n"
				"Специалист: {{ specialist }}."
			),
		),
		"owner_cancelled": (
			"Запись отменена: {{ event_title }}",
			(
				"Запись отменена: {{ event_title }}, {{ start_local }}.\nКлиент: {{ booker_name }}.\n"
				"Специалист: {{ specialist }}."
			),
		),
		"owner_update": (
			"Запись подтверждена: {{ event_title }}",
			(
				"Запись подтверждена: {{ event_title }}, {{ start_local }}.\nКлиент: {{ booker_name }}.\nСпециалист: {{ specialist }}."
			),
		),
		"confirm_link": (
			"Подтвердите ваш адрес",
			"Здравствуйте, {{ booker_name }}!\n\nЧтобы завершить запись ({{ event_title }}, "
			"{{ start_local }}), подтвердите адрес по ссылке: {{ confirm_link }}\n\n" + _FOOT,
		),
		"manage_link": (
			"Ссылка для управления записью",
			"Здравствуйте, {{ booker_name }}!\n\nУправлять записью ({{ event_title }}, {{ start_local }}) "
			"можно по ссылке: {{ manage_link }}\n\n" + _FOOT,
		),
		"export_link": (
			"Ваши данные из записи",
			"Здравствуйте, {{ booker_name }}!\n\nВы попросили прислать данные, которые мы храним о ваших записях. "
			"Скачать их можно по ссылке (действует одни сутки): {{ data_link }}\n\n"
			"Если это были не вы, просто проигнорируйте это письмо.\n\n" + _FOOT,
		),
		"erase_link": (
			"Подтвердите удаление ваших данных",
			"Здравствуйте, {{ booker_name }}!\n\nВы попросили удалить данные, которые мы храним о ваших записях. "
			"Подтвердить удаление можно по ссылке (действует одни сутки): {{ data_link }}\n\n"
			"Будущие записи будут отменены. Если это были не вы, просто проигнорируйте это письмо.\n\n"
			+ _FOOT,
		),
		"owner_attention": (
			"Запись требует внимания: {{ event_title }}",
			(
				"Запись требует внимания: {{ event_title }}, {{ start_local }}.\nКлиент: {{ booker_name }}.\n"
				"Специалист: {{ specialist }}.\nЗапись требует вашего внимания: например, правила часового пояса "
				"изменились и время записи могло сдвинуться, или удаление данных клиента не завершилось. "
				"Проверьте запись в списке."
			),
		),
	},
	"en": {
		"confirmation": (
			"Your booking is confirmed",
			"Hello {{ booker_name }},\n\nYour booking is confirmed: {{ event_title }}, {{ start_local }}.\n"
			"{{ location }}\n\nYou can cancel or reschedule it here: {{ manage_link }}\n\n" + _FOOT,
		),
		"reminder": (
			"Reminder of your booking",
			"Hello {{ booker_name }},\n\nA reminder of your booking: {{ event_title }}, {{ start_local }}.\n"
			"{{ location }}\n\nManage your booking: {{ manage_link }}\n\n" + _FOOT,
		),
		"cancelled": (
			"Your booking is cancelled",
			"Hello {{ booker_name }},\n\nYour booking is cancelled: {{ event_title }}, {{ start_local }}.\n\n"
			+ _FOOT,
		),
		"rescheduled": (
			"Your booking is moved",
			"Hello {{ booker_name }},\n\nYour booking is moved to a new time: {{ event_title }}, "
			"{{ start_local }}.\n{{ location }}\n\nManage your booking: {{ manage_link }}\n\n" + _FOOT,
		),
		"owner_new": (
			"New booking: {{ event_title }}",
			(
				"New booking: {{ event_title }}, {{ start_local }}.\nCustomer: {{ booker_name }}.\n"
				"Specialist: {{ specialist }}."
			),
		),
		"owner_cancelled": (
			"Booking cancelled: {{ event_title }}",
			(
				"Booking cancelled: {{ event_title }}, {{ start_local }}.\nCustomer: {{ booker_name }}.\n"
				"Specialist: {{ specialist }}."
			),
		),
		"owner_update": (
			"Booking confirmed: {{ event_title }}",
			(
				"Booking confirmed: {{ event_title }}, {{ start_local }}.\nCustomer: {{ booker_name }}.\nSpecialist: {{ specialist }}."
			),
		),
		"confirm_link": (
			"Confirm your e-mail address",
			"Hello {{ booker_name }},\n\nTo finish your booking ({{ event_title }}, {{ start_local }}), "
			"confirm your address here: {{ confirm_link }}\n\n" + _FOOT,
		),
		"manage_link": (
			"Link to manage your booking",
			"Hello {{ booker_name }},\n\nYou can manage your booking ({{ event_title }}, {{ start_local }}) "
			"here: {{ manage_link }}\n\n" + _FOOT,
		),
		"export_link": (
			"Your booking data",
			"Hello {{ booker_name }},\n\nYou asked for the data we keep about your bookings. "
			"You can download it here (the link works for one day): {{ data_link }}\n\n"
			"If this was not you, just ignore this message.\n\n" + _FOOT,
		),
		"erase_link": (
			"Confirm the deletion of your data",
			"Hello {{ booker_name }},\n\nYou asked us to delete the data we keep about your bookings. "
			"You can confirm the deletion here (the link works for one day): {{ data_link }}\n\n"
			"Your future bookings will be cancelled. If this was not you, just ignore this message.\n\n"
			+ _FOOT,
		),
		"owner_attention": (
			"Booking needs attention: {{ event_title }}",
			(
				"Booking needs attention: {{ event_title }}, {{ start_local }}.\nCustomer: {{ booker_name }}.\n"
				"Specialist: {{ specialist }}.\nThis booking needs your attention: for example the time zone "
				"rules changed and its time may have moved, or the erasure of the customer's data did not "
				"finish. Check the booking in the list."
			),
		),
	},
}


def missing_texts(existing):
	"""Return `(kind, language, subject, body)` for every default whose `(kind, language)` pair is not in `existing`."""
	have = set(existing)
	return [
		(kind, language, *TEXTS[language][kind])
		for language in LANGUAGES
		for kind in KINDS
		if (kind, language) not in have
	]
