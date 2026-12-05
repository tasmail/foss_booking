"""The colours of the embed (`foss_booking/design/tokens.py`): contrast maths, AA, and the same values as the light
fallbacks of the booking stylesheet."""

import re

import pytest
from strings import PACKAGE

from foss_booking.design import tokens as design


def test_black_on_white_is_the_largest_ratio_and_a_known_grey_is_the_aa_limit():
	assert design.contrast("#000000", "#ffffff") == pytest.approx(21.0)
	assert design.contrast("#ffffff", "#ffffff") == pytest.approx(1.0)
	assert design.contrast("#767676", "#ffffff") == pytest.approx(4.54, abs=0.01)  # the classic AA grey
	assert design.contrast("#777777", "#ffffff") < design.AA


def test_hex_parsing_accepts_short_and_long_forms_only():
	assert design.parse_hex("#0a7") == (0, 170, 119)
	assert design.parse_hex("#B3261E") == (179, 38, 30)
	for bad in ("b3261e", "#12", "#12345", "#gggggg", "", None, 5, "#b3261e;x", "red"):
		with pytest.raises(ValueError):
			design.parse_hex(bad)


def test_every_text_pair_of_the_embed_colours_has_aa():
	assert design.failing_pairs() == []
	assert design.failing_pairs({**design.LIGHT, "muted": "#999999"})  # a pale grey is found


def test_the_stylesheet_falls_back_to_exactly_these_colours():
	css = (PACKAGE / "public" / "css" / "booking.css").read_text(encoding="utf-8")
	block = re.search(r"\.fb-shell \{([^}]*)\}", css).group(1)
	found = {
		name.replace("-", "_"): re.findall(r"#[0-9a-f]{6}", value)[-1]
		for name, value in re.findall(r"--fb-([a-z-]+):\s*([^;]+);", block)
		if re.findall(r"#[0-9a-f]{6}", value)
	}
	assert found == design.LIGHT


def test_the_module_is_only_the_embed_colours():
	for gone in (
		"apply_brand",
		"css_variables",
		"email_palette",
		"default_tokens",
		"DARK",
		"valid_brand_colour",
	):
		assert not hasattr(design, gone), gone
