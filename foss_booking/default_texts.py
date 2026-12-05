"""Default e-mail texts in Ukrainian, Russian and English, twelve kinds each (plan 1.2 and 5). Pure data.

The owner edits them in Booking Settings; the installer adds only the missing (kind, language) pairs, so an edit is
never overwritten. Placeholders are Jinja variables filled when the mail is built: `booker_name`, `event_title`,
`start_local` (in the booker's zone), `location`, `resource`, `business_name`, `manage_link`, `confirm_link`,
`data_link`. The designed mail (`notify/layout`) carries the date, the place and the buttons itself, so the shipped
texts of the booking kinds are short: a greeting and one sentence. An owner's own text is never rewritten.
"""

from foss_booking.rules import KINDS, LANGUAGES

TEXTS = {
	"en": {
		"cancelled": (
			"Your booking is cancelled",
			"Hello {{ booker_name }},\n\nYour booking is cancelled.\n\n{{ business_name }}",
		),
		"confirm_link": (
			"Confirm your e-mail address",
			(
				"Hello {{ booker_name }},\n"
				"\n"
				"To complete your booking, confirm your address with the button below.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"confirmation": (
			"Your booking is confirmed",
			"Hello {{ booker_name }},\n\n{{ business_name }}",
		),
		"erase_link": (
			"Confirm the deletion of your data",
			(
				"Hello {{ booker_name }},\n"
				"\n"
				"You asked us to delete the data we keep about your bookings. You can "
				"confirm the deletion here (the link works for one day): {{ data_link }}\n"
				"\n"
				"Your future bookings will be cancelled. If this was not you, just ignore "
				"this message.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"export_link": (
			"Your booking data",
			(
				"Hello {{ booker_name }},\n"
				"\n"
				"You asked for the data we keep about your bookings. You can download it "
				"here (the link works for one day): {{ data_link }}\n"
				"\n"
				"If this was not you, just ignore this message.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"manage_link": (
			"Link to manage your booking",
			(
				"Hello {{ booker_name }},\n"
				"\n"
				"You can manage your booking with the button below.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"owner_attention": (
			"Booking needs attention: {{ event_title }}",
			(
				"Booking needs attention: {{ event_title }}, {{ start_local }}.\n"
				"Customer: {{ booker_name }}.\n"
				"Resource: {{ resource }}.\n"
				"This booking needs your attention: for example the time zone rules "
				"changed and its time may have moved, or the erasure of the customer's "
				"data did not finish. Check the booking in the list."
			),
		),
		"owner_cancelled": (
			"Booking cancelled: {{ event_title }}",
			"Customer: {{ booker_name }}.\nResource: {{ resource }}.",
		),
		"rental_expired": (
			"Your rental request has expired",
			"Hello {{ booker_name }},\n\nThe business did not answer your rental request in time, so it is released and nothing is booked. You are welcome to send a new request.\n\n{{ business_name }}",
		),
		"rental_declined": (
			"Your rental request is declined",
			"Hello {{ booker_name }},\n\nWe are sorry: we cannot accept your rental request for these times. You are welcome to send another one.\n\n{{ business_name }}",
		),
		"rental_received": (
			"Your rental request is received",
			"Hello {{ booker_name }},\n\nWe received your rental request. The business will review it and write to you; nothing is confirmed yet.\n\n{{ business_name }}",
		),
		"owner_rental_new": (
			"New rental request: {{ event_title }}",
			"Customer: {{ booker_name }}.\nPlease decide on the request.",
		),
		"owner_new": (
			"New booking: {{ event_title }}",
			"Customer: {{ booker_name }}.\nResource: {{ resource }}.",
		),
		"owner_update": (
			"Booking confirmed: {{ event_title }}",
			"Customer: {{ booker_name }}.\nResource: {{ resource }}.",
		),
		"reminder": (
			"Reminder of your booking",
			"Hello {{ booker_name }},\n\nA reminder of your booking.\n\n{{ business_name }}",
		),
		"rescheduled": (
			"Your booking is moved",
			"Hello {{ booker_name }},\n\nYour booking is rescheduled.\n\n{{ business_name }}",
		),
	},
	"ru": {
		"cancelled": (
			"Ваша запись отменена",
			"Здравствуйте, {{ booker_name }}!\n\nВаша запись отменена.\n\n{{ business_name }}",
		),
		"confirm_link": (
			"Подтвердите ваш адрес",
			(
				"Здравствуйте, {{ booker_name }}!\n"
				"\n"
				"Чтобы завершить запись, подтвердите адрес по кнопке ниже.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"confirmation": (
			"Ваша запись подтверждена",
			"Здравствуйте, {{ booker_name }}!\n\n{{ business_name }}",
		),
		"erase_link": (
			"Подтвердите удаление ваших данных",
			(
				"Здравствуйте, {{ booker_name }}!\n"
				"\n"
				"Вы попросили удалить данные, которые мы храним о ваших записях. "
				"Подтвердить удаление можно по ссылке (действует одни сутки): {{ data_link "
				"}}\n"
				"\n"
				"Будущие записи будут отменены. Если это были не вы, просто проигнорируйте "
				"это письмо.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"export_link": (
			"Ваши данные по записям",
			(
				"Здравствуйте, {{ booker_name }}!\n"
				"\n"
				"Вы попросили прислать данные, которые мы храним о ваших записях. Скачать "
				"их можно по ссылке (действует одни сутки): {{ data_link }}\n"
				"\n"
				"Если это были не вы, просто проигнорируйте это письмо.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"manage_link": (
			"Ссылка для управления записью",
			(
				"Здравствуйте, {{ booker_name }}!\n"
				"\n"
				"Управлять записью можно по кнопке ниже.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"owner_attention": (
			"Запись требует внимания: {{ event_title }}",
			(
				"Запись требует внимания: {{ event_title }}, {{ start_local }}.\n"
				"Клиент: {{ booker_name }}.\n"
				"Мастер или техника: {{ resource }}.\n"
				"Запись требует вашего внимания: например, правила часового пояса "
				"изменились и время записи могло сдвинуться, или удаление данных "
				"клиента не завершилось. Проверьте запись в списке."
			),
		),
		"owner_cancelled": (
			"Запись отменена: {{ event_title }}",
			"Клиент: {{ booker_name }}.\nМастер или техника: {{ resource }}.",
		),
		"rental_expired": (
			"Срок рассмотрения вашего запроса на аренду истёк",
			"Здравствуйте, {{ booker_name }}!\n\nМы не успели ответить на ваш запрос на аренду, поэтому он снят и ничего не забронировано. Вы можете отправить новый запрос.\n\n{{ business_name }}",
		),
		"rental_declined": (
			"Ваш запрос на аренду отклонён",
			"Здравствуйте, {{ booker_name }}!\n\nК сожалению, мы не можем принять ваш запрос на аренду на эти даты. Вы можете отправить новый.\n\n{{ business_name }}",
		),
		"rental_received": (
			"Ваш запрос на аренду получен",
			"Здравствуйте, {{ booker_name }}!\n\nМы получили ваш запрос на аренду. Мы рассмотрим его и напишем вам; пока ничего не подтверждено.\n\n{{ business_name }}",
		),
		"owner_rental_new": (
			"Новый запрос на аренду: {{ event_title }}",
			"Клиент: {{ booker_name }}.\nПожалуйста, примите решение по запросу.",
		),
		"owner_new": (
			"Новая запись: {{ event_title }}",
			"Клиент: {{ booker_name }}.\nМастер или техника: {{ resource }}.",
		),
		"owner_update": (
			"Запись подтверждена: {{ event_title }}",
			"Клиент: {{ booker_name }}.\nМастер или техника: {{ resource }}.",
		),
		"reminder": (
			"Напоминание о записи",
			"Здравствуйте, {{ booker_name }}!\n\nНапоминаем о вашей записи.\n\n{{ business_name }}",
		),
		"rescheduled": (
			"Ваша запись перенесена",
			(
				"Здравствуйте, {{ booker_name }}!\n"
				"\n"
				"Ваша запись перенесена на новое время.\n"
				"\n"
				"{{ business_name }}"
			),
		),
	},
	"uk": {
		"cancelled": (
			"Ваш запис скасовано",
			"Вітаємо, {{ booker_name }}!\n\nВаш запис скасовано.\n\n{{ business_name }}",
		),
		"confirm_link": (
			"Підтвердіть вашу адресу",
			(
				"Вітаємо, {{ booker_name }}!\n"
				"\n"
				"Щоб завершити запис, підтвердьте адресу за кнопкою нижче.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"confirmation": (
			"Ваш запис підтверджено",
			"Вітаємо, {{ booker_name }}!\n\n{{ business_name }}",
		),
		"erase_link": (
			"Підтвердіть видалення ваших даних",
			(
				"Вітаємо, {{ booker_name }}!\n"
				"\n"
				"Ви попросили видалити дані, які ми зберігаємо про ваші записи. Підтвердити "
				"видалення можна за посиланням (діє одну добу): {{ data_link }}\n"
				"\n"
				"Майбутні записи буде скасовано. Якщо це були не ви, просто проігноруйте "
				"цей лист.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"export_link": (
			"Ваші дані щодо записів",
			(
				"Вітаємо, {{ booker_name }}!\n"
				"\n"
				"Ви попросили надіслати дані, які ми зберігаємо про ваші записи. "
				"Завантажити їх можна за посиланням (діє одну добу): {{ data_link }}\n"
				"\n"
				"Якщо це були не ви, просто проігноруйте цей лист.\n"
				"\n"
				"{{ business_name }}"
			),
		),
		"manage_link": (
			"Посилання для керування записом",
			"Вітаємо, {{ booker_name }}!\n\nКерувати записом можна за кнопкою нижче.\n\n{{ business_name }}",
		),
		"owner_attention": (
			"Запис потребує уваги: {{ event_title }}",
			(
				"Запис потребує уваги: {{ event_title }}, {{ start_local }}.\n"
				"Клієнт: {{ booker_name }}.\n"
				"Майстер або техніка: {{ resource }}.\n"
				"Запис потребує вашої уваги: наприклад, правила часового поясу "
				"змінилися і час запису міг зсунутися, або видалення даних клієнта не "
				"завершилося. Перевірте запис у списку."
			),
		),
		"owner_cancelled": (
			"Запис скасовано: {{ event_title }}",
			"Клієнт: {{ booker_name }}.\nМайстер або техніка: {{ resource }}.",
		),
		"rental_expired": (
			"Термін розгляду вашого запиту на оренду минув",
			"Вітаємо, {{ booker_name }}!\n\nМи не встигли відповісти на ваш запит на оренду, тому його знято і нічого не заброньовано. Ви можете надіслати новий запит.\n\n{{ business_name }}",
		),
		"rental_declined": (
			"Ваш запит на оренду відхилено",
			"Вітаємо, {{ booker_name }}!\n\nНа жаль, ми не можемо прийняти ваш запит на оренду на ці дати. Ви можете надіслати новий.\n\n{{ business_name }}",
		),
		"rental_received": (
			"Ваш запит на оренду отримано",
			"Вітаємо, {{ booker_name }}!\n\nМи отримали ваш запит на оренду. Ми розглянемо його й напишемо вам; поки що нічого не підтверджено.\n\n{{ business_name }}",
		),
		"owner_rental_new": (
			"Новий запит на оренду: {{ event_title }}",
			"Клієнт: {{ booker_name }}.\nБудь ласка, ухваліть рішення щодо запиту.",
		),
		"owner_new": (
			"Новий запис: {{ event_title }}",
			"Клієнт: {{ booker_name }}.\nМайстер або техніка: {{ resource }}.",
		),
		"owner_update": (
			"Запис підтверджено: {{ event_title }}",
			"Клієнт: {{ booker_name }}.\nМайстер або техніка: {{ resource }}.",
		),
		"reminder": (
			"Нагадування про запис",
			"Вітаємо, {{ booker_name }}!\n\nНагадуємо про ваш запис.\n\n{{ business_name }}",
		),
		"rescheduled": (
			"Ваш запис перенесено",
			"Вітаємо, {{ booker_name }}!\n\nВаш запис перенесено на новий час.\n\n{{ business_name }}",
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
