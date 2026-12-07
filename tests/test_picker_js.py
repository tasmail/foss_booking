"""The picker script (`public/js/rental_picker.js`) in node: its pure helpers always (they need only `node`), and the
whole component in a DOM when `JSDOM_PATH` names a jsdom install (`npm install jsdom` somewhere; CI sets it and fails
without it). The DOM tests build the page from the real `picker_html` in each language and run against a fake server, in the zone of the
browser the scenario names (`TZ`)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_shop import picker

NODE = shutil.which("node")
JSDOM = os.environ.get("JSDOM_PATH")
JS = Path(__file__).parent / "js"
CI = bool(os.environ.get("CI"))  # in CI a missing node or jsdom fails the tests, it never skips them
needs_node = pytest.mark.skipif(not NODE and not CI, reason="node is not installed")
needs_jsdom = pytest.mark.skipif(not (NODE and JSDOM) and not CI, reason="JSDOM_PATH is not set")


def run(script, *args, zone="Europe/Kyiv"):
	done = subprocess.run(
		[NODE, str(JS / script), *args],
		capture_output=True,
		text=True,
		timeout=120,
		env={**os.environ, "TZ": zone},
		check=False,
	)
	assert done.returncode == 0, done.stdout + done.stderr


@needs_node
def test_the_pure_helpers_of_the_script():
	run("pure_test.js")


@needs_jsdom
@pytest.mark.parametrize(
	("scenario", "language", "zone"),
	[
		("main", "en", "Europe/Kyiv"),
		("zone", "en", "UTC"),
		("restore", "en", "Europe/Kyiv"),
		("late", "en", "Europe/Kyiv"),
		("gone", "en", "Europe/Kyiv"),
		("down", "en", "Europe/Kyiv"),
		("limited", "en", "Europe/Kyiv"),
		("missing", "en", "Europe/Kyiv"),
		("language", "uk", "Europe/Kyiv"),
		("language", "ru", "Europe/Kyiv"),
	],
)
def test_the_component_in_a_dom(tmp_path, scenario, language, zone):
	page = tmp_path / "picker.html"
	page.write_text(picker(language), encoding="utf-8")
	run("dom_test.js", str(page), scenario, zone=zone)


@needs_node
def test_the_datetime_description_is_translated_before_the_zone_is_added():
	run("datetime_test.js")
