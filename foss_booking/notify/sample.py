"""A sample booking for the "Preview e-mail" button of Booking Settings and for the screenshots. Pure: it builds the
designed mail of a kind from made-up values (no token, no booking, nothing is read or written)."""

from datetime import datetime, time, timedelta

from foss_booking.design import tokens as design
from foss_booking.engine.tz import UTC, first_instant, load_zone, resolve_zone
from foss_booking.notify import content, layout

SAMPLE = {
	"uk": ("Анна Приклад", "Консультація", "Олена Спеціалістка"),
	"ru": ("Анна Пример", "Консультация", "Елена Специалистка"),
	"en": ("Anna Example", "Consultation", "Sam Specialist"),
}


def sample_mail(
	kind,
	language,
	*,
	rows=(),
	business_name="",
	contact_email="",
	footer_text="",
	brand_colour="",
	logo="",
	base="https://example.com",
	route="book",
	zone="UTC",
	now=None,
	cancel_hours=24,
	reschedule_hours=24,
	rental=False,
):
	"""`content.Mail` of `kind` for a sample booking tomorrow at 10:00 in the business zone `zone`; the booker sits
	in another zone so the summary shows both times. The links carry a fixed word, never a real token."""
	booker, service, specialist = SAMPLE.get(language, SAMPLE["en"])
	home = resolve_zone(zone, "UTC")
	day = ((now or datetime.now(UTC)).astimezone(home) + timedelta(days=1)).date()
	start = first_instant(load_zone(home.key), datetime.combine(day, time(10, 0)))
	guest_zone = "Europe/Kyiv" if home.key != "Europe/Kyiv" else "Europe/London"
	if content.AUDIENCES[kind][0] == content.STAFF:
		guest_zone = home.key  # the staff read the business zone
	prefix = f"{base.rstrip('/')}/{route.strip('/')}/"
	links = content.build_links(base, route, "SAMPLE", "preview")
	links["data_link"] = content.build_data_link(base, route, kind, "preview")
	place = "Main street 1"
	values = content.text_values(
		booker,
		service,
		content.format_local(start, guest_zone, home.key, language),
		place,
		specialist,
		business_name,
		links["manage_link"],
		links["confirm_link"],
		links["data_link"],
	)
	rental = rental or kind in ("rental_received", "rental_declined", "owner_rental_new", "rental_expired")
	minutes = (3 * 24 + 5) * 60 if rental else 30  # a rental sample: three days and five hours
	summary = layout.Summary(
		service=service,
		specialists=(specialist,),
		start=start,
		end=start + timedelta(minutes=minutes),
		booker_zone=guest_zone,
		business_zone=home.key,
		duration_minutes=minutes,
		place=place,
		number=content.display_id("x7k2m9qa4wzd"),
		rental=rental,
		billed_hours=minutes // 60 if kind == "owner_rental_new" else 0,
		total_text="539\u00a0000 UAH" if kind == "owner_rental_new" else "",
		decide_by=start - timedelta(hours=12) if kind == "owner_rental_new" else None,
	)
	context = layout.MailContext(
		language=language,
		business_name=content.clean_line(business_name),
		contact_email=content.clean_line(contact_email),
		footer_text=footer_text,
		tokens=design.apply_brand(design.default_tokens(), brand_colour, logo, business_name, base),
		summary=summary if kind in layout.BOOKING_KINDS else None,
		links=links,
		own_prefix=prefix,
		cancel_cutoff_hours=cancel_hours,
		reschedule_cutoff_hours=reschedule_hours,
		desk_link=f"{base.rstrip('/')}/app/booking/SAMPLE" if kind == "owner_rental_new" else "",
	)
	return content.build_mail(rows, kind, [language], values, context)
