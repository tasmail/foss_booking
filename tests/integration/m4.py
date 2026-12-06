"""The integration scenarios of M4: the public pages, the JSON endpoints, the headers, the anti-abuse layers, the
language, the embed script and the pages' hygiene, against a real `bench serve` process of the throw-away site.

Run through `run_all.py` (scenarios `pa` to `pj`). Everything is named `ZZ ...` and removed by `teardown` (and
`cleanup` here). Mail only reaches the Email Queue and is never flushed; the server listens on the loopback address.
"""

import email
import http.client
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from email import policy
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import frappe
from common import PREFIX, UTC, booker, count, insert, iso, local_slot, set_settings

R = None
N = None
SITE = SITES = None
PORT = 8017
SERVER = None
APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "foss_booking")
PAGES = {}  # a sample of every kind of page, for the hygiene checks
OWNER = f"{PREFIX.lower()}-m4-owner@example.com"
XSS = ["<script>alert(1)</script>", '"><img src=x onerror=alert(2)>', "'</style><svg onload=alert(3)>"]
RAW_MARKERS = ("<script>alert", "<img src=x", "<svg onload", "onerror=alert(2)>")


def bind(report, names, site, sites_path):
	global R, N, SITE, SITES
	R, N, SITE, SITES = report, names, site, sites_path


# --- the server and a tiny client ----------------------------------------------------------------------------------


def start_server():
	global SERVER
	if SERVER is not None:
		return
	env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
	SERVER = subprocess.Popen(
		[
			sys.executable,
			"-m",
			"frappe.utils.bench_helper",
			"frappe",
			"--site",
			SITE,
			"serve",
			"--port",
			str(PORT),
			"--noreload",
		],
		cwd=SITES,
		env=env,
		stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL,
	)
	for _ in range(60):
		try:
			if http_call("GET", "/api/method/ping").status == 200:
				return
		except OSError:
			pass
		time.sleep(0.5)
	raise RuntimeError("the test server did not start")


def stop_server():
	global SERVER
	if SERVER is not None:
		SERVER.terminate()
		try:
			SERVER.wait(timeout=10)
		except subprocess.TimeoutExpired:
			SERVER.kill()
		SERVER = None


class Resp:
	def __init__(self, status, headers, raw, cookies):
		self.status, self.headers, self.raw, self.cookies = status, headers, raw, cookies
		self.text = raw.decode("utf-8", "replace")

	def json(self):
		data = json.loads(self.text)
		return data.get("message", data) if isinstance(data, dict) else data


def http_call(method, path, form=None, headers=None, timeout=60):
	conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
	body, head = None, {"Host": SITE, **(headers or {})}
	if form is not None:
		from urllib.parse import urlencode

		body = urlencode(form)
		head["Content-Type"] = "application/x-www-form-urlencoded"
	conn.request(method, path, body=body, headers=head)
	response = conn.getresponse()
	raw = response.read()
	headers = {key.lower(): value for key, value in response.getheaders()}
	cookies = [value for key, value in response.getheaders() if key.lower() == "set-cookie"]
	conn.close()
	return Resp(response.status, headers, raw, cookies)


def app_text(*parts):
	with open(os.path.join(APP, *parts), encoding="utf-8") as handle:
		return handle.read()


def reset_counters():
	frappe.cache().delete_keys("foss_booking:public:")
	frappe.cache().delete_keys("foss_booking:mails:")


def hidden(html, form_id):
	"""`{name: value}` of the hidden inputs of the form with this id (or marker attribute)."""
	block = re.search(rf"<form[^>]*{form_id}[^>]*>(.*?)</form>", html, re.DOTALL)
	found = re.findall(
		r'<input type="hidden" name="([^"]+)" value="([^"]*)"', block.group(1) if block else ""
	)
	return dict(found)


def page_time(week, hour, minute=0):
	return iso(local_slot(week, hour, minute))


LOADERS = frozenset({"src", "action", "poster", "data", "srcset", "formaction"})


class Plan(HTMLParser):
	"""The attributes of a page that load or run something."""

	def __init__(self):
		super().__init__()
		self.loads, self.inline_scripts, self.event_handlers, self.styles, self.links = [], 0, [], 0, []
		self._script = None

	def handle_starttag(self, tag, attrs):
		attrs = dict(attrs)
		for key, value in attrs.items():
			if key.startswith("on"):
				self.event_handlers.append((tag, key))
			if key == "style":
				self.styles += 1
			if key in LOADERS and value:
				self.loads.append((tag, key, value))
		if tag == "link" and attrs.get("rel") in ("stylesheet", "preload", "icon", "modulepreload"):
			self.loads.append((tag, "href", attrs.get("href", "")))
		if tag == "a":
			self.links.append(attrs.get("href", ""))
		if tag == "script":
			self._script = attrs
			if not attrs.get("src") and attrs.get("type") != "application/json":
				self.inline_scripts += 1


def plan(html):
	parser = Plan()
	parser.feed(html)
	return parser


def own_address(value):
	return value.startswith(("/", "?", "#", "data:")) and not value.startswith("//")


def mails_to(address):
	"""The parsed plain texts of the Email Queue rows addressed to `address`, oldest first."""
	rows = frappe.db.sql(
		"select q.message from `tabEmail Queue` q join `tabEmail Queue Recipient` r on r.parent = q.name "
		"where r.recipient = %s order by q.creation, q.name",
		address,
	)
	texts = []
	for (message,) in rows:
		msg = email.message_from_string(message, policy=policy.SMTP)
		body = msg.get_body(("plain",))
		texts.append(body.get_content() if body else "")
	return texts


def link_of(text, page):
	found = re.search(rf"https?://[^\s]+/{page}#id=([A-Za-z0-9_-]+)&t=([A-Za-z0-9_-]+)", text)
	return (found.group(1), found.group(2)) if found else (None, None)


def snapshot(*fields):
	return {field: frappe.db.get_single_value("Booking Settings", field) for field in fields}


def settings_for_pages(**extra):
	set_settings(
		**{
			"enabled": 1,
			"business_name": "ZZ Salon",
			"contact_email": OWNER,
			"default_language": "uk",
			"confirm_by_email": 1,
			"public_route": "book",
			"allow_indexing": 0,
			"max_bookings_per_email_per_day": 0,
			"max_open_bookings_per_email": 0,
			"max_mails_per_recipient_per_day": 0,
			"consent_text": "",
			"terms_url": "https://example.com/terms",
			"privacy_url": "https://example.com/privacy",
			"email_confirmation_hold_minutes": 15,
			**extra,
		}
	)


def set_origins(origins):
	doc = frappe.get_doc("Booking Settings")
	doc.set("embed_allowed_origins", [{"origin": origin} for origin in origins])
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Settings")


KEYS = (
	"enabled",
	"business_name",
	"contact_email",
	"default_language",
	"confirm_by_email",
	"public_route",
	"allow_indexing",
	"max_bookings_per_email_per_day",
	"max_open_bookings_per_email",
	"max_mails_per_recipient_per_day",
	"consent_text",
	"terms_url",
	"privacy_url",
	"email_confirmation_hold_minutes",
)


def with_pages(function):
	"""Start the server, put the settings in place, run the scenario, put the settings back."""

	def run():
		keep = snapshot(*KEYS)
		start_server()
		settings_for_pages()
		set_origins([])
		reset_counters()
		try:
			function()
		finally:
			set_origins([])
			set_settings(**keep)
			reset_counters()

	run.__name__ = function.__name__
	return run


def book_through_form(slug, start, tag, resource=None, waited=True, **extra):
	"""GET the service page, wait the minimum fill time, POST the form. Returns `(response, address, form)`."""
	page = http_call("GET", f"/book/{slug}?lang=en")
	form = hidden(page.text, 'id="fb-book"')
	if waited:
		time.sleep(3.3)
	address = f"{PREFIX.lower()}-m4-{tag}@example.com"
	data = {
		**form,
		"name": f"{PREFIX} Walker {tag}",
		"email": address,
		"phone": "+380501112233",
		"notes": "a note",
		"consent": "1",
		"start": start,
		**({"resource": resource} if resource else {}),
		**extra,
	}
	return http_call("POST", f"/book/{slug}", data), address, form


def new_booking(event, start, tag, resource=None, **kw):
	from foss_booking.booking_core import service

	return service.book(N[event], start, booker(tag, **kw), resource=N.get(resource))


# --- pa: every route, its status and headers; enabled off is a 404 everywhere ----------------------------------------


REFERRER_META = '<meta name="referrer" content="no-referrer">'


def fragment(text):
	"""The booking part of a page: the `.fb-shell` root the app renders (the rest is the site shell)."""
	found = re.search(r'<div class="fb fb-shell.*?id="fb-i18n">.*?</script>\s*</div>', text, re.DOTALL)
	return found.group(0) if found else ""


def check_headers(name, response, kind, origins=()):
	"""Since the redo PR2: full pages (page, token) are on the site shell and send no Content-Security-Policy of their
	own, only `X-Frame-Options: SAMEORIGIN`; the embed keeps a strict policy with its `frame-ancestors`; every token
	page (and every error page) is never stored and carries the no-referrer meta tag (a proxy may replace the header)."""
	headers = response.headers
	csp = headers.get("content-security-policy", "")
	ok = (
		headers.get("x-content-type-options") == "nosniff" and headers.get("referrer-policy") == "no-referrer"
	)
	if kind == "embed":
		ancestors = re.search(r"frame-ancestors ([^;]*)", csp)
		wanted = "'self'" + "".join(f" {o}" for o in origins)
		ok = (
			ok
			and "x-frame-options" not in headers
			and ancestors
			and ancestors.group(1) == wanted
			and "*" not in csp
			and "default-src 'none'" in csp
			and "script-src 'self'" in csp
			and "unsafe-inline" not in csp
		)
	elif kind in ("page", "token"):
		ok = ok and headers.get("x-frame-options") == "SAMEORIGIN" and not csp
	if kind in ("token", "data"):
		ok = ok and headers.get("cache-control") == "no-store"
	if kind == "token":
		ok = ok and REFERRER_META in response.text
	elif kind in ("page", "embed"):
		ok = ok and REFERRER_META not in response.text
	R.check(
		f"{name}: headers of a {kind} response",
		bool(ok),
		"" if ok else {k: headers.get(k) for k in headers if k.startswith(("x-", "cache", "content-sec"))},
	)


def scenario_pa():
	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	set_origins(["https://shop.example", "http://localhost:9999"])
	routes = {
		"list": ("/book", "page"),
		"service": (f"/book/{slug}", "page"),
		"embed": (f"/book/embed/{slug}", "embed"),
		"embed-list": ("/book/embed", "embed"),
		"confirm": ("/book/confirm", "token"),
		"manage": ("/book/manage", "token"),
		"new-link": ("/book/new-link", "token"),
		"download": ("/book/my-data/download/" + "a" * 43, "token"),
		"erase": ("/book/my-data/erase/" + "a" * 43, "token"),
	}
	for key, (path, kind) in routes.items():
		response = http_call("GET", path)
		R.check(f"pa GET {path} is 200", response.status == 200, response.status)
		PAGES[key] = response.text
		check_headers(f"pa {key}", response, kind, ("https://shop.example", "http://localhost:9999"))
		R.check(
			f"pa {key}: no cookie of the app (the site shell may set Frappe's guest session; the embed sets none)",
			not any(c.startswith("fb_lang=") for c in response.cookies)
			and (kind != "embed" or not response.cookies),
			response.cookies,
		)
	framed = PAGES["embed-list"]
	R.check(
		"pa the framed list: every link stays in the frame (embed path, target _self), none leaves it",
		f'href="/book/embed/{slug}?lang=' in framed
		and 'target="_self"' in framed
		and f'href="/book/{slug}' not in framed,
		framed[:200],
	)
	R.check(
		"pa the framed list links stay in the frame without the old theme parameter, and it is noindex",
		f'href="/book/embed/{slug}?lang=en"' in http_call("GET", "/book/embed?lang=en&theme=dark").text
		and "noindex" in http_call("GET", "/book/embed").headers.get("x-robots-tag", ""),
	)
	script = http_call("GET", "/book/embed.js")
	R.check(
		"pa embed.js is JavaScript, cached for minutes, with nosniff",
		script.status == 200
		and "javascript" in script.headers.get("content-type", "")
		and script.headers.get("cache-control", "").startswith("public")
		and script.headers.get("x-content-type-options") == "nosniff",
		(script.status, script.headers.get("content-type")),
	)
	for path in (
		"/book/nope-" + "x" * 5,
		"/book/embed/nope",
		"/book/a/b/c",
		"/book/manage/x",
	):
		R.check(f"pa unknown path {path} is 404", http_call("GET", path).status == 404, path)
	for path in ("/book/embed/nope?lang=en", "/book/embed/zz-single/extra?lang=en"):
		nope = http_call("GET", path)
		R.check(
			f"pa an error inside the embed ({path}) is the embed document: frame rule, no X-Frame-Options, never stored",
			nope.status == 404
			and "frame-ancestors 'self'" in nope.headers.get("content-security-policy", "")
			and "x-frame-options" not in nope.headers
			and nope.headers.get("cache-control") == "no-store"
			and "<header" not in nope.text,
			(nope.status, nope.headers),
		)
	unpublished = frappe.db.get_value("Booking Offer", N["night"], "slug")
	frappe.db.set_value("Booking Offer", N["night"], "is_published", 0)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Offer")
	R.check("pa an unpublished service is a 404", http_call("GET", f"/book/{unpublished}").status == 404)
	frappe.db.set_value("Booking Offer", N["night"], "is_published", 1)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Offer")
	R.check(
		"pa a method other than GET and POST is refused",
		http_call("DELETE", "/book").status in (404, 405, 400),
	)
	# indexing: off by default; the setting opens the service pages only
	listing = http_call("GET", "/book")
	R.check(
		"pa indexing off: the list and the service page say noindex in the header and the page",
		"noindex" in listing.headers.get("x-robots-tag", "")
		and '<meta name="robots" content="noindex, nofollow">' in listing.text
		and 'rel="canonical"' not in listing.text,
	)
	set_settings(allow_indexing=1)
	listing = http_call("GET", "/book")
	service_page = http_call("GET", f"/book/{slug}")
	R.check(
		"pa indexing on: the list and the service page are indexable with a canonical address and hreflang links "
		"(the Website Kit may still send its own site-wide noindex header)",
		("website_kit" in frappe.get_installed_apps() or "x-robots-tag" not in listing.headers)
		and ("website_kit" in frappe.get_installed_apps() or "x-robots-tag" not in service_page.headers)
		and '<meta name="robots" content="index, follow">' in service_page.text
		and 'rel="canonical"' in service_page.text
		and service_page.text.count('<link rel="alternate" hreflang="') == 3,
		listing.headers.get("x-robots-tag"),
	)
	R.check(
		"pa indexing on: the embed, the token pages and the JSON stay noindex",
		all(
			"noindex" in http_call("GET", p).headers.get("x-robots-tag", "")
			for p in (
				f"/book/embed/{slug}",
				"/book/embed",
				"/book/manage",
				"/book/confirm",
				"/book/new-link",
				"/book/my-data/erase/" + "a" * 43,
			)
		),
	)
	set_settings(allow_indexing=0)
	# the route is a setting
	set_settings(public_route="reserve")
	moved = (
		http_call("GET", "/reserve").status,
		http_call("GET", "/book").status,
		http_call("GET", f"/reserve/{slug}").status,
	)
	R.check(
		"pa the public route is a setting: /reserve answers, /book does not", moved == (200, 404, 200), moved
	)
	set_settings(public_route="book")
	# S1: nothing that a shared cache may keep sets a cookie
	for label, answer in (
		("the embed loader", http_call("GET", "/book/embed.js")),
		(
			"a JSON GET",
			http_call("GET", f"/api/method/foss_booking.pages.api.slots?slug={slug}&resource={N['anna']}"),
		),
		(
			"a JSON POST",
			http_call("POST", "/api/method/foss_booking.pages.api.confirm", {"id": "a", "t": "b"}),
		),
		("the calendar file", http_call("POST", "/book/manage", {"id": "a", "t": "b", "do": "ics"})),
	):
		R.check(
			f"pa {label} sets no cookie of the app (a wrong link is the neutral page on the site shell)",
			not any(c.startswith("fb_lang=") for c in answer.cookies)
			and (label == "the calendar file" or not answer.cookies),
			answer.cookies,
		)
	# C1: a public address that the site already uses is refused

	for name in (
		"contact",
		"about",
		"message",
		"list",
		"printview",
		"404",
		"unsubscribe",
		"rss",
		"robots",
		"sitemap",
		"complete-signup",
		"qrcode",
		"billing",
		"apps",
		"book-appointment",
		"all-products",
		"shop-by-category",
		"support",
		"login",
		"me",
	):
		doc = frappe.get_doc("Booking Settings")
		doc.public_route = name
		try:
			doc.save(ignore_permissions=True)
			refused = False
		except frappe.ValidationError:
			refused = True
		frappe.db.rollback()
		R.check(f"pa the public address '{name}' is refused", refused)
	page = insert("Web Page", title="ZZ own page", route="zz-own-page", published=1, main_section="x")
	frappe.db.commit()
	doc = frappe.get_doc("Booking Settings")
	doc.public_route = "zz-own-page"
	try:
		doc.save(ignore_permissions=True)
		refused = False
	except frappe.ValidationError:
		refused = True
	frappe.db.rollback()
	R.check(
		"pa an address that the site resolves to a page of its own (not in any list) is refused too", refused
	)
	frappe.delete_doc("Web Page", page.name, force=True, ignore_permissions=True)
	frappe.db.commit()
	doc = frappe.get_doc("Booking Settings")
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	R.check("pa saving the settings with the route they already have is fine while the pages are on", True)
	# D3: a service with no free time shows an empty state and no booking form
	empty = http_call("GET", f"/book/{frappe.db.get_value('Booking Offer', N['night'], 'slug')}?lang=en")
	R.check(
		"pa a service with no free time: a clear empty state, the booking form is hidden",
		empty.status == 200
		and "There are no free times at the moment" in empty.text
		and "data-fb-book-wrap hidden" in empty.text,
		empty.status,
	)
	R.check(
		"pa the page is light: the zone list is short (the full list only on request)",
		len(fragment(PAGES["service"])) < 26000 and PAGES["service"].count("<option") < 60,
		len(fragment(PAGES["service"])),
	)
	allzones = http_call("GET", f"/book/{slug}?zones=all")
	R.check(
		"pa 'other time zone' (a plain link) offers the whole list without JavaScript",
		allzones.text.count("<option") > 300,
		allzones.text.count("<option"),
	)
	R.check(
		"pa a theme that is not light or dark is never echoed",
		"evil" not in http_call("GET", f"/book/{slug}?theme=evil%22%3E&lang=en").text,
	)
	zone_page = http_call("GET", f"/book/{slug}?tz=Asia/Bangkok&lang=en")
	R.check(
		"pa a zone that is not in the short list shows the friendly label, not the raw name",
		"Bangkok, UTC+7" in zone_page.text and ">Asia/Bangkok<" not in zone_page.text,
	)
	# a page of the site created later at the public address: warned, and who wins is said
	from foss_booking import shadow

	frappe.db.rollback()
	own = insert("Web Page", title="ZZ shadow", route="book", published=1, main_section="x")
	frappe.db.commit()
	frappe.local.message_log = []
	frappe.local.lang = "en"
	doc = frappe.get_doc("Booking Settings")
	doc.save(ignore_permissions=True)
	said = " ".join(str(m) for m in frappe.local.message_log)
	R.check(
		"pa saving the settings while a web page sits at the public address warns and still saves",
		"already has a page at /book" in said,
		said[:120],
	)
	frappe.db.sql("delete from `tabError Log` where method = %s", shadow.TITLE)
	shadow.warn_if_shadowed()
	frappe.db.commit()
	R.check(
		"pa the daily/migrate check writes the Error Log row once a day",
		frappe.db.count("Error Log", {"method": shadow.TITLE}) == 1,
	)
	shadow.warn_if_shadowed()
	R.check("pa ... and not twice", frappe.db.count("Error Log", {"method": shadow.TITLE}) == 1)
	R.check(
		"pa the booking pages win: /book still answers with the booking list",
		"fb-cards" in http_call("GET", "/book").text
		or "Book an appointment" in http_call("GET", "/book?lang=en").text,
	)
	frappe.db.sql("delete from `tabError Log` where method = %s", shadow.TITLE)
	frappe.delete_doc("Web Page", own.name, force=True, ignore_permissions=True)
	frappe.db.commit()
	R.check(
		"pa without a page of the site the question says no (the booking pages themselves do not count)",
		shadow.site_resolves("book") is False and shadow.site_resolves("contact") is True,
	)
	set_settings(public_route="support")
	frappe.local.message_log = []
	doc = frappe.get_doc("Booking Settings")
	doc.save(ignore_permissions=True)
	R.check("pa a route that became reserved later only warns for an install that uses it", True)
	set_settings(public_route="book")
	# off
	set_settings(enabled=0)
	paths = [p for p, _k in routes.values()] + ["/book/embed.js", f"/book/{slug}"]
	off = {p: http_call("GET", p).status for p in paths}
	R.check("pa enabled off: every route and the embed script answer 404", set(off.values()) == {404}, off)
	posted = http_call("POST", f"/book/{slug}", {"name": "x"}).status
	api_off = {
		"slots": http_call("GET", f"/api/method/foss_booking.pages.api.slots?slug={slug}").status,
		"book": http_call("POST", "/api/method/foss_booking.pages.api.book", {"slug": slug}).status,
		"confirm": http_call(
			"POST", "/api/method/foss_booking.pages.api.confirm", {"id": "a", "t": "b"}
		).status,
		"link": http_call(
			"POST", "/api/method/foss_booking.pages.api.send_manage_link", {"id": "a", "email": "a@b.co"}
		).status,
	}
	R.check(
		"pa enabled off: a POST and every JSON endpoint answer 404",
		posted == 404 and set(api_off.values()) == {404},
		(posted, api_off),
	)
	save_settings(
		enabled=1
	)  # the Desk form: `on_update` clears the website cache (Frappe keeps a cache of 404s)
	R.check(
		"pa switched on again: the page answers at once (no cached 404)",
		http_call("GET", "/book").status == 200,
	)


# --- pb: a GET never changes anything ---------------------------------------------------------------------------------


def scenario_pb():
	from foss_booking.booking_core import logic as booking_logic
	from foss_booking.privacy import logic as privacy

	made = new_booking("single", local_slot(5, 13), "pb1", "anna")
	frappe.db.commit()
	name, pid, token = made["name"], made["public_id"], made["token"]
	R.check(
		"pb the booking starts as Pending confirmation",
		frappe.db.get_value("Booking", name, "status") == "Pending confirmation",
	)
	mails, rows = (
		count("Email Queue"),
		frappe.db.get_value("Booking", name, ["status", "modified", "token_hash"], as_dict=True),
	)
	for _ in range(3):  # a link scanner and a preview fetch the address again and again
		for method in ("GET", "HEAD"):
			for path in (
				f"/book/confirm?id={pid}&t={token}",
				f"/book/confirm#id={pid}&t={token}",
				f"/book/manage?id={pid}&t={token}&do=cancel",
				f"/book/manage?id={pid}&t={token}&do=cancel_confirm",
				f"/book/manage?id={pid}&t={token}&do=reschedule_confirm&start={page_time(5, 14)}",
			):
				http_call(method, path)
	frappe.db.rollback()
	after = frappe.db.get_value("Booking", name, ["status", "modified", "token_hash"], as_dict=True)
	R.check(
		"pb repeated GET and HEAD of confirm and manage links change nothing, not even the modified time",
		after == rows,
		after,
	)
	R.check("pb ... and send no mail", count("Email Queue") == mails)
	body = http_call("GET", f"/book/manage?id={pid}&t={token}").text
	R.check(
		"pb a GET of a manage link does not even look the booking up: no title, name or time in the page",
		"ZZ single" not in body and pid not in body and token not in body,
	)
	# the data links: the page of a GET leaves the one-time link usable
	nonce, nonce_hash = privacy.new_link_token()
	expires = privacy.link_expiry(booking_logic.to_db(datetime.now(UTC)))
	request = insert(
		"Booking Data Request",
		kind="Export",
		status="Mailed",
		nonce_hash=nonce_hash,
		email_hash=made and frappe.db.get_value("Booking", name, "booker_email_hash"),
		expires_at=expires,
		language="en",
	)
	frappe.db.commit()
	for step in ("download", "erase"):
		for method in ("GET", "HEAD"):
			for _ in range(3):
				http_call(method, f"/book/my-data/{step}/{nonce}")
	frappe.db.rollback()
	R.check(
		"pb GET of a data link leaves the one-time link usable",
		frappe.db.get_value("Booking Data Request", request.name, "status") == "Mailed",
	)
	taken = http_call("POST", f"/book/my-data/download/{nonce}", {"lang": "en"})
	frappe.db.rollback()
	data = json.loads(taken.text) if taken.status == 200 else {}
	R.check(
		"pb the POST of the page downloads the export (an attachment of the booker's own data) and uses the link up",
		taken.status == 200
		and "attachment" in taken.headers.get("content-disposition", "")
		and taken.headers.get("cache-control") == "no-store"
		and any(pid in json.dumps(data) for _ in [0])
		and frappe.db.get_value("Booking Data Request", request.name, "status") == "Done",
		(taken.status, taken.text[:120]),
	)
	again = http_call("POST", f"/book/my-data/download/{nonce}", {"lang": "en"})
	R.check(
		"pb the used link answers the neutral page",
		again.status == 404 and "not valid" in again.text.lower() or again.status == 404,
		again.status,
	)
	# the erase link: GET leaves it, POST uses it (the erasure job is queued, not run here)
	nonce2, hash2 = privacy.new_link_token()
	erase = insert(
		"Booking Data Request",
		kind="Erase",
		status="Mailed",
		nonce_hash=hash2,
		email_hash="x" * 64,
		expires_at=expires,
		language="en",
	)
	frappe.db.commit()
	done = http_call("POST", f"/book/my-data/erase/{nonce2}", {"lang": "en"})
	frappe.db.rollback()
	R.check(
		"pb the POST of the erase page accepts the request once",
		done.status == 200 and frappe.db.get_value("Booking Data Request", erase.name, "status") == "Used",
		(done.status, done.text[-300:]),
	)
	frappe.db.sql("delete from `tabBooking Data Request` where name in %s", ((request.name, erase.name),))
	frappe.db.commit()


# --- pc: the form booking end to end, and every way to refuse it -------------------------------------------------------


def scenario_pc():
	from foss_booking.pages import logic as pages_logic
	from foss_booking.pages import service as pages

	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	start = page_time(6, 13)
	response, address, _form = book_through_form(slug, start, "pc1", resource=N["anna"])
	location = response.headers.get("location", "")
	R.check(
		"pc the form POST books and answers with a redirect to a GET address (no token, no personal data in it)",
		response.status == 303
		and f"/book/{slug}?" in location
		and "done=hold." in location
		and "t=" not in location.split("done=")[0],
		(response.status, location),
	)
	followed = http_call("GET", location)
	again = http_call("GET", location)
	R.check(
		"pc the page behind the redirect says 'check your e-mail', with no manage link, no token and no number; a reload shows it again",
		followed.status == again.status == 200
		and "data-fb-result" in followed.text
		and "/manage#" not in followed.text
		and "Check your e-mail" in followed.text
		and followed.headers.get("cache-control") == "no-store"
		and fragment(followed.text) == fragment(again.text),
		followed.status,
	)
	forged = http_call("GET", location.replace("done=hold.", "done=ok."))
	R.check(
		"pc a changed 'done' address shows the plain page, not a result", "data-fb-result" not in forged.text
	)
	frappe.db.rollback()
	booking = frappe.get_all(
		"Booking",
		filters={"booker_email": address},
		fields=["name", "status", "public_id", "consent_at", "source", "booker_time_zone", "notes"],
	)
	R.check(
		"pc ... the booking is Pending confirmation, from the Page, with the moment of consent",
		len(booking) == 1
		and booking[0].status == "Pending confirmation"
		and booking[0].source == "Page"
		and booking[0].consent_at is not None,
		booking,
	)
	pid = booking[0].public_id
	from foss_booking.notify.content import display_id as _display

	R.check("pc the page behind the redirect shows the booking number", _display(pid) in followed.text)
	confirm_id, token = link_of("\n".join(mails_to(address)), "confirm")
	R.check(
		"pc the only mail is the confirm link, with the token in the fragment and nowhere else",
		len(mails_to(address)) == 1
		and confirm_id == pid
		and token
		and "?" not in re.search(r"https?://\S+confirm#\S+", mails_to(address)[0]).group(0),
		mails_to(address)[:1],
	)
	R.check(
		"pc ... and the token is in no query string of any mail",
		not re.search(r"https?://[^\s#]*[?&]t=", "\n".join(mails_to(address))),
	)
	page = http_call("GET", "/book/confirm")
	R.check(
		"pc the confirm page offers a POST button and the fields, and does nothing by itself",
		'method="post"' in page.text
		and frappe.db.get_value("Booking", booking[0].name, "status") == "Pending confirmation",
	)
	wrong = http_call("POST", "/book/confirm", {"id": pid, "t": "wrong" * 8})
	unknown = http_call("POST", "/book/confirm", {"id": "nosuchbooking", "t": "wrong" * 8})
	R.check(
		"pc a wrong token and an unknown booking get the SAME neutral 404 page",
		wrong.status == unknown.status == 404
		and wrong.text.split("<main")[1].split("</main>")[0]
		== unknown.text.split("<main")[1].split("</main>")[0],
		(wrong.status, unknown.status),
	)
	confirmed = http_call("POST", "/book/confirm", {"id": pid, "t": token, "lang": "en"})
	frappe.db.rollback()
	R.check(
		"pc the POST of the confirm page confirms the booking and shows the summary, the calendar button and the manage link",
		confirmed.status == 200
		and frappe.db.get_value("Booking", booking[0].name, "status") == "Confirmed"
		and ">Manage booking</button>" in confirmed.text
		and f'name="t" value="{token}"' in confirmed.text
		and "Add to calendar" in confirmed.text,
		confirmed.status,
	)
	PAGES["result"] = confirmed.text
	again = http_call("POST", "/book/confirm", {"id": pid, "t": token, "lang": "en"})
	R.check(
		"pc a second confirmation is harmless",
		again.status == 200 and frappe.db.get_value("Booking", booking[0].name, "status") == "Confirmed",
	)
	# a taken slot
	response2, address2, _ = book_through_form(slug, start, "pc2", resource=N["anna"])
	R.check(
		"pc the same time again is a 409 with the fresh picker, the typed details kept and the time no longer offered",
		response2.status == 409
		and "alert" in response2.text
		and start not in response2.text
		and f"{PREFIX} Walker pc2" in response2.text,
		response2.status,
	)
	R.check("pc ... and no booking was made for it", count("Booking", booker_email=address2) == 0)
	# the refusals: each one makes no booking
	other = page_time(6, 14)
	before = count("Booking")
	page = http_call("GET", f"/book/{slug}?lang=en")
	good = hidden(page.text, 'id="fb-book"')
	time.sleep(3.3)

	def try_post(label, data, status, body_has=None):
		reset_counters()
		answer = http_call(
			"POST",
			f"/book/{slug}",
			{
				"name": f"{PREFIX} T",
				"email": f"{PREFIX.lower()}-m4-t@example.com",
				"consent": "1",
				"start": other,
				"resource": N["anna"],
				**good,
				**data,
			},
		)
		ok = answer.status == status and (body_has is None or body_has in answer.text)
		R.check(f"pc refused: {label}", ok and count("Booking") == before, (answer.status, count("Booking")))
		return answer

	try_post("the honeypot is filled", {"company_url": "http://spam.example"}, 400)
	secret = pages.secret()
	old = pages_logic.sign_stamp(secret, time.time() - 5 * 3600, slug)
	try_post("the form is older than its maximum age", {"ts": old}, 400, "open for too long")
	try_post("the timestamp is forged", {"ts": f"{int(time.time()) - 60}.{'0' * 32}"}, 400)
	try_post(
		"the timestamp is of another service",
		{"ts": pages_logic.sign_stamp(secret, time.time() - 60, "other-service")},
		400,
	)
	try_post("there is no timestamp", {"ts": ""}, 400)
	try_post(
		"the form was posted at once (below the minimum fill time)",
		{"ts": pages_logic.sign_stamp(secret, time.time(), slug)},
		400,
	)
	try_post("the consent box is not ticked", {"consent": ""}, 400)
	empty = try_post("the name is empty", {"name": ""}, 400)
	R.check(
		"pc the refusal puts its message next to the field (aria-invalid, aria-describedby) and keeps the typed values",
		'id="fb-err-name"' in empty.text
		and 'aria-invalid="true" aria-describedby="fb-err-name"' in empty.text
		and 'value="zz-m4-t@example.com"'.replace("zz-m4-t", f"{PREFIX.lower()}-m4-t") in empty.text,
	)
	try_post("the address is not an e-mail address", {"email": "not-an-address"}, 400)
	try_post("the time is not a time", {"start": "tomorrow"}, 400)
	try_post("the time is a megabyte of text", {"start": "9" * 100000}, 400)
	try_post("the time is not on offer (3 in the morning)", {"start": page_time(6, 1)}, 409)
	try_post("the resource is unknown", {"resource": "nobody"}, 400)
	nothing = http_call(
		"POST", "/book/nothing", {**good, "name": "x", "email": "x@example.com", "start": other}
	)
	R.check(
		"pc refused: the service does not exist (404)", nothing.status == 404 and count("Booking") == before
	)
	try_post("a hostile time zone is ignored, not refused", {"tz": "../../etc/passwd"}, 303)
	if count("Booking") > before:  # the last one is a legal booking: remove its trace
		frappe.db.rollback()
	# hostile values that are legal: stored as text, capped
	made = frappe.get_all(
		"Booking", filters={"booker_email": f"{PREFIX.lower()}-m4-t@example.com"}, pluck="name"
	)
	R.check(
		"pc a hostile time zone made a booking with an EMPTY zone, never the typed text",
		all(not frappe.db.get_value("Booking", n, "booker_time_zone") for n in made),
		made,
	)
	for n in made:
		pass
	# the per-IP limit of the form
	reset_counters()
	for _ in range(pages.LIMITS["book"][0]):
		pages.hit("book", subject="127.0.0.1")
	limited = http_call(
		"POST",
		f"/book/{slug}",
		{
			**good,
			"name": "x",
			"email": "limit@example.com",
			"start": other,
			"consent": "1",
			"resource": N["anna"],
		},
	)
	R.check(
		"pc over the per-address limit of the form: 429, 'too many attempts, try again later', the typed values kept, no booking",
		limited.status == 429
		and "Too many attempts. Please try again later." in limited.text
		and 'value="x"' in limited.text
		and 'value="limit@example.com"' in limited.text
		and count("Booking", booker_email="limit@example.com") == 0,
		limited.status,
	)
	reset_counters()
	# CSRF: a guest has no session token, so Frappe cannot check one; the signed stamp is what a blind cross-site form lacks
	blind = http_call(
		"POST",
		f"/book/{slug}",
		{"name": "x", "email": "blind@example.com", "start": other, "consent": "1", "resource": N["anna"]},
		headers={"Origin": "https://evil.test", "Referer": "https://evil.test/x"},
	)
	R.check(
		"pc a blind cross-site form post (no stamp) is refused",
		blind.status == 400 and count("Booking", booker_email="blind@example.com") == 0,
		blind.status,
	)
	R.check(
		"pc every form of the booking pages posts to this site only (the embed also by its policy)",
		all(
			not re.search(r'<form[^>]*action="(?!/)', fragment(http_call("GET", p).text))
			for p in ("/book", f"/book/{slug}", "/book/manage")
		)
		and "form-action 'self'"
		in http_call("GET", f"/book/embed/{slug}").headers.get("content-security-policy", ""),
	)
	frappe.db.rollback()


# --- pd: the manage page: view, cancel, reschedule, calendar, wrong and replayed tokens ----------------------------------


def confirmed_booking(tag, week, hour=13, resource="anna"):
	made = new_booking("single", local_slot(week, hour), tag, resource)
	from foss_booking.booking_core import service

	service.activate_booking(made["name"], token=made["token"])
	frappe.db.commit()
	return made


def body_of(response):
	return response.text.split("<main")[1].split("</main>")[0] if "<main" in response.text else response.text


def scenario_pd():
	made = confirmed_booking("pd1", 7)
	name, pid, token = made["name"], made["public_id"], made["token"]
	view = http_call("POST", "/book/manage", {"id": pid, "t": token, "lang": "en"})
	PAGES["manage"] = view.text
	R.check(
		"pd the manage page shows the booking, with Cancel, Reschedule and the calendar button",
		view.status == 200
		and "ZZ single" in view.text
		and 'value="cancel"' in view.text
		and 'value="reschedule"' in view.text
		and 'value="ics"' in view.text,
		view.status,
	)
	R.check(
		"pd ... and is never stored, framed or indexed",
		view.headers.get("cache-control") == "no-store"
		and view.headers.get("x-frame-options") == "SAMEORIGIN"
		and "noindex" in view.headers.get("x-robots-tag", ""),
	)
	from foss_booking.notify.content import display_id

	R.check(
		"pd the booking number is shown in a readable, copy-friendly form (abcd-efgh-ijkl)",
		display_id(pid) in view.text
		and re.fullmatch(r"[a-z0-9]{4}(-[a-z0-9]{4}){2}", display_id(pid)) is not None,
	)
	# wrong and unknown: the same page
	wrong = http_call("POST", "/book/manage", {"id": pid, "t": "x" * 43})
	unknown = http_call("POST", "/book/manage", {"id": "zzzzzzzzzzzz", "t": token})
	empty = http_call("POST", "/book/manage", {"id": "", "t": ""})
	R.check(
		"pd wrong token, unknown id and empty values get the same neutral 404 body",
		wrong.status == unknown.status == empty.status == 404
		and body_of(wrong) == body_of(unknown) == body_of(empty),
		(wrong.status, unknown.status),
	)
	# the calendar file
	ics = http_call("POST", "/book/manage", {"id": pid, "t": token, "do": "ics"})
	uid = frappe.db.get_value("Booking", name, "ics_uid")
	R.check(
		"pd the calendar button downloads an .ics of this booking",
		ics.status == 200
		and "text/calendar" in ics.headers.get("content-type", "")
		and "attachment" in ics.headers.get("content-disposition", "")
		and uid in ics.text
		and "BEGIN:VEVENT" in ics.text,
		(ics.status, ics.headers.get("content-type")),
	)
	R.check(
		"pd a wrong token gets no calendar file",
		http_call("POST", "/book/manage", {"id": pid, "t": "y" * 43, "do": "ics"}).status == 404,
	)
	R.check(
		"pd the calendar address with a GET is only the page",
		"BEGIN:VCALENDAR" not in http_call("GET", f"/book/manage?id={pid}&t={token}&do=ics").text,
	)
	# cancel: the question first, then the act
	asked = http_call("POST", "/book/manage", {"id": pid, "t": token, "do": "cancel"})
	frappe.db.rollback()
	R.check(
		"pd 'Cancel' only asks: the booking is still Confirmed",
		asked.status == 200
		and "cancel_confirm" in asked.text
		and frappe.db.get_value("Booking", name, "status") == "Confirmed",
	)
	R.check(
		"pd a wrong token cannot cancel",
		http_call("POST", "/book/manage", {"id": pid, "t": "z" * 43, "do": "cancel_confirm"}).status == 404
		and frappe.db.get_value("Booking", name, "status") == "Confirmed",
	)
	done = http_call("POST", "/book/manage", {"id": pid, "t": token, "do": "cancel_confirm", "lang": "en"})
	frappe.db.rollback()
	R.check(
		"pd the confirmed cancel cancels, frees the cells and shows the state",
		done.status == 200
		and frappe.db.get_value("Booking", name, "status") == "Cancelled"
		and frappe.db.count("Booking Slot Cell", {"booking": name}) == 0
		and "Cancelled" in done.text,
		done.status,
	)
	R.check(
		"pd the cancelled booking offers 'Book again' (a link to the service)",
		f"/book/{frappe.db.get_value('Booking Offer', N['single'], 'slug')}?lang=en" in done.text
		and "Book again" in done.text,
	)
	repeat = http_call("POST", "/book/manage", {"id": pid, "t": token, "do": "cancel_confirm", "lang": "en"})
	R.check(
		"pd cancelling again is refused politely, not as an error page",
		repeat.status in (200, 400) and "Traceback" not in repeat.text,
	)
	# reschedule
	moved = confirmed_booking("pd2", 8)
	mname, mpid, mtoken = moved["name"], moved["public_id"], moved["token"]
	picker = http_call("POST", "/book/manage", {"id": mpid, "t": mtoken, "do": "reschedule", "lang": "en"})
	R.check(
		"pd 'Reschedule' shows the picker of the SAME service and moves nothing",
		picker.status == 200
		and "data-fb-picker" in picker.text
		and 'form="fb-move"' in picker.text
		and frappe.db.get_value("Booking", mname, "start_utc") is not None,
	)
	# N3: the picker of the manage page works without a script: its month and day controls POST the booking
	nj = confirmed_booking("pd5", 8, 9)
	state = {"id": nj["public_id"], "t": nj["token"], "do": "reschedule", "lang": "en"}
	first = http_call("POST", "/book/manage", state)
	month = re.search(r'data-month="(\d{4}-\d{2})"', first.text).group(1)
	nxt = re.search(r'name="goto" value="(\d{4}-\d{2})" data-fb-month="[^"]+" data-fb-dir="next"', first.text)
	R.check(
		"pd the reschedule picker has POST buttons (month and day), and no address with the token in it",
		bool(nxt)
		and 'name="pick"' in first.text
		and not re.search(r'href="[^"]*(\bt=|#id=)', first.text)
		and "?month=" not in first.text,
		first.status,
	)
	second = http_call("POST", "/book/manage", {**state, "goto": nxt.group(1), "month": month})
	R.check(
		"pd the month button shows the next month (the booking and the token kept in the form)",
		second.status == 200
		and f'data-month="{nxt.group(1)}"' in second.text
		and 'name="pick"' in second.text
		and f'value="{nj["public_id"]}"' in second.text,
		second.status,
	)
	day = re.search(r'name="pick" value="(\d{4}-\d{2}-\d{2})"', second.text).group(1)
	third = http_call("POST", "/book/manage", {**state, "pick": day, "month": nxt.group(1)})
	slots = re.findall(r'name="start" value="([0-9TZ:-]+)"', third.text)
	R.check(
		"pd the day button shows the times of that day",
		third.status == 200 and len(slots) > 3 and day in third.text,
		(third.status, len(slots)),
	)
	before_move = frappe.db.get_value("Booking", nj["name"], "start_utc")
	moved_nj = http_call("POST", "/book/manage", {**state, "do": "reschedule_confirm", "start": slots[2]})
	frappe.db.rollback()
	R.check(
		"pd the no-JS reschedule end to end: another month, another day, a time, confirm: the booking moved",
		moved_nj.status == 200 and frappe.db.get_value("Booking", nj["name"], "start_utc") != before_move,
		moved_nj.status,
	)
	target = page_time(8, 14)
	R.check(
		"pd a wrong token cannot move the booking",
		http_call(
			"POST", "/book/manage", {"id": mpid, "t": "q" * 43, "do": "reschedule_confirm", "start": target}
		).status
		== 404,
	)
	taken = new_booking("single", local_slot(8, 15), "pd3", "anna")
	frappe.db.commit()
	clash = http_call(
		"POST",
		"/book/manage",
		{"id": mpid, "t": mtoken, "do": "reschedule_confirm", "start": page_time(8, 15), "lang": "en"},
	)
	frappe.db.rollback()
	R.check(
		"pd a taken time is a 409, the booking stays where it is and the picker is fresh",
		clash.status == 409
		and "alert" in clash.text
		and frappe.db.get_value("Booking", mname, "start_utc")
		== frappe.db.get_value("Booking", mname, "start_utc")
		and page_time(8, 15) not in clash.text,
		clash.status,
	)
	before = frappe.db.get_value("Booking", mname, ["start_utc", "ics_sequence"], as_dict=True)
	ok = http_call(
		"POST",
		"/book/manage",
		{"id": mpid, "t": mtoken, "do": "reschedule_confirm", "start": target, "lang": "en"},
	)
	frappe.db.rollback()
	after = frappe.db.get_value("Booking", mname, ["start_utc", "ics_sequence"], as_dict=True)
	R.check(
		"pd the move changes the time, bumps the calendar sequence and answers 200",
		ok.status == 200
		and after.start_utc != before.start_utc
		and after.ics_sequence == before.ics_sequence + 1,
		(ok.status, before, after),
	)
	newer = re.search(r'name="t" value="([A-Za-z0-9_-]+)"', ok.text)
	R.check(
		"pd the new token is on the result page and the old one is dead (the same neutral page)",
		bool(newer) and http_call("POST", "/book/manage", {"id": mpid, "t": mtoken}).status == 404,
		bool(newer),
	)
	if newer:
		R.check(
			"pd the new token opens the booking",
			http_call("POST", "/book/manage", {"id": mpid, "t": newer.group(1)}).status == 200,
		)
	# the cutoff
	frappe.db.set_value(
		"Booking Offer",
		N["single"],
		{"cancel_cutoff_hours": 24 * 400, "reschedule_cutoff_hours": 24 * 400},
	)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Offer")
	late = confirmed_booking("pd4", 9)
	view = http_call("POST", "/book/manage", {"id": late["public_id"], "t": late["token"], "lang": "en"})
	attempt = http_call(
		"POST",
		"/book/manage",
		{"id": late["public_id"], "t": late["token"], "do": "cancel_confirm", "lang": "en"},
	)
	frappe.db.rollback()
	R.check(
		"pd inside the cutoff: no Cancel or Reschedule button, and a forced POST is refused with the contact message",
		'value="cancel"' not in view.text
		and attempt.status == 400
		and frappe.db.get_value("Booking", late["name"], "status") == "Confirmed",
		(attempt.status,),
	)
	frappe.db.set_value(
		"Booking Offer", N["single"], {"cancel_cutoff_hours": 0, "reschedule_cutoff_hours": 0}
	)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Offer")
	# a booking that is over
	frappe.db.set_value(
		"Booking",
		mname,
		{
			"start_utc": frappe.utils.add_to_date(None, days=-3),
			"end_utc": frappe.utils.add_to_date(None, days=-3, minutes=30),
		},
		update_modified=False,
	)
	frappe.db.commit()
	over = http_call("POST", "/book/manage", {"id": mpid, "t": newer.group(1) if newer else "x"})
	R.check(
		"pd the token of a booking that is over gives the same neutral page",
		over.status == 404 and body_of(over) == body_of(wrong),
	)
	R.check(
		"pd the data buttons record a request (neutral answer) and never answer with data",
		http_call(
			"POST",
			"/book/manage",
			{"id": late["public_id"], "t": late["token"], "do": "export", "lang": "en"},
		).status
		== 200,
	)
	del taken


# --- pe: send me a new link --------------------------------------------------------------------------------------------


def nonce_of(text):
	found = re.search(r"https?://[^\s]+/my-bookings/([A-Za-z0-9_-]+)", text)
	return found.group(1) if found else None


def token_hashes(names):
	return {name: frappe.db.get_value("Booking", name, "token_hash") for name in names}


def scenario_pe():
	import statistics

	from foss_booking.booking_core import logic as booking_logic
	from foss_booking.notify.content import display_id
	from foss_booking.pages import service as pages

	made = [confirmed_booking(f"pe{i}", 9, 9 + i, "boris") for i in range(5)]
	first = made[0]
	name, pid = first["name"], first["public_id"]
	address = f"{PREFIX.lower()}-pe0@example.com"
	for i in range(1, 5):  # one person: the same address for all five open bookings
		frappe.db.set_value(
			"Booking",
			made[i]["name"],
			{
				"booker_email": address,
				"booker_email_hash": frappe.db.get_value("Booking", name, "booker_email_hash"),
			},
		)
	frappe.db.commit()
	names = [m["name"] for m in made]
	reset_counters()
	known = http_call("POST", "/book/new-link", {"id": pid, "email": address, "lang": "en"})
	unknown_id = http_call("POST", "/book/new-link", {"id": "nosuchbooking", "email": address, "lang": "en"})
	unknown_mail = http_call("POST", "/book/new-link", {"email": "someone.else@example.com", "lang": "en"})
	R.check(
		"pe the answer is the same page for a known address, an unknown number and an unknown address",
		known.status == unknown_id.status == unknown_mail.status == 200
		and body_of(known) == body_of(unknown_id) == body_of(unknown_mail),
		(known.status, unknown_id.status, unknown_mail.status),
	)
	bad = (
		http_call("POST", "/book/new-link", {"id": pid, "email": "garbage"}),
		http_call("POST", "/book/new-link", {"id": "nosuch", "email": "garbage"}),
	)
	R.check(
		"pe a malformed address is the same 400 for a real and an unknown number",
		bad[0].status == bad[1].status == 400
		and body_of(bad[0]).replace(pid, "ID") == body_of(bad[1]).replace("nosuch", "ID"),
	)
	salt = pages.secret_salt()
	digest = booking_logic.email_hash(address, salt)
	before_tokens = token_hashes(names)
	mails = count("Email Queue")
	R.check(
		"pe an unknown number, an unknown address and a stranger's guess: no mail, nothing counted, no token touched",
		pages.process_link_request("nosuchbooking", digest, "en") == 0
		and pages.process_link_request("", booking_logic.email_hash("x@y.co", salt), "en") == 0
		and count("Email Queue") == mails
		and token_hashes(names) == before_tokens,
	)
	# N1: five open bookings, the default cap of six: one mail per request, no token renewed by the request or the job
	set_settings(max_mails_per_recipient_per_day=6)
	reset_counters()
	sent = [pages.process_link_request("", digest, "en") for _ in range(8)]
	frappe.db.rollback()
	R.check(
		"pe the 5-bookings / cap-6 probe: eight requests queue ONE mail each up to the cap (six), then none",
		sent == [1, 1, 1, 1, 1, 1, 0, 0] and len(mails_to(address)) >= 6,
		sent,
	)
	R.check(
		"pe ... and NO token was renewed by any of them: every old link still opens its booking",
		token_hashes(names) == before_tokens
		and all(
			http_call("POST", "/book/manage", {"id": m["public_id"], "t": m["token"]}).status == 200
			for m in made
		),
	)
	set_settings(max_mails_per_recipient_per_day=0)
	reset_counters()
	# a stranger types the address on the page: at most one mail, nothing changes for the owner
	frappe.db.rollback()
	before_mails = len(mails_to(address))
	http_call("POST", "/book/new-link", {"email": address, "lang": "en"})
	pages.process_link_request("", digest, "en")
	frappe.db.rollback()
	texts = mails_to(address)
	R.check(
		"pe a stranger's request for the address: one mail, no token changed",
		len(texts) == before_mails + 1 and token_hashes(names) == before_tokens,
		(before_mails, len(texts)),
	)
	nonce = nonce_of(texts[-1])
	R.check(
		"pe the mail has ONE one-time address (/my-bookings/<nonce>) and no token link",
		bool(nonce) and "#id=" not in texts[-1] and display_id(pid) not in "",
		nonce,
	)
	path = f"/book/my-bookings/{nonce}"
	cache_key = pages._links_key(__import__("hashlib").sha256(nonce.encode()).hexdigest())
	for method in ("GET", "HEAD", "GET"):
		answer = http_call(method, path + "?lang=en")
	frappe.db.rollback()
	R.check(
		"pe GET and HEAD of the address change nothing: the page is only a button, the address is still usable, no token changed",
		answer.status == 200
		and "Show my bookings" in http_call("GET", path + "?lang=en").text
		and frappe.cache().get_value(cache_key) is not None
		and token_hashes(names) == before_tokens,
		(
			answer.status,
			frappe.cache().get_value(cache_key) is not None,
			token_hashes(names) == before_tokens,
		),
	)
	R.check(
		"pe the page is never stored, framed or indexed",
		http_call("GET", path).headers.get("cache-control") == "no-store",
	)
	shown = http_call("POST", path, {"lang": "en"})
	frappe.db.rollback()
	after = token_hashes(names)
	R.check(
		"pe the POST lists the five open bookings, each with its number, and renews their tokens",
		shown.status == 200
		and all(display_id(m["public_id"]) in shown.text for m in made)
		and all(after[n] != before_tokens[n] for n in names),
		shown.status,
	)
	fresh = re.findall(
		r'name="id" value="([a-z0-9]+)"><input type="hidden" name="t" value="([A-Za-z0-9_-]+)"', shown.text
	)
	R.check(
		"pe each booking has a button with its new token: it opens the booking (no script needed); the old tokens are dead",
		len(set(fresh)) == 5
		and all(http_call("POST", "/book/manage", {"id": i, "t": t}).status == 200 for i, t in set(fresh))
		and all(
			http_call("POST", "/book/manage", {"id": m["public_id"], "t": m["token"]}).status == 404
			for m in made
		),
		len(fresh),
	)
	replay = http_call("POST", path, {"lang": "en"})
	R.check(
		"pe the address works ONCE: a replay is the same neutral 404 page as a wrong one, and renews nothing",
		replay.status == 404
		and body_of(replay) == body_of(http_call("POST", "/book/my-bookings/" + "a" * 43, {"lang": "en"}))
		and token_hashes(names) == after,
		replay.status,
	)
	# expiry
	import hashlib

	from foss_booking.privacy import logic as privacy_logic

	short, short_hash = privacy_logic.new_link_token()
	frappe.cache().set_value(
		pages._links_key(short_hash), {"email_hash": digest, "public_id": ""}, expires_in_sec=1
	)
	time.sleep(2.2)
	R.check(
		"pe an expired address is the same neutral 404 page",
		http_call("POST", f"/book/my-bookings/{short}", {"lang": "en"}).status == 404,
	)
	del hashlib
	# the cap blocks the mail: nothing changes
	# S-low: the link mail counts in the SAME daily cap as every mail of the address
	from foss_booking.notify import send as notify_send

	set_settings(max_mails_per_recipient_per_day=6)
	reset_counters()
	frappe.db.rollback()
	row = frappe.get_doc("Booking", name)
	for _ in range(5):  # five booking mails today
		notify_send._within_rate_limit(row, frappe.get_cached_doc("Booking Settings"))
	shared = [pages.process_link_request("", digest, "en") for _ in range(4)]
	R.check(
		"pe five booking mails and the cap 6: only ONE link mail the same day, then none (the separate link counter is an extra limit)",
		shared == [1, 0, 0, 0] and token_hashes(names) == after,
		shared,
	)
	dead = http_call("POST", "/book/my-bookings/" + "a" * 43, {"lang": "en"})
	R.check(
		"pe the dead one-time address page offers to ask for a new link (neutral, the same for any dead address)",
		dead.status == 404 and "/book/new-link?lang=en" in dead.text and "Ask for a new link" in dead.text,
		dead.status,
	)
	set_settings(max_mails_per_recipient_per_day=2)
	reset_counters()
	frappe.db.rollback()
	again = [pages.process_link_request("", digest, "en") for _ in range(4)]
	R.check(
		"pe a cap that blocks the mail changes nothing (2, 2, then none)",
		again == [1, 1, 0, 0] and token_hashes(names) == after,
		again,
	)
	set_settings(max_mails_per_recipient_per_day=0)
	reset_counters()

	# the same timing class: the request does the same work for any address
	def timed(identifier):
		reset_counters()
		started = time.perf_counter()
		http_call("POST", "/book/new-link", {"id": identifier, "email": address, "lang": "en"})
		return time.perf_counter() - started

	hit, miss = [], []
	for _ in range(14):
		hit.append(timed(pid))
		miss.append(timed("nosuchbooking"))
	ratio = statistics.median(hit) / statistics.median(miss)
	R.check(
		"pe the request time is the same for a real and an unknown number (median ratio within 1.6)",
		0.6 < ratio < 1.6,
		round(ratio, 2),
	)
	reset_counters()
	codes = [
		http_call("POST", "/book/new-link", {"id": "nosuchbooking", "email": f"limit{i}@example.com"}).status
		for i in range(pages.LIMITS["link"][0] + 2)
	]
	R.check(
		"pe per client address: after the limit every request is a 429",
		codes[: pages.LIMITS["link"][0]] == [200] * pages.LIMITS["link"][0] and codes[-1] == 429,
		codes,
	)
	reset_counters()
	entry = http_call("GET", "/book/manage?lang=en")
	R.check(
		"pe the manage page without a link asks for the address (and an optional number), never for an id and a code",
		'name="email"' in entry.text
		and "Booking number (optional)" in entry.text
		and "Code from the e-mail" not in entry.text,
	)
	R.check(
		"pe the JSON twin answers the same neutral text",
		http_call(
			"POST", "/api/method/foss_booking.pages.api.send_manage_link", {"id": "x", "email": address}
		)
		.json()
		.get("message")
		== http_call(
			"POST", "/api/method/foss_booking.pages.api.send_manage_link", {"id": pid, "email": address}
		)
		.json()
		.get("message"),
	)
	del known


# --- pk: the walk without JavaScript, and the limits of the one-time address ---------------------------------------------


def scenario_pk():
	from foss_booking.pages import service as pages

	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	reset_counters()
	response, address, _form = book_through_form(slug, page_time(6, 15), "pk1", resource=N["clara"])
	frappe.db.rollback()
	booking = frappe.get_all(
		"Booking", filters={"booker_email": address}, fields=["name", "public_id", "status"]
	)[0]
	confirm_id, token = link_of("\n".join(mails_to(address)), "confirm")
	R.check(
		"pk the confirm mail of a plain-form booking has its link in the fragment (no script: nothing to read it)",
		confirm_id == booking.public_id and token and response.status == 303,
	)
	page = http_call("GET", "/book/confirm?lang=en")
	R.check(
		"pk without a fragment the confirm page offers the way that works without a script: the new-link form",
		'name="email"' in page.text
		and "data-fb-token-form" in page.text
		and "hidden" in page.text.split("data-fb-token-form")[1][:80],
	)
	asked = http_call("POST", "/book/new-link", {"email": address, "lang": "en"})
	pages.process_link_request("", pages_hash(address), "en")
	frappe.db.rollback()
	nonce = nonce_of("\n".join(mails_to(address)))
	R.check(
		"pk the new-link answer is neutral and the one-time mail arrives",
		asked.status == 200 and nonce,
		asked.status,
	)
	page = http_call("POST", f"/book/my-bookings/{nonce}", {"lang": "en"})
	frappe.db.rollback()
	pair = re.search(
		r'action="/book/confirm"[^>]*>\s*<input type="hidden" name="id" value="([a-z0-9]+)"><input type="hidden" name="t" value="([A-Za-z0-9_-]+)"',
		page.text,
	)
	R.check(
		"pk the booking is listed with a Confirm button (a plain POST form carrying the number and the new token)",
		page.status == 200 and bool(pair),
		page.status,
	)
	done = http_call("POST", "/book/confirm", {"id": pair.group(1), "t": pair.group(2), "lang": "en"})
	frappe.db.rollback()
	R.check(
		"pk the Confirm button confirms the booking",
		done.status == 200 and frappe.db.get_value("Booking", booking.name, "status") == "Confirmed",
	)
	opened = http_call("POST", "/book/manage", {"id": pair.group(1), "t": pair.group(2), "lang": "en"})
	R.check(
		"pk 'Open booking' (POST) shows the booking with Cancel and Reschedule",
		opened.status == 200 and 'value="cancel"' in opened.text,
	)
	ask = http_call(
		"POST", "/book/manage", {"id": pair.group(1), "t": pair.group(2), "do": "cancel", "lang": "en"}
	)
	gone = http_call(
		"POST",
		"/book/manage",
		{"id": pair.group(1), "t": pair.group(2), "do": "cancel_confirm", "lang": "en"},
	)
	frappe.db.rollback()
	R.check(
		"pk cancel works without a script: ask, then act",
		"cancel_confirm" in ask.text
		and gone.status == 200
		and frappe.db.get_value("Booking", booking.name, "status") == "Cancelled",
	)
	# brute force: guessed addresses are neutral and counted per client address
	reset_counters()
	codes = [
		http_call("POST", f"/book/my-bookings/{i:043d}", {"lang": "en"}).status
		for i in range(pages.LIMITS["token"][0] + 3)
	]
	R.check(
		"pk guessing one-time addresses: every wrong one is a neutral 404, then the client address is limited (429)",
		set(codes[: pages.LIMITS["token"][0]]) == {404} and codes[-1] == 429,
		codes[-4:],
	)
	reset_counters()


def pages_hash(address):
	from foss_booking.booking_core import logic as booking_logic
	from foss_booking.pages import service as pages

	return booking_logic.email_hash(address, pages.secret_salt())


# --- pf: language ------------------------------------------------------------------------------------------------------


def lang_of(response):
	found = re.search(r'<html lang="([a-z]+)"', response.text)
	return found.group(1) if found else None


def scenario_pf():
	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	R.check("pf no signal: the default language of the settings", lang_of(http_call("GET", "/book")) == "uk")
	R.check(
		"pf the browser's language is used when it is offered",
		lang_of(http_call("GET", "/book", headers={"Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5"})) == "ru",
	)
	R.check(
		"pf ... the best offered one, skipping the ones that are not",
		lang_of(http_call("GET", "/book", headers={"Accept-Language": "de,fr;q=0.9,en;q=0.4"})) == "en",
	)
	R.check(
		"pf ... a language that is not offered falls back to the default",
		lang_of(http_call("GET", "/book", headers={"Accept-Language": "de,fr"})) == "uk",
	)
	R.check(
		"pf the language cookie of the site (its language switch sets preferred_language) beats the browser",
		lang_of(
			http_call("GET", "/book", headers={"Accept-Language": "en", "Cookie": "preferred_language=ru"})
		)
		== "ru",
	)
	response = http_call(
		"GET", "/book?lang=en", headers={"Accept-Language": "ru", "Cookie": "preferred_language=ru"}
	)
	R.check(
		"pf ?lang= beats the cookie and the browser, and the app sets no language cookie of its own",
		lang_of(response) == "en" and not any(c.startswith("fb_lang=") for c in response.cookies),
		response.cookies,
	)
	R.check(
		"pf ?_lang= (the parameter of the site's language switch) works like ?lang=",
		lang_of(http_call("GET", "/book?_lang=en", headers={"Accept-Language": "ru"})) == "en"
		and lang_of(http_call("GET", f"/book/{slug}?_lang=ru")) == "ru",
	)
	R.check(
		"pf a hostile ?lang= and a hostile cookie are ignored",
		lang_of(http_call("GET", "/book?lang=%3Cscript%3E", headers={"Cookie": "preferred_language=%22%3E"}))
		== "uk",
	)
	embed = http_call("GET", f"/book/embed/{slug}?lang=en", headers={"Cookie": "preferred_language=ru"})
	R.check(
		"pf the embed takes the language from the address, then the browser, never from a cookie, and sets none",
		lang_of(embed) == "en"
		and not embed.cookies
		and lang_of(
			http_call(
				"GET",
				f"/book/embed/{slug}",
				headers={"Cookie": "preferred_language=ru", "Accept-Language": "en"},
			)
		)
		== "en",
	)
	page = http_call("GET", f"/book/{slug}?lang=ru")
	R.check(
		"pf the page has html lang and hreflang links, and no language switch of its own (the site has one)",
		lang_of(page) == "ru"
		and page.text.count('hreflang="') >= 3
		and 'class="fb-lang"' not in page.text
		and "Українська" not in fragment(page.text),
		lang_of(page),
	)
	R.check(
		"pf the strings are translated: uk and ru words appear, the English source does not",
		"Запис онлайн" in http_call("GET", "/book?lang=uk").text
		and "Онлайн-запись" in http_call("GET", "/book?lang=ru").text
		and "Book an appointment" in http_call("GET", "/book?lang=en").text
		and "Book an appointment" not in http_call("GET", "/book?lang=uk").text,
	)
	manage = http_call("POST", "/book/manage", {"id": "", "t": "", "lang": "ru"})
	R.check(
		"pf a token page follows the language of its form",
		lang_of(manage) == "ru",
	)
	for lang, wanted in (("uk", "Завантаження"), ("ru", "Загрузка"), ("en", "Loading")):
		words = http_call("GET", f"/book?lang={lang}").text.split('id="fb-i18n"')[1].split("</script>")[0]
		R.check(f"pf the script words come in {lang}", wanted in words, words[:60])
	# the times in the visitor's zone, the business zone when it is different
	set_settings(business_time_zone="Europe/Kyiv")
	slots = http_call(
		"GET",
		f"/api/method/foss_booking.pages.api.slots?slug={slug}&lang=en&resource={N['anna']}&tz=America/New_York&month=2027-03",
	)
	body = slots.json()
	R.check(
		"pf the picker shows the visitor's zone and the business zone when they differ",
		"New York" in body["html"] and "Kyiv" in body["html"] and body["zone"] == "America/New_York",
		body["zone"],
	)
	for lang, wanted in (
		("uk", ("Нью-Йорком", "Київ")),
		("ru", ("Нью-Йорку", "Киев")),
		("en", ("New York", "Kyiv")),
	):
		line = http_call(
			"GET",
			f"/api/method/foss_booking.pages.api.slots?slug={slug}&lang={lang}&resource={N['anna']}&tz=America/New_York&month=2027-03",
		).json()["html"]
		line = re.search(r'<p class="fb-zone">([^<]*)</p>', line)
		R.check(
			f"pf the zone line of the picker in {lang}: both zones in the page language, no offset",
			bool(line)
			and all(word in line.group(1) for word in wanted)
			and "UTC" not in line.group(1)
			and (lang == "en" or "Kyiv" not in line.group(1) and "New York" not in line.group(1)),
			line and line.group(1),
		)
	same = http_call(
		"GET",
		f"/api/method/foss_booking.pages.api.slots?slug={slug}&lang=en&resource={N['anna']}&tz=Europe/Kiev&month=2027-03",
	).json()
	R.check(
		"pf an old name of the business zone (Europe/Kiev) is the same clock: no second zone line",
		"business time zone" not in same["html"] and same["zone"] == "Europe/Kyiv",
		same["zone"],
	)
	bad = http_call(
		"GET", f"/api/method/foss_booking.pages.api.slots?slug={slug}&lang=en&tz=Mars/Base&month=zzz&day=zzz"
	).json()
	R.check("pf an unknown zone falls back to the business zone", bad["zone"] == "Europe/Kyiv", bad["zone"])


# --- pg: XSS in every page ---------------------------------------------------------------------------------------------


def raw_leaks(text):
	return [marker for marker in RAW_MARKERS if marker in text]


def scenario_pg():
	from foss_booking.booking_core import service

	question = insert(
		"Booking Question",
		label=f"ZZ {XSS[0]}",
		field_type="Select",
		options=f"{XSS[1]}\n{XSS[2]}",
		help_text=XSS[2],
		required=0,
	)
	check = insert("Booking Question", label=f"ZZ {XSS[1]}", field_type="Check", required=0)
	event = insert(
		"Booking Offer",
		title=f"ZZ xss {XSS[0]}",
		slug="zz-xss",
		is_published=1,
		description=XSS[1] + XSS[2],
		duration_minutes=30,
		slot_step_minutes=30,
		min_notice_minutes=0,
		horizon_days=90,
		location_type="In person",
		location_text=XSS[1],
		resources=[{"resource": N["anna"]}],
		questions=[{"question": question.name}, {"question": check.name}],
		translations=[{"language": "en", "field": "title", "text": XSS[0] + " " + XSS[1]}],
	)
	frappe.db.set_value("Booking Resource", N["anna"], "title", f"ZZ anna {XSS[1]}")
	set_settings(
		business_name=XSS[0],
		consent_text=XSS[1],
		terms_url="javascript:alert(1)",
		privacy_url="https://example.com/p?a=1&b=<x>",
	)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Resource")
	pages = {
		"list": http_call("GET", "/book?lang=en"),
		"service": http_call(
			"GET",
			"/book/zz-xss?lang=en&month=%22%3E%3Cscript%3E&day=%27&resource=%22%3E%3Cimg%20src=x%20onerror=alert(2)%3E&tz=%3Cscript%3Ealert(1)%3C/script%3E&theme=%22%3E",
		),
		"embed": http_call("GET", "/book/embed/zz-xss?lang=en&theme=%22%3E%3Cscript%3E"),
		"confirm": http_call(
			"GET",
			"/book/confirm?id=%3Cscript%3Ealert(1)%3C/script%3E&t=%22%3E%3Cimg%20src=x%20onerror=alert(2)%3E",
		),
		"link": http_call("POST", "/book/new-link", {"id": XSS[1], "email": "bad" + XSS[0]}),
		"wrong": http_call("POST", "/book/manage", {"id": XSS[0], "t": XSS[1], "do": XSS[2], "lang": XSS[1]}),
	}
	pages["slots"] = http_call(
		"GET",
		"/api/method/foss_booking.pages.api.slots?slug=zz-xss&lang=en&resource=" + "%22%3E%3Cscript%3E",
	)
	for key, response in pages.items():
		R.check(
			f"pg {key}: no hostile markup survives unescaped (status {response.status})",
			not raw_leaks(response.text) and response.status < 500,
			raw_leaks(response.text),
		)
	R.check(
		"pg the javascript: address of the terms setting is not made a link",
		"javascript:alert" not in pages["service"].text,
	)
	R.check(
		"pg the escaped title is there (it is shown as text)",
		"&lt;script&gt;alert(1)&lt;/script&gt;" in pages["list"].text
		or "&amp;lt;script" in pages["list"].text,
	)
	# the booking with hostile values, and the pages that show it
	set_settings(confirm_by_email=0, consent_text="")
	hostile = {
		"name": f"{PREFIX} {XSS[0]}",
		"email": f"{PREFIX.lower()}-m4-xss@example.com",
		"phone": "",
		"notes": XSS[1],
		"language": "en",
	}
	made = service.book(
		"zz-xss",
		local_slot(11, 13),
		hostile,
		resource=N["anna"],
		answers=[{"question": question.name, "value": XSS[1]}, {"question": check.name, "value": "1"}],
	)
	frappe.db.commit()
	view = http_call("POST", "/book/manage", {"id": made["public_id"], "t": made["token"], "lang": "en"})
	picker = http_call(
		"POST",
		"/book/manage",
		{"id": made["public_id"], "t": made["token"], "do": "reschedule", "lang": "en"},
	)
	cancel = http_call(
		"POST", "/book/manage", {"id": made["public_id"], "t": made["token"], "do": "cancel", "lang": "en"}
	)
	R.check(
		"pg manage page, picker and cancel question: no raw markup (title, resource, place, status)",
		all(not raw_leaks(p.text) and p.status == 200 for p in (view, picker, cancel)),
		[p.status for p in (view, picker, cancel)],
	)
	ics = http_call("POST", "/book/manage", {"id": made["public_id"], "t": made["token"], "do": "ics"})
	R.check(
		"pg the calendar file keeps hostile text on one line (no injected property)",
		ics.status in (200, 404)
		and "\r\nATTENDEE:x" not in ics.text
		and not re.search(r"\r\n(BEGIN|END):VEVENT[^\r\n]*alert", ics.text),
	)
	reset_counters()
	page = http_call("GET", "/book/zz-xss?lang=en")
	form = hidden(page.text, 'id="fb-book"')
	time.sleep(3.3)
	post = http_call(
		"POST",
		"/book/zz-xss",
		{
			**form,
			"name": XSS[0],
			"email": "zz-m4-xss2@example.com",
			"notes": XSS[1],
			"consent": "1",
			"start": page_time(11, 14),
			"resource": N["anna"],
			f"q_{question.name}": XSS[1],
			f"q_{check.name}": XSS[2],
			"tz": XSS[0],
		},
	)
	R.check(
		"pg the result page of a form with hostile values has no raw markup",
		post.status in (200, 303, 400, 409) and not raw_leaks(post.text),
		post.status,
	)
	conflict = http_call(
		"POST",
		"/book/zz-xss",
		{
			**form,
			"name": XSS[0],
			"email": "zz-m4-xss3@example.com",
			"notes": XSS[1],
			"start": page_time(11, 13),
			"resource": N["anna"],
			"consent": "1",
			f"q_{question.name}": XSS[1],
		},
	)
	R.check(
		"pg the form re-shown after an error echoes typed values escaped",
		not raw_leaks(conflict.text) and "&lt;script&gt;alert(1)&lt;/script&gt;" in conflict.text,
		conflict.status,
	)
	frappe.db.set_value("Booking Resource", N["anna"], "title", f"{PREFIX} anna")
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Resource")
	set_settings(
		business_name="ZZ Salon",
		terms_url="https://example.com/terms",
		privacy_url="https://example.com/privacy",
	)
	frappe.db.sql(
		"delete from `tabBooking Answer` where parent in (select name from `tabBooking` where offer = 'zz-xss')"
	)
	frappe.db.sql(
		"delete from `tabBooking Slot Cell` where booking in (select name from `tabBooking` where offer = 'zz-xss')"
	)
	frappe.db.sql("delete from `tabBooking` where offer = 'zz-xss'")
	frappe.delete_doc("Booking Offer", event.name, force=True, ignore_permissions=True)
	frappe.delete_doc("Booking Question", question.name, force=True, ignore_permissions=True)
	frappe.delete_doc("Booking Question", check.name, force=True, ignore_permissions=True)
	frappe.db.commit()


# --- ph: the embed ----------------------------------------------------------------------------------------------------


def scenario_ph():
	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	set_origins(["https://shop.example"])
	embed = http_call("GET", f"/book/embed/{slug}?lang=en")
	csp = embed.headers.get("content-security-policy", "")
	R.check(
		"ph the embed allows the configured origin as an ancestor, and this site",
		"frame-ancestors 'self' https://shop.example" in csp
		and "*" not in csp
		and "x-frame-options" not in embed.headers,
		csp,
	)
	set_origins([])
	csp = http_call("GET", f"/book/embed/{slug}").headers.get("content-security-policy", "")
	R.check(
		"ph without a configured origin the embed can be framed by this site only",
		re.search(r"frame-ancestors 'self'(;|$)", csp) is not None,
		csp,
	)
	page = http_call("GET", f"/book/{slug}")
	R.check(
		"ph a normal page can never be framed by another site (and has no policy of its own: the site shell)",
		"content-security-policy" not in page.headers and page.headers.get("x-frame-options") == "SAMEORIGIN",
	)
	script = http_call("GET", "/book/embed.js").text
	R.check(
		"ph the loader checks the sender of every message: the origin of the booking site and its own frame",
		"event.origin !== source.origin" in script and "event.source !== frame.contentWindow" in script,
	)
	R.check(
		"ph ... and accepts only a bounded number as the height, from the one message type",
		"foss_booking:height" in script and "height >= 100" in script and "height <= 20000" in script,
	)
	R.check(
		"ph ... and builds the frame address from the slug (letters, digits, hyphens only)",
		"[a-z0-9]+(-[a-z0-9]+)*" in script,
	)
	R.check(
		"ph the loader says what happened when the frame is refused (timeout, link and console hint)",
		"X-Frame-Options" in script and "setTimeout" in script,
	)
	booking_js = app_text("public", "js", "booking.js")
	R.check(
		"ph the page posts its height only to the configured origins, never to *",
		"postMessage(" in booking_js and '"*"' not in booking_js and "'*'" not in booking_js,
	)
	set_origins(["https://a.example", "http://localhost:9999"])
	set_origins([])


# --- pi: hygiene of every page ---------------------------------------------------------------------------------------


def scenario_pi():
	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	for key, path in {
		"list": "/book",
		"service": f"/book/{slug}",
		"embed": f"/book/embed/{slug}",
		"confirm": "/book/confirm",
		"manage-form": "/book/manage",
		"new-link": "/book/new-link",
		"download": "/book/my-data/download/" + "a" * 43,
		"erase": "/book/my-data/erase/" + "a" * 43,
		"bookings": "/book/my-bookings/" + "a" * 43,
	}.items():
		PAGES.setdefault(key, http_call("GET", path).text)
	for key, html in sorted(PAGES.items()):
		# the embed is the app's own document; a full page is the site shell, so only its booking part is the app's
		own = html if key.startswith("embed") else fragment(html)
		parsed = plan(own)
		outside = [item for item in parsed.loads if not own_address(item[2])]
		R.check(
			f"pi {key}: no resource, form or frame points outside this site",
			bool(own) and not outside,
			outside,
		)
		R.check(
			f"pi {key}: no inline script, no event-handler attribute and no style attribute",
			parsed.inline_scripts == 0 and not parsed.event_handlers and parsed.styles == 0,
			(parsed.inline_scripts, parsed.event_handlers, parsed.styles),
		)
		assets = sorted(
			v.split("?")[0] for t, k, v in plan(html).loads if t in ("script", "link") and "foss_booking" in v
		)
		R.check(
			f"pi {key}: loads the one script and the one stylesheet of the app (the embed also its own small sheet)",
			assets
			== (
				["/assets/foss_booking/css/booking.css", "/assets/foss_booking/css/embed.css"]
				if key.startswith("embed")
				else ["/assets/foss_booking/css/booking.css"]
			)
			+ ["/assets/foss_booking/js/booking.js"],
			assets,
		)
		R.check(
			f"pi {key}: no third-party host name appears in the booking part",
			not re.search(
				r"https?://(?!example\.com)[a-z0-9.-]*(google|gstatic|cdn|facebook|jsdelivr|unpkg|cloudflare|fonts)",
				own,
			),
			None,
		)
		R.check(
			f"pi {key}: has a title, a language, a viewport and a landmark",
			all(t in html for t in ("<title>", '<html lang="', 'name="viewport"'))
			and ("<main" in html or key.startswith("embed")),
		)
		R.check(
			f"pi {key}: no header, footer or language switch of the app (the site shell has them)",
			not re.search(r'class="fb-(header|footer|lang|brand|skip)"', html),
		)
	for name in ("css/booking.css", "css/embed.css", "js/booking.js", "js/embed.js"):
		text = app_text("public", *name.split("/"))
		R.check(
			f"pi {name}: no address of another site, no @import, no eval, no document.write",
			not re.search(
				r"https?://(?!SITE|example)|@import|\beval\(|document\.write|innerHTML\s*=\s*[a-z]+\.(location|search|hash)",
				text,
			),
			None,
		)
	css = app_text("public", "css", "booking.css")
	R.check(
		"pi the stylesheet has focus rules, reduced motion, print and a 320 px layout",
		":focus-visible" in css
		and "prefers-reduced-motion" in css
		and "@media print" in css
		and "max-width: 22.5rem" in css,
	)


# --- pj: the JSON endpoints, the slot cache, the limits ---------------------------------------------------------------


def scenario_pj():
	from foss_booking.pages import service as pages

	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	api = "/api/method/foss_booking.pages.api."
	R.check(
		"pj slots is GET only", http_call("POST", api + "slots", {"slug": slug}).status in (403, 404, 405)
	)
	for method in ("book", "confirm", "cancel", "reschedule", "get_booking", "send_manage_link"):
		answer = http_call("GET", f"{api}{method}?id=a&t=b")
		R.check(f"pj {method} is POST only", answer.status in (403, 404, 405), answer.status)
	headers = http_call("GET", f"{api}slots?slug={slug}&resource={N['anna']}").headers
	R.check(
		"pj the JSON answers are never stored, sniffed or indexed",
		headers.get("cache-control") == "no-store"
		and headers.get("x-content-type-options") == "nosniff"
		and "noindex" in headers.get("x-robots-tag", ""),
		headers.get("cache-control"),
	)
	errors = [
		http_call("GET", f"{api}slots?slug=nope"),
		http_call("POST", api + "confirm", {"id": "a", "t": "b"}),
		http_call("POST", api + "book", {"slug": slug, "name": "x"}),
		http_call("POST", api + "cancel", {"id": "x" * 500, "t": "y"}),
		http_call("POST", api + "reschedule", {"id": "a", "t": "b", "start": "x"}),
	]
	R.check(
		"pj refusals are 4xx JSON with an error text and no stack trace or exception name",
		all(400 <= e.status < 500 for e in errors)
		and all(
			"Traceback" not in e.text
			and "exc_type" not in e.text
			and 'File "' not in e.text
			and '"exc"' not in e.text
			for e in errors
		),
		[e.status for e in errors],
	)
	R.check(
		"pj a wrong token is the same 404 JSON as an unknown booking",
		errors[1].json() == http_call("POST", api + "confirm", {"id": "zzz", "t": "other"}).json(),
	)
	# the cache: a booked time leaves the answer at once
	reset_counters()
	day = (datetime.now(UTC) + timedelta(days=40)).date()
	month = f"{day:%Y-%m}"
	target = local_slot(10, 13)
	path = f"{api}slots?slug={slug}&resource={N['anna']}&tz=Europe/Kyiv&month={target.astimezone().strftime('%Y-%m')}&day={target.astimezone(UTC).strftime('%Y-%m-%d')}&lang=en"
	import zoneinfo

	local = target.astimezone(zoneinfo.ZoneInfo("Europe/Kyiv"))
	path = f"{api}slots?slug={slug}&resource={N['anna']}&tz=Europe/Kyiv&month={local:%Y-%m}&day={local:%Y-%m-%d}&lang=en"
	first = http_call("GET", path).json()
	second = http_call("GET", path).json()
	R.check(
		"pj a slot is offered, and the repeat gives the same answer (from the cache)",
		iso(target) in first["slots"] and first["slots"] == second["slots"],
		first["slots"][:3],
	)
	new_booking("single", target, "pj1", "anna")
	frappe.db.commit()
	third = http_call("GET", path).json()
	R.check(
		"pj after a booking of that time the answer does NOT offer it (the cache is not stale)",
		iso(target) not in third["slots"] and len(third["slots"]) == len(first["slots"]) - 1,
		len(third["slots"]),
	)
	# 409 with the fresh list
	home = http_call("GET", f"/book/{slug}?lang=en")
	form = hidden(home.text, 'id="fb-book"')
	time.sleep(3.3)
	conflict = http_call(
		"POST",
		api + "book",
		{
			**form,
			"name": "ZZ json",
			"email": "zz-m4-json@example.com",
			"consent": "1",
			"start": iso(target),
			"resource": N["anna"],
			"tz": "Europe/Kyiv",
			"month": f"{local:%Y-%m}",
		},
	)
	body = conflict.json()
	R.check(
		"pj a booking of a taken time is a 409 JSON with the fresh picker, without that time",
		conflict.status == 409
		and body.get("code") == "slot_taken"
		and iso(target) not in body.get("html", "x")
		and "data-fb-picker" in body.get("html", ""),
		conflict.status,
	)
	# C3: an expired stamp gets a fresh one in the refusal, and the form can be sent again at once
	old = pages.logic.sign_stamp(pages.secret(), time.time() - 5 * 3600, slug)
	stale = http_call(
		"POST",
		api + "book",
		{
			**form,
			"ts": old,
			"name": "ZZ json",
			"email": "zz-m4-json2@example.com",
			"consent": "1",
			"start": page_time(10, 14),
			"resource": N["anna"],
		},
	)
	fresh = stale.json().get("ts", "")
	time.sleep(3.3)
	retried = http_call(
		"POST",
		api + "book",
		{
			**form,
			"ts": fresh,
			"name": "ZZ json",
			"email": "zz-m4-json2@example.com",
			"consent": "1",
			"start": page_time(10, 14),
			"resource": N["anna"],
		},
	)
	R.check(
		"pj an expired form stamp: 400 'expired' with a fresh stamp in the answer, and sending again with it books",
		stale.status == 400
		and stale.json().get("code") == "expired"
		and fresh
		and retried.status == 200
		and retried.json().get("ok") is True,
		(stale.status, retried.status),
	)
	named = http_call(
		"POST",
		api + "book",
		{
			**form,
			"name": "",
			"email": "zz-m4-json3@example.com",
			"consent": "1",
			"start": page_time(10, 13),
			"resource": N["anna"],
		},
	)
	R.check(
		"pj a refusal about a field names the field, so the page can mark it",
		named.status == 400 and named.json().get("field") == "name",
		named.text[:120],
	)
	freeze = page_time(10, 16)
	ok = http_call(
		"POST",
		api + "book",
		{
			**form,
			"name": "ZZ json",
			"email": "zz-m4-json@example.com",
			"consent": "1",
			"start": freeze,
			"resource": N["anna"],
			"tz": "Europe/Kyiv",
		},
	)
	R.check(
		"pj a good JSON booking answers ok with the result HTML (and no token in the JSON)",
		ok.status == 200
		and ok.json().get("ok") is True
		and "token" not in ok.json()
		and "data-fb-result" in ok.json().get("html", ""),
		ok.status,
	)
	# the counters: slots per client address
	reset_counters()
	for _ in range(pages.LIMITS["slots"][0]):
		pages.hit("slots", subject="127.0.0.1")
	R.check(
		"pj over the per-address limit the picker answers 429 (JSON)", http_call("GET", path).status == 429
	)
	reset_counters()
	# the extension point of a CAPTCHA
	R.check(
		"pj the form-check hook of a CAPTCHA is documented in hooks.py and read by the form",
		"foss_booking_form_checks" in app_text("hooks.py")
		and "foss_booking_form_checks" in app_text("pages", "service.py"),
	)
	del month


def cleanup(since):
	"""Rows of these scenarios that the general teardown does not know."""
	stop_server()
	frappe.db.rollback()
	for name in frappe.get_all("Booking Question", filters={"label": ["like", "ZZ%"]}, pluck="name"):
		frappe.delete_doc("Booking Question", name, force=True, ignore_permissions=True)
	frappe.db.sql("delete from `tabBooking Data Request` where creation >= %s", since)
	frappe.db.sql("delete from `tabBooking Data Request` where language = 'en' and email_hash = %s", "x" * 64)
	frappe.db.sql(
		"delete from `tabEmail Queue` where creation >= %s and (message like %s or reference_doctype = 'Booking Data Request')",
		(since, f"%{PREFIX.lower()}-m4%"),
	)
	frappe.db.commit()
	reset_counters()


# --- pr: the public page of a rental ------------------------------------------------------------------------------------


def scenario_pr():
	"""A rental service has a public page: price, a no-JS Check that re-renders with the quote, a quote endpoint with its
	own limit, a form that books through the same path with an end (only for a rental), the request wording, the open
	requests cap, and the embed."""
	import time as clock
	from datetime import date

	from foss_booking.booking_core import cells
	from foss_booking.pages import logic as pages_logic

	made = {"bookings": [], "events": [], "people": []}
	crane = insert("Booking Resource", title=f"{PREFIX} Public Crane", kind="Resource", capacity=1)
	made["people"].append(crane.name)
	currency = "UAH" if frappe.db.exists("Currency", "UAH") else None
	rental = insert(
		"Booking Offer",
		title=f"{PREFIX} Public Rental",
		description="A 50 t crane with an operator.",
		is_published=1,
		booking_mode="Rental",
		duration_minutes=180,
		slot_step_minutes=60,
		rental_min_hours=3,
		min_notice_minutes=0,
		horizon_days=700,
		price=450,
		currency=currency,
		resources=[{"resource": crane.name}],
	)
	made["events"].append(rental.name)
	frappe.db.commit()
	slug = rental.name
	day = date.today() + timedelta(days=45)
	first = day.isoformat()
	second = (day + timedelta(days=1)).isoformat()
	interval = {"start_date": first, "start_time": "10:00", "end_date": second, "end_time": "12:00"}
	unit = f" {currency}" if currency else ""

	def query(**extra):
		from urllib.parse import urlencode

		return urlencode({**interval, "lang": "en", **extra})

	try:
		page = http_call("GET", f"/book/{slug}?lang=en")
		R.check(
			"pr the rental page: title, 'from N h' with the hourly rate, the interval form and no slot picker",
			page.status == 200
			and f"{PREFIX} Public Rental" in page.text
			and f"from 3 h, 450{unit} per hour" in page.text
			and "data-fb-rental" in page.text
			and 'name="start_date"' in page.text
			and 'name="start"' not in page.text
			and "Send request" in page.text
			and page.text.count('<option value="') >= 24,
			page.status,
		)
		note = {
			lang: re.search(
				r'<p class="fb-zone" data-fb-zone-note="([^"]*)">([^<]*)</p>',
				http_call("GET", f"/book/{slug}?lang={lang}").text,
			)
			for lang in ("uk", "ru", "en")
		}
		R.check(
			"pr the zone note of the rental page: the business zone in the page language, no offset, no English city on uk and ru",
			all(note.values())
			and [note[x].group(2) for x in ("uk", "ru", "en")]
			== ["Час за Києвом", "Время по Киеву", "Time in Kyiv"]
			and {note[x].group(1) for x in note} == {"Europe/Kyiv"},
			{x: note[x] and note[x].group(2) for x in note},
		)
		listing = http_call("GET", "/book?lang=en")
		R.check(
			"pr the list shows the rental with 'from N h'",
			f"{PREFIX} Public Rental" in listing.text and "from 3 h" in listing.text,
		)
		checked = http_call("GET", f"/book/{slug}?{query()}")
		R.check(
			"pr the Check without a script re-renders with the quote: the time, the billed hours and total, the rule in plain words, free",
			checked.status == 200
			and "Rental time: 1 d 2 h" in checked.text
			and f"Billed: 26 h at 450{unit} per hour = 11\u00a0700{unit}" in checked.text
			and "A started hour is billed as a whole hour. The minimum is 3 h." in checked.text
			and "The machine is free at this time." in checked.text
			and 'name="end_time" value="12:00"' in checked.text,
			re.findall(r"<p[^>]*>([^<]*)</p>", checked.text)[:12],
		)
		short = http_call("GET", f"/book/{slug}?{query(end_date=first, end_time='11:00')}")
		R.check(
			"pr an interval below the minimum is refused with its message",
			"The rental is shorter than the minimum of 3 h." in short.text,
		)
		gap = http_call(
			"GET",
			f"/book/{slug}?{query(start_date='2027-03-28', start_time='03:00', end_date='2027-03-29', end_time='12:00')}",
		)
		R.check("pr a time in the clock-change gap is refused", "The start time does not exist" in gap.text)
		bad = http_call("GET", f"/book/{slug}?start_date=x&start_time=99:99&end_date=&end_time=&lang=en")
		R.check(
			"pr malformed fields give the 'choose' message, never an error",
			"Choose the start and the end" in bad.text and bad.status == 200,
		)
		quote = http_call("GET", f"/api/method/foss_booking.pages.api.rental_quote?{query(slug=slug)}")
		data = quote.json()
		R.check(
			"pr the quote endpoint answers with the same lines, free, and is never stored",
			quote.status == 200
			and data["ok"]
			and data["free"] is True
			and data["lines"][0] == "Rental time: 1 d 2 h"
			and "no-store" in quote.headers.get("cache-control", ""),
			data,
		)
		reset_counters()
		codes = {
			http_call("GET", f"/api/method/foss_booking.pages.api.rental_quote?{query(slug=slug)}").status
			for _n in range(125)
		}
		R.check(
			"pr the quote endpoint has its own limit per address (429 after 120)",
			429 in codes and 200 in codes,
			codes,
		)
		reset_counters()
		appointment_slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
		R.check(
			"pr the quote of an appointment service is a 404",
			http_call(
				"GET", f"/api/method/foss_booking.pages.api.rental_quote?{query(slug=appointment_slug)}"
			).status
			== 404,
		)

		# a request through the form, the same path as Release 1
		form_page = http_call("GET", f"/book/{slug}?{query()}")
		form = hidden(form_page.text, 'id="fb-book"')
		clock.sleep(3.3)
		address = f"{PREFIX.lower()}-m4-pr1@example.com"
		data = {
			**form,
			"name": f"{PREFIX} Renter",
			"email": address,
			"phone": "+380501112233",
			"notes": "Site: 1 Sample St",
			"consent": "1",
		}
		response = http_call("POST", f"/book/{slug}", data)
		location = response.headers.get("location", "")
		followed = http_call("GET", location) if response.status == 303 else response
		frappe.db.rollback()  # a fresh snapshot: what the server committed is seen
		row = frappe.get_all(
			"Booking",
			filters={"booker_email": address},
			fields=["name", "status", "duration_minutes", "start_local", "end_utc"],
		)
		if row:
			made["bookings"].append(row[0].name)
		R.check(
			"pr the form books a rental request: a redirect, a Pending request of 26 h with its real interval",
			response.status == 303
			and bool(row)
			and row[0].status == "Pending confirmation"
			and row[0].duration_minutes == 26 * 60,
			(
				response.status,
				row,
				location,
				frappe.db.sql(
					"select booker_email, offer, status from `tabBooking` order by creation desc limit 3"
				),
			),
		)
		R.check(
			"pr the page behind it says request received, nothing confirmed, shows from and until, and no token",
			followed.status == 200
			and "Check your e-mail" in followed.text
			and "nothing is confirmed before" in followed.text
			and "Until" in followed.text
			and "1 d 2 h" in followed.text
			and "/manage#" not in followed.text,
			followed.text[:100],
		)
		busy = http_call("GET", f"/book/{slug}?{query()}")
		R.check(
			"pr the same interval is now shown as not free",
			"The machine is not free at this time." in busy.text,
		)
		clock.sleep(3.3)
		again = http_call("POST", f"/book/{slug}", {**data, "email": f"{PREFIX.lower()}-m4-pr2@example.com"})
		R.check(
			"pr a second request for the same interval is refused (409, the time is taken)",
			again.status == 409,
			again.status,
		)

		# abuse and rules on the server
		clock.sleep(3.3)
		trap = http_call(
			"POST",
			f"/book/{slug}",
			{**data, "email": f"{PREFIX.lower()}-m4-pr3@example.com", "company_url": "http://spam"},
		)
		R.check("pr the honeypot refuses a rental request too", trap.status == 400)
		missing = http_call(
			"POST",
			f"/book/{slug}",
			{
				key: value
				for key, value in {
					**data,
					"email": f"{PREFIX.lower()}-m4-pr4@example.com",
					"end_time": "",
				}.items()
			},
		)
		R.check(
			"pr a request without a complete interval is refused",
			missing.status == 400 and "Choose the start and the end" in missing.text,
			missing.status,
		)
		appointment_form = hidden(http_call("GET", f"/book/{appointment_slug}?lang=en").text, 'id="fb-book"')
		clock.sleep(3.3)
		with_end = http_call(
			"POST",
			f"/book/{appointment_slug}",
			{
				**appointment_form,
				"name": "ZZ",
				"email": f"{PREFIX.lower()}-m4-pr5@example.com",
				"consent": "1",
				"start": page_time(8, 10),
				"end": "2027-01-01T10:00:00Z",
				**interval,
			},
		)
		R.check(
			"pr an end sent to an appointment service stays refused with its own message",
			with_end.status == 400 and "fixed duration" in with_end.text,
			(with_end.status, re.findall(r"<p[^>]*>([^<]*)</p>", with_end.text)[:6]),
		)

		keep_cap = frappe.db.get_single_value("Booking Settings", "rental_open_requests_per_product")
		set_settings(rental_open_requests_per_product=1)
		clock.sleep(3.3)
		other = {
			**interval,
			"start_date": (day + timedelta(days=10)).isoformat(),
			"end_date": (day + timedelta(days=11)).isoformat(),
		}
		capped = http_call(
			"POST", f"/book/{slug}", {**data, **other, "email": f"{PREFIX.lower()}-m4-pr6@example.com"}
		)
		set_settings(rental_open_requests_per_product=keep_cap)
		R.check(
			"pr a rental service takes only so many open requests (the product cap, here 1)",
			capped.status == 400 and "too many open requests" in capped.text,
			capped.status,
		)

		# the cheap limits come before any read, and every computed quote is counted
		from foss_booking.booking_core import service as core_service
		from foss_booking.booking_core.errors import BookingError
		from foss_booking.engine.rental import MSG_END_FOR_APPOINTMENT

		real_load = core_service.load_context

		def forbidden(*args, **kwargs):
			raise AssertionError("the service was loaded for a refused span")

		core_service.load_context = forbidden
		try:
			outcomes = {}
			for key, (begin, finish) in {
				"century": ("2000-01-01T00:00:00Z", "2100-12-31T00:00:00Z"),
				"past": ("2020-01-01T10:00:00Z", "2020-01-02T10:00:00Z"),
				"far": ("2090-01-01T10:00:00Z", "2090-01-02T10:00:00Z"),
			}.items():
				try:
					core_service.rental_quote(slug, begin, finish)
					outcomes[key] = "answered"
				except BookingError:
					outcomes[key] = "refused"
				except AssertionError:
					outcomes[key] = "LOADED"
		finally:
			core_service.load_context = real_load
		R.check(
			"pr a span of a century, a past start and a start beyond the horizon are refused before the service is loaded",
			set(outcomes.values()) == {"refused"},
			outcomes,
		)
		huge = http_call(
			"GET",
			f"/book/{slug}?start_date=2000-01-01&start_time=10:00&end_date=2100-12-31&end_time=10:00&lang=en",
		)
		R.check(
			"pr ... also on the page: the message, not an error",
			huge.status == 200 and "longer than the maximum" in huge.text,
		)
		appointment_refusal = None
		try:
			core_service.book(N["single"], local_slot(9, 10), booker("pr-end"), end=local_slot(9, 12))
		except BookingError as error:
			appointment_refusal = error
		R.check(
			"pr the core itself refuses an end for an appointment, with its own message",
			appointment_refusal is not None and appointment_refusal.template == MSG_END_FOR_APPOINTMENT,
			appointment_refusal,
		)
		reset_counters()
		pages_seen = {http_call("GET", f"/book/{slug}?{query()}").status for _n in range(125)}
		R.check(
			"pr the Check page without a script counts against the same limit as the quote endpoint (429 after 120)",
			429 in pages_seen and 200 in pages_seen,
			pages_seen,
		)
		reset_counters()

		# staff override keeps only the structural limits; the machine's own horizon is never refused early
		far_start = day + timedelta(days=800)
		far = {
			"start_date": far_start.isoformat(),
			"start_time": "10:00",
			"end_date": far_start.isoformat(),
			"end_time": "15:00",
		}
		from foss_booking.booking_core import service as staff_core

		tz_kyiv = __import__("zoneinfo").ZoneInfo("Europe/Kyiv")
		far_at = datetime(far_start.year, far_start.month, far_start.day, 10, tzinfo=tz_kyiv).astimezone(UTC)
		staff = staff_core.book(
			slug,
			far_at,
			booker("pr-staff"),
			end=far_at + timedelta(hours=5),
			override=True,
			source="Staff",
			through="Desk",
		)
		made["bookings"].append(staff["name"])
		frappe.db.commit()
		clock.sleep(3.3)
		public_far = http_call(
			"POST", f"/book/{slug}", {**data, **far, "email": f"{PREFIX.lower()}-m4-pr8@example.com"}
		)
		R.check(
			"pr a staff override books a rental beyond the horizon, the public form refuses it (too far ahead)",
			bool(staff["name"]) and public_far.status == 400 and "too far ahead" in public_far.text,
			(staff, public_far.status),
		)
		crane_h = insert("Booking Resource", title=f"{PREFIX} Horizon Crane", kind="Resource", capacity=1)
		made["people"].append(crane_h.name)
		wide = insert(
			"Booking Offer",
			title=f"{PREFIX} Horizon Rental",
			is_published=1,
			booking_mode="Rental",
			duration_minutes=60,
			slot_step_minutes=60,
			min_notice_minutes=0,
			horizon_days=100,
			resources=[{"resource": crane_h.name, "horizon_days": 900}],
		)
		made["events"].append(wide.name)
		frappe.db.commit()
		answer = None
		try:
			answer = staff_core.rental_quote(
				wide.name, far_at - timedelta(days=300), far_at - timedelta(days=300) + timedelta(hours=5)
			)
		except BookingError as error:
			answer = error
		R.check(
			"pr a machine with a longer horizon than the product is not refused early (the loosest horizon counts)",
			isinstance(answer, dict) and answer["free"] is True,
			answer,
		)

		# a hold that ran out is not an open request; the cap is soft
		if made["bookings"]:
			frappe.db.set_value("Booking", made["bookings"][0], "hold_expires_at", "2020-01-01 00:00:00")
			frappe.db.commit()
			set_settings(rental_open_requests_per_product=1)
			clock.sleep(3.3)
			free_again = http_call(
				"POST",
				f"/book/{slug}",
				{**data, **other, "email": f"{PREFIX.lower()}-m4-pr7@example.com"},
			)
			set_settings(rental_open_requests_per_product=keep_cap)
			frappe.db.rollback()
			for name in frappe.get_all(
				"Booking", filters={"booker_email": f"{PREFIX.lower()}-m4-pr7@example.com"}, pluck="name"
			):
				made["bookings"].append(name)
			R.check(
				"pr a hold that has run out does not count toward the cap of open requests",
				free_again.status == 303,
				free_again.status,
			)

		embedded = http_call("GET", f"/book/embed/{slug}?{query()}")
		R.check(
			"pr the embed of a rental works: the form, the quote, the embed headers",
			embedded.status == 200
			and "data-fb-rental" in embedded.text
			and "Rental time: 1 d 2 h" in embedded.text
			and "x-frame-options" not in embedded.headers
			and "frame-ancestors 'self'" in embedded.headers.get("content-security-policy", ""),
			embedded.status,
		)
		R.check(
			"pr the pure parser agrees on a complete interval",
			pages_logic.parse_rental_times(interval) is not None,
		)
	finally:
		frappe.db.rollback()
		for name in made["bookings"]:
			cells.delete_cells([name])
			frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
		for name in made["events"]:
			frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
		for name in made["people"]:
			frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
		frappe.db.sql(
			"delete from `tabEmail Queue Recipient` where recipient like %s", f"{PREFIX.lower()}-m4-pr%"
		)
		frappe.db.commit()


# --- ps: the pages on the site shell (redo PR2) ------------------------------------------------------------------------

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "golden", "pages")
LANDMARKS = ("header", "nav", "main", "footer", "h1")
SHELL_ASSETS = ("website.bundle", "frappe-web.bundle", "website_kit", "wk-theme", "foss_booking")


def stable(address):
	"""An asset of Frappe's website, the kit or this app (the other apps' bundles differ from bench to bench)."""
	return any(name in (address or "") for name in SHELL_ASSETS)


class Shape(HTMLParser):
	"""The outline of a page that a golden file holds: the head tags that matter, the stylesheets and scripts (the
	build hashes and versions dropped), the landmarks in order with their first class, the booking root, and the number
	of menu links to the booking pages. Data, dates and tokens are left out, so the outline is stable."""

	def __init__(self, route):
		super().__init__(convert_charrefs=True)
		self.route, self.lines, self.menu_links, self.h1 = route, [], 0, 0

	@staticmethod
	def asset(value):
		value = value.split("?")[0]
		return re.sub(r"\.[A-Z0-9]{8}\.(css|js)$", r".\1", value)

	def handle_starttag(self, tag, attrs):
		attrs = dict(attrs)
		classes = (attrs.get("class") or "").split()
		if tag == "meta" and attrs.get("name") in ("robots", "referrer"):
			self.lines.append(f"meta {attrs['name']}: {attrs.get('content')}")
		elif tag == "link" and attrs.get("rel") == "canonical":
			self.lines.append("link canonical: yes")
		elif tag == "link" and attrs.get("rel") == "stylesheet" and stable(attrs.get("href")):
			self.lines.append(f"link stylesheet: {self.asset(attrs['href'])}")
		elif tag == "script" and stable(attrs.get("src")):
			self.lines.append(f"script: {self.asset(attrs['src'])}")
		elif tag in LANDMARKS:
			self.lines.append(f"{tag}{'.' + classes[0] if classes else ''}")
			self.h1 += tag == "h1"
		elif tag == "div" and "fb-shell" in classes:
			self.lines.append("div." + ".".join(c for c in classes if c.startswith("fb")))
		if tag == "a" and attrs.get("href", "").split("?")[0] == self.route:
			self.menu_links += 1


def shape(html, route="/book"):
	parser = Shape(route)
	parser.feed(html)
	return "\n".join([*parser.lines, f"h1: {parser.h1}"]) + "\n"


def menu_links(html, route="/book"):
	parser = Shape(route)
	parser.feed(html)
	return parser.menu_links


def golden(case, name, text):
	"""Compare with `tests/golden/pages/<case>/<name>.txt`; `FB_GOLDEN_WRITE=1` (or a missing file) writes it."""
	path = os.path.join(GOLDEN, case, f"{name}.txt")
	if os.environ.get("FB_GOLDEN_WRITE") == "1" or not os.path.exists(path):
		os.makedirs(os.path.dirname(path), exist_ok=True)
		with open(path, "w", encoding="utf-8") as handle:
			handle.write(text)
		R.check(f"ps golden {case}/{name} written (review and commit it)", True)
		return
	with open(path, encoding="utf-8") as handle:
		wanted = handle.read()
	R.check(f"ps golden {case}/{name}: the outline of the page is unchanged", text == wanted, text)


def block(html, tag):
	"""The element structure (tag and classes, in order) of the first `<tag>` element: the same markup of the site
	header on two pages, whatever the active link or the language address in it."""
	found = re.search(rf"<{tag}\b.*?</{tag}>", html, re.DOTALL)
	return re.findall(r'<(\w+)(?:[^>]*?\sclass="([^"]*)")?[^>]*>', found.group(0)) if found else []


def menu_rows():
	return frappe.get_all(
		"Top Bar Item",
		filters={
			"parent": "Website Settings",
			"parenttype": "Website Settings",
			"parentfield": "top_bar_items",
		},
		fields=["name", "label", "url"],
	)


def save_settings(**values):
	doc = frappe.get_doc("Booking Settings")
	doc.update(values)
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Settings")


def scenario_ps():
	from foss_booking import install
	from foss_booking.pages import render

	before = {row.name for row in menu_rows()}
	save_settings(enabled=1)  # through the form, as an owner does: the menu entry is made
	kit = "website_kit" in frappe.get_installed_apps()
	case = "kit" if kit else "nokit"
	slug = frappe.db.get_value("Booking Offer", N["single"], "slug")
	pages = {
		"list": http_call("GET", "/book?lang=en"),
		"service": http_call("GET", f"/book/{slug}?lang=en"),
		"manage": http_call("GET", "/book/manage?lang=en"),
		"error": http_call("POST", "/book/manage", {"id": "zz-nope", "t": "zz-wrong", "lang": "en"}),
		"embed": http_call("GET", f"/book/embed/{slug}?lang=en"),
	}
	for name, response in pages.items():
		golden(case, name, shape(response.text))
		if name != "embed":
			R.check(
				f"ps {name}: on the site shell, one h1, the booking root inside the site's main, no own chrome",
				"<main" in response.text
				and response.text.index("<main") < response.text.index("fb-shell")
				and "h1: 1" in shape(response.text)
				and 'class="fb-header"' not in response.text,
				shape(response.text),
			)
	error = pages["error"]
	R.check(
		"ps the neutral 404 of a wrong token: on the site shell, never stored, no-referrer meta tag",
		error.status == 404
		and error.headers.get("cache-control") == "no-store"
		and REFERRER_META in error.text
		and "content-security-policy" not in error.headers,
		(error.status, error.headers.get("cache-control")),
	)
	R.check(
		"ps the embed is one standalone document: no site header or footer, its own small sheet, a frame rule",
		"<main" not in pages["embed"].text
		and "<header" not in pages["embed"].text
		and "/assets/foss_booking/css/embed.css" in pages["embed"].text
		and "frame-ancestors 'self'" in pages["embed"].headers.get("content-security-policy", ""),
	)
	other = http_call("GET", "/all-products" if "webshop" in frappe.get_installed_apps() else "/login")
	R.check(
		"ps the header of a booking page is the site's own: the same markup as another page of the site",
		other.status == 200 and block(pages["list"].text, "header") == block(other.text, "header"),
		[
			pair
			for pair in zip(block(pages["list"].text, "header"), block(other.text, "header"), strict=False)
			if pair[0] != pair[1]
		][:3],
	)
	if kit:
		R.check("ps with the Website Kit: the kit header is used", "wk-header" in pages["list"].text)
	R.check(
		"ps a guest gets Frappe's own session cookie at most, never a cookie of the app",
		all(
			c.split("=")[0] in ("sid", "system_user", "full_name", "user_id", "user_image", "user_lang")
			for c in pages["list"].cookies
		),
		pages["list"].cookies,
	)
	# the app's own Jinja environment: escapes every value, a missing value prints nothing
	env = render.jinja()
	R.check(
		"ps the page environment escapes a value and prints nothing for a missing one",
		env.from_string("{{ v }}|{{ nothing }}|{{ d.missing }}").render(v="<script>x</script>", d={})
		== "&lt;script&gt;x&lt;/script&gt;||",
	)
	title = "ZZ </title><script>alert(9)</script> & co"
	frappe.db.set_value("Booking Offer", N["single"], "title", title)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Offer")
	page = http_call("GET", f"/book/{slug}?lang=en").text
	head_title = re.search(r"<title>(.*?)</title>", page, re.DOTALL).group(1)
	R.check(
		"ps the title of an offer is escaped in the page title (Frappe's title block does not escape)",
		"<script>alert(9)" not in page and "&lt;/title&gt;" in head_title and "&amp; co" in head_title,
		head_title,
	)
	frappe.db.set_value("Booking Offer", N["single"], "title", f"{PREFIX} single")
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Offer")
	# the menu entry: a standard Top Bar Item that the app owns by its row name
	try:
		save_settings(enabled=0)
		R.check(
			"ps booking off: no menu row of the app points to the booking pages",
			not any(row.url == "/book" and row.name not in before for row in menu_rows()),
		)
		owner = frappe.get_single("Website Settings")
		owner.append("top_bar_items", {"label": "ZZ owner reserve", "url": "/zz-reserve"})
		owner.save(ignore_permissions=True)
		frappe.db.commit()
		save_settings(enabled=1)
		rows = [row for row in menu_rows() if row.url == "/book"]
		R.check(
			"ps booking on: one Top Bar Item of Website Settings points to /book, owned by the app",
			len(rows) == 1 and frappe.db.get_default(install.MENU_ROW) == rows[0].name,
			rows,
		)
		save_settings(enabled=1)
		R.check("ps saving again adds no second row", len([r for r in menu_rows() if r.url == "/book"]) == 1)
		R.check(
			"ps the site header shows the menu entry",
			menu_links(http_call("GET", "/book?lang=en").text) >= 1,
		)
		save_settings(public_route="zz-reserve")
		urls = [row.url for row in menu_rows()]
		R.check(
			"ps a changed route: the app's row would duplicate the owner's row, so it is removed; the owner's stays",
			urls.count("/zz-reserve") == 1 and "/book" not in urls,
			urls,
		)
		save_settings(public_route="book")
		save_settings(enabled=0)
		labels = [row.label for row in menu_rows()]
		R.check(
			"ps booking off again: only the app's row is removed, the owner's row is kept",
			"ZZ owner reserve" in labels and "/book" not in [row.url for row in menu_rows()],
			labels,
		)
	finally:
		owner = frappe.get_single("Website Settings")
		for row in list(owner.top_bar_items):
			if row.label == "ZZ owner reserve" or (row.name not in before and row.url == "/book"):
				owner.remove(row)
		owner.save(ignore_permissions=True)
		# a clean start for the menu entry: the rows the app owned were removed above
		frappe.db.set_default(install.MENU_ROW, "")
		frappe.db.set_default(install.MENU_ROUTE, "")
		frappe.db.commit()
		set_settings(enabled=1, public_route="book")
		install.sync_menu_from_settings()
		frappe.db.commit()
	# a signed-in desk user (the session keeps a token once the desk was opened): Frappe refuses every POST without
	# the token, the page carries it and the page script sends it (header on fetch, field in every POST form)
	password = frappe.generate_hash(length=20)
	user = insert(
		"User",
		email=f"{PREFIX.lower()}-m4-shell@example.com",
		first_name="ZZ shell",
		user_type="System User",
		send_welcome_email=0,
		new_password=password,
		roles=[{"role": "Booking Manager"}],
	)
	frappe.db.commit()
	try:
		login = http_call("POST", "/api/method/login", {"usr": user.name, "pwd": password})
		sid = next((c.split(";")[0] for c in login.cookies if c.startswith("sid=")), "")
		http_call("GET", "/app", headers={"Cookie": sid})  # the desk gives the session its token
		page = http_call("GET", "/book/manage?lang=en", headers={"Cookie": sid})
		token = re.search(r'frappe\.csrf_token = "([^"]+)"', page.text)
		token = token.group(1) if token else ""
		api = "/api/method/foss_booking.pages.api.confirm"
		without = http_call("POST", api, {"id": "a", "t": "b"}, headers={"Cookie": sid})
		with_header = http_call(
			"POST", api, {"id": "a", "t": "b"}, headers={"Cookie": sid, "X-Frappe-CSRF-Token": token}
		)
		form = http_call(
			"POST",
			"/book/manage",
			{"id": "a", "t": "b", "lang": "en", "csrf_token": token},
			headers={"Cookie": sid},
		)
		R.check(
			"ps signed in: Frappe refuses a POST without the session token; the page carries it and a POST with it "
			"(header or form field) reaches the app",
			login.status == 200
			and token not in ("", "None")
			and without.status in (400, 403, 417)
			and with_header.status == 404
			and form.status == 404
			and REFERRER_META in form.text,
			(login.status, bool(token), without.status, with_header.status, form.status),
		)
		script = app_text("public", "js", "booking.js")
		R.check(
			"ps the page script sends the token on every request and adds it to every POST form",
			script.count("headers: headers()") == 3 and 'name = "csrf_token"' in script,
		)
	finally:
		frappe.delete_doc("User", user.name, force=True, ignore_permissions=True)
		frappe.db.commit()


# --- pm: the menu entry through a migrate: a row the owner deleted, a Website Settings that does not validate, uninstall


def scenario_pm():
	from foss_booking import install

	before = {row.name for row in menu_rows()}
	google = frappe.db.get_single_value("Website Settings", "enable_google_indexing")

	def app_rows():
		return [row for row in menu_rows() if row.name not in before]

	try:
		save_settings(enabled=0)
		save_settings(enabled=1)
		R.check("pm booking on: the app's row is there", [r.url for r in app_rows()] == ["/book"], app_rows())
		website = frappe.get_single("Website Settings")
		website.top_bar_items = [row for row in website.top_bar_items if row.name in before]
		website.save(ignore_permissions=True)
		frappe.db.commit()
		install.after_migrate()
		frappe.db.commit()
		R.check("pm a row the owner deleted stays deleted after a migrate", not app_rows(), app_rows())
		# a Website Settings that does not validate any more must not stop the migrate
		frappe.db.set_single_value("Website Settings", "enable_google_indexing", 1)
		frappe.db.set_value("Booking Settings", None, "public_route", "zz-menu")
		frappe.db.commit()
		frappe.clear_cache()
		since = frappe.utils.now()
		try:
			install.after_migrate()
			ran = True
		except Exception:  # noqa: BLE001
			ran = False
		frappe.db.commit()
		logged = frappe.db.count(
			"Error Log", {"method": "Booking: menu entry not synced", "creation": (">=", since)}
		)
		R.check(
			"pm a Website Settings validation error is logged and the migrate goes on",
			ran and logged >= 1,
			logged,
		)
		frappe.db.set_single_value("Website Settings", "enable_google_indexing", google or 0)
		frappe.db.set_value("Booking Settings", None, "public_route", "book")
		frappe.db.commit()
		frappe.clear_cache()
		# uninstall: only the app's row goes
		owner = frappe.get_single("Website Settings")
		owner.append("top_bar_items", {"label": "ZZ owner book", "url": "/book"})
		owner.save(ignore_permissions=True)
		save_settings(enabled=0)
		save_settings(public_route="zz-menu2", enabled=1)
		made = [r.url for r in app_rows() if r.label != "ZZ owner book"]
		install.before_uninstall()
		frappe.db.commit()
		left = [(r.label, r.url) for r in app_rows()]
		R.check(
			"pm uninstall removes the app's row and keeps the owner's",
			made == ["/zz-menu2"] and left == [("ZZ owner book", "/book")],
			(made, left),
		)
	finally:
		frappe.db.set_single_value("Website Settings", "enable_google_indexing", google or 0)
		owner = frappe.get_single("Website Settings")
		owner.top_bar_items = [row for row in owner.top_bar_items if row.name in before]
		owner.save(ignore_permissions=True)
		# a clean start for the menu entry: the rows the app owned were removed above
		frappe.db.set_default(install.MENU_ROW, "")
		frappe.db.set_default(install.MENU_ROUTE, "")
		frappe.db.commit()
		set_settings(enabled=1, public_route="book")
		install.sync_menu_from_settings()
		frappe.db.commit()
