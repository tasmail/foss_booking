"""The script of the Pay form (`public/js/order_pay.js`) in node with jsdom (`JSDOM_PATH`, as `test_picker_js.py`), and
the words and the script tag that the order template gives it."""

import csv
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from strings import PACKAGE

NODE = shutil.which("node")
JSDOM = os.environ.get("JSDOM_PATH")
CI = bool(os.environ.get("CI"))  # in CI a missing node or jsdom fails the test, it never skips it
needs_jsdom = pytest.mark.skipif(not (NODE and JSDOM) and not CI, reason="JSDOM_PATH is not set")
GOLDEN = Path(__file__).parent / "golden" / "order" / "pay-on.html"
WORDS = ("data-fb-gone", "data-fb-refused")


@needs_jsdom
def test_the_form_asks_the_page_again_and_shows_a_notice_instead_of_the_error_page():
	done = subprocess.run(
		[NODE, str(Path(__file__).parent / "js" / "pay_test.js"), str(GOLDEN)],
		capture_output=True,
		text=True,
		timeout=120,
		check=False,
	)
	assert done.returncode == 0, done.stdout + done.stderr


def test_the_page_carries_the_script_the_notice_and_both_words():
	html = GOLDEN.read_text(encoding="utf-8")
	form = html[html.index("<form") : html.index("</form>")]

	assert "data-fb-notice hidden" in form and 'role="alert"' in form
	assert (
		len(
			re.findall(
				r'<script src="/assets/foss_booking/js/order_pay\.js\?v=[0-9a-f]{10}" defer></script>', html
			)
		)
		== 1
	)
	for word in WORDS:
		assert re.search(rf'{word}="[^"<>]+\."', form), word


def test_both_words_are_translated_into_uk_and_ru():
	html = GOLDEN.read_text(encoding="utf-8")
	english = [re.search(rf'{word}="([^"]+)"', html).group(1) for word in WORDS]
	for language in ("uk", "ru"):
		with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
			table = {row[0]: row[1] for row in csv.reader(handle)}
		for text in english:
			assert table.get(text, "").strip() and table[text] != text, (language, text)
