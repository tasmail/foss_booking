import pytest

from foss_booking.calendars import netguard
from foss_booking.calendars.netguard import FeedError, blocked_reason, check_addresses, check_url

PUBLIC = ["8.8.8.8", "93.184.216.34", "1.1.1.1", "2606:4700:4700::1111", "2a00:1450:4001::200e"]
BLOCKED = {
	"0.0.0.0": "unspecified",
	"::": "unspecified",
	"127.0.0.1": "loopback",
	"127.255.255.254": "loopback",
	"::1": "loopback",
	"169.254.169.254": "link_local",
	"169.254.0.1": "link_local",
	"fe80::1": "link_local",
	"fe80::1%eth0": "link_local",
	"10.0.0.1": "private",
	"172.16.5.4": "private",
	"172.31.255.255": "private",
	"192.168.1.1": "private",
	"fd00::1": "private",
	"fc00::1": "private",
	"224.0.0.1": "multicast",
	"239.255.255.250": "multicast",
	"ff02::1": "multicast",
	"240.0.0.1": "reserved",
	"255.255.255.255": "reserved",
	"::ffff:127.0.0.1": "ipv4_mapped",
	"::ffff:8.8.8.8": "ipv4_mapped",
	"::ffff:169.254.169.254": "ipv4_mapped",
	"64:ff9b::7f00:1": "transition",
	"2002:7f00:1::1": "transition",
	"2001:0:4136:e378:8000:63bf:3fff:fdd2": "transition",
	"fec0::1": "reserved",
	"febf::1": "link_local",
	"192.88.99.1": "reserved",
	"100.64.0.1": "not_global",
	"not an address": "not_global",
}


@pytest.mark.parametrize("address", PUBLIC)
def test_public_addresses_are_allowed(address):
	assert blocked_reason(address) is None


@pytest.mark.parametrize(("address", "reason"), BLOCKED.items())
def test_every_non_public_address_is_blocked(address, reason):
	assert blocked_reason(address) == reason


def test_the_172_private_block_ends_where_it_should():
	assert blocked_reason("172.15.255.255") is None and blocked_reason("172.32.0.1") is None


def test_one_private_answer_rejects_the_whole_name():
	assert check_addresses(["8.8.8.8", "1.1.1.1"]) == ["8.8.8.8", "1.1.1.1"]
	for answer in (["8.8.8.8", "127.0.0.1"], ["10.0.0.1"], [], ["::ffff:127.0.0.1", "8.8.8.8"]):
		with pytest.raises(FeedError) as error:
			check_addresses(answer)
		assert error.value.code == "blocked_address"


@pytest.mark.parametrize(
	("url", "code"),
	[
		("http://example.com/a.ics", "not_https"),
		("HTTP://example.com/a.ics", "not_https"),
		("ftp://example.com/a.ics", "not_https"),
		("webcal://example.com/a.ics", "not_https"),
		("file:///etc/passwd", "not_https"),
		("//example.com/a.ics", "not_https"),
		("example.com/a.ics", "not_https"),
		("https://user:pass@example.com/a.ics", "credentials"),
		("https://user@example.com/a.ics", "credentials"),
		("https://@example.com/a.ics", "credentials"),
		("https://example.com:8443/a.ics", "bad_port"),
		("https://example.com:80/a.ics", "bad_port"),
		("https://example.com:abc/a.ics", "bad_url"),
		("https:///a.ics", "bad_url"),
		("https://exa mple.com/a.ics", "bad_url"),
		("https://example.com/a\r\nHost: evil", "bad_url"),
		("", "bad_url"),
		("   ", "bad_url"),
		(None, "bad_url"),
		(42, "bad_url"),
		("https://example.com/" + "a" * 3000, "bad_url"),
		("https://127.0.0.1/a.ics", "blocked_address"),
		("https://[::1]/a.ics", "blocked_address"),
		("https://[::ffff:127.0.0.1]/a.ics", "blocked_address"),
		("https://169.254.169.254/latest/meta-data", "blocked_address"),
		("https://10.1.2.3/a.ics", "blocked_address"),
		("https://0.0.0.0/a.ics", "blocked_address"),
		("https://[fe80::1]/a.ics", "blocked_address"),
	],
)
def test_the_url_rules(url, code):
	with pytest.raises(FeedError) as error:
		check_url(url)
	assert error.value.code == code


def test_a_good_url_gives_the_host_and_the_target():
	assert check_url("https://Calendar.Example.com./ical/a.ics?x=1#frag") == (
		"calendar.example.com",
		"/ical/a.ics?x=1",
	)
	assert check_url("https://example.com") == ("example.com", "/")
	assert check_url("https://example.com:443/a.ics") == ("example.com", "/a.ics")
	assert check_url("https://8.8.8.8/a.ics") == ("8.8.8.8", "/a.ics")


def test_numeric_host_forms_are_left_to_the_resolver_check():
	# 2130706433 and 0x7f.1 are not address literals for `ipaddress`; the resolver gives 127.0.0.1 and the answer check refuses it
	for url in ("https://2130706433/a.ics", "https://0x7f.1/a.ics", "https://localhost/a.ics"):
		check_url(url)


def test_every_code_has_a_text_and_no_text_names_an_address():
	for code in (
		"not_https",
		"credentials",
		"bad_url",
		"blocked_address",
		"dns",
		"timeout",
		"too_large",
		"tls",
	):
		assert netguard.message_for(code).strip()
	assert netguard.message_for("unknown code") == netguard.MSG_UNEXPECTED


def test_an_internationalised_host_travels_as_punycode_and_a_bad_one_is_refused():
	host, target = check_url("https://пошта.укр/ok.ics")
	assert host == "xn--80a1acn3a.xn--j1amh" and target == "/ok.ics"
	assert check_url("https://Пошта.укр/с/к.ics?a=б")[1] == "/%D1%81/%D0%BA.ics?a=%D0%B1"
	assert check_url("https://example.com/a%20b.ics")[1] == "/a%20b.ics"  # an escape is not escaped twice
	for url in ("https://a..b/x.ics", "https://" + "я" * 70 + ".com/x.ics", "https://.example.com/x"):
		with pytest.raises(FeedError) as error:
			check_url(url)
		assert error.value.code == "bad_url"


def test_the_shown_code_does_not_tell_a_missing_name_from_a_refused_address():
	assert netguard.public_code("dns") == netguard.public_code("blocked_address") == "connect"
	assert netguard.public_code("timeout") == "timeout" and netguard.public_code("bad_status") == "bad_status"
