"""A sample mail for the unit tests: the context the sender builds for a made-up booking, rendered like Frappe renders an
Email Template (a sandboxed Jinja environment without autoescape, missing names printed back)."""

from datetime import datetime, time, timedelta, timezone

from jinja2 import DebugUndefined
from jinja2.sandbox import SandboxedEnvironment

from foss_booking.engine.tz import first_instant, load_zone
from foss_booking.notify import content, templates, wording

ENV = SandboxedEnvironment(undefined=DebugUndefined)
NOW = datetime(2027, 2, 26, 12, 0, tzinfo=timezone.utc)
BASE, ROUTE, ZONE = "https://example.com", "book", "Europe/Kyiv"
SAMPLE = {
	"uk": ("Анна Приклад", "Консультація", "Олена Коваль"),
	"ru": ("Анна Пример", "Консультация", "Елена Коваль"),
	"en": ("Anna Example", "Consultation", "Sam Carter"),
}
TOTAL = "₴ 539,000.00"  # `frappe.utils.fmt_money` of a UAH amount on a default site: the symbol, a space, "#,###.##"
RENTAL_KINDS = ("rental_received", "rental_declined", "owner_rental_new", "rental_expired")


def render_template(source, context):
	"""What `frappe.render_template` does with a template string."""
	return ENV.from_string(source).render(context)


def sample_context(
	kind, language, *, rental=False, booker=None, token="preview", business="Acme Studio", pay_link=""
):
	"""The context of `kind` for a booking tomorrow at 10:00 Kyiv time; the booker sits in London, the staff read the
	business zone. The links carry a fixed word, never a real token."""
	name, service, resource = SAMPLE.get(language, SAMPLE["en"])
	day = (NOW.astimezone(load_zone(ZONE)) + timedelta(days=1)).date()
	start = first_instant(load_zone(ZONE), datetime.combine(day, time(10, 0)))
	staff = content.AUDIENCES[kind][0] == content.STAFF
	booker_zone = ZONE if staff else "Europe/London"
	links = content.build_links(BASE, ROUTE, "x7k2m9qa4wzd", None if staff else token)
	data_link = content.build_data_link(BASE, ROUTE, kind, "preview")
	rental = rental or kind in RENTAL_KINDS
	minutes = (3 * 24 + 5) * 60 if rental else 30
	values = content.text_values(
		booker or name,
		service,
		content.format_local(start, booker_zone, ZONE, language),
		"Main street 1",
		resource,
		business,
		links["manage_link"],
		links["confirm_link"],
		data_link if kind in templates.DATA_KINDS else "",
	)
	summary = (
		[]
		if kind in templates.DATA_KINDS
		else wording.summary_rows(
			language,
			service=service,
			resources=(resource,),
			start=start,
			end=start + timedelta(minutes=minutes),
			booker_zone=booker_zone,
			business_zone=ZONE,
			duration_minutes=minutes,
			place="Main street 1",
			number=content.display_id("x7k2m9qa4wzd"),
			rental=rental,
			billed_hours=minutes // 60 if kind == "owner_rental_new" else 0,
			total_text=TOTAL if rental and kind in content.AMOUNT_KINDS else "",
			decide_by=start - timedelta(hours=12) if kind == "owner_rental_new" else None,
			pay_link=pay_link,
		)
	)
	return templates.context(
		kind,
		values,
		links,
		summary,
		rental=rental,
		policy=wording.policy_line(language, 24, 24),
		desk_link=f"{BASE}/app/booking/SAMPLE",
	)


def sample_mail(kind, language="en", template=None, on_error=None, **extra):
	"""`(subject, html)` of the shipped template of `kind` (or `template`) for the sample context."""
	context = sample_context(kind, language, **extra)
	return templates.render_mail(
		kind,
		language,
		template or templates.default_template(kind, language),
		context,
		render_template,
		on_error=on_error,
	)


class Mail:
	"""A rendered sample: `subject`, `html`, `rows` (the summary, label -> value) and `buttons` (label -> href)."""

	def __init__(self, subject, html):
		import re
		from html import unescape

		self.subject, self.html = subject, html
		self.rows = {
			unescape(label): unescape(re.sub(r"<[^>]+>", "", value))
			for label, value in re.findall(
				r'<td class="text-muted">(.*?)</td><td><strong>(.*?)</strong></td>', html
			)
		}
		self.buttons = {
			unescape(label): unescape(href)
			for href, label in re.findall(r'<a class="btn[^"]*" href="([^"]*)">([^<]*)</a>', html)
		}
		self.text = unescape(re.sub(r"<[^>]+>", " ", html))


def mail(kind, language="en", **extra):
	return Mail(*sample_mail(kind, language, **extra))
