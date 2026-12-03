"""The design tokens (`foss_booking/design/tokens.py`): contrast, the brand colour made accessible, CSS output."""

import random

import pytest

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
		assert design.valid_brand_colour(bad) is None
	assert design.valid_brand_colour("#ABC") == "#aabbcc"


def test_every_text_pair_of_the_default_tokens_has_aa_in_light_and_dark():
	tokens = design.default_tokens()
	assert design.failing_pairs(tokens) == []
	for mode in ("light", "dark"):
		for fg, bg in design.TEXT_PAIRS:
			assert design.contrast(tokens[mode][fg], tokens[mode][bg]) >= design.AA, (mode, fg, bg)


def test_failing_pairs_reports_a_bad_pair():
	tokens = design.default_tokens()
	tokens["light"]["muted"] = "#cccccc"
	assert {(m, a, b) for m, a, b, _r in design.failing_pairs(tokens)} >= {("light", "muted", "surface")}


def test_a_brand_colour_that_fails_on_white_text_is_darkened_until_it_passes():
	tokens = design.default_tokens()
	yellow = design.apply_brand(tokens, "#ffff00")
	assert yellow["light"]["brand"] != "#ffff00"
	assert design.contrast(yellow["light"]["on_brand"], yellow["light"]["brand"]) >= design.AA
	assert design.contrast(yellow["light"]["brand_text"], yellow["light"]["surface"]) >= design.AA
	assert design.failing_pairs(yellow) == []


def test_a_good_brand_colour_is_kept_as_it_is_in_light_mode():
	tokens = design.apply_brand(design.default_tokens(), "#2563EB")
	assert tokens["light"]["brand"] == "#2563eb" and tokens["light"]["brand_text"] == "#2563eb"
	assert design.failing_pairs(tokens) == []


def test_the_dark_brand_is_lightened_until_dark_button_text_and_the_colour_as_text_pass():
	tokens = design.apply_brand(design.default_tokens(), "#000000")
	assert tokens["light"]["brand"] == "#000000"  # black passes with white text
	dark = tokens["dark"]
	assert dark["brand"] != "#000000"
	assert design.contrast(dark["on_brand"], dark["brand"]) >= design.AA
	assert design.contrast(dark["brand_text"], dark["surface"]) >= design.AA
	assert design.failing_pairs(tokens) == []


def test_any_valid_brand_colour_gives_an_accessible_token_set():
	rng = random.Random(7)
	colours = ["#ffffff", "#000000", "#ff0000", "#00ff00", "#0000ff", "#ffff00", "#808080", "#fde047"]
	colours += [f"#{rng.randrange(1 << 24):06x}" for _ in range(150)]
	for colour in colours:
		assert design.failing_pairs(design.apply_brand(design.default_tokens(), colour)) == [], colour


def test_an_invalid_brand_colour_leaves_the_neutral_brand():
	base = design.default_tokens()
	for bad in ("red", "#12", "javascript:alert(1)", "#b3261e; background:url(x)", None, ""):
		assert design.apply_brand(base, bad)["light"]["brand"] == base["light"]["brand"]


def test_apply_brand_does_not_change_its_input_and_cleans_the_name():
	base = design.default_tokens()
	out = design.apply_brand(base, "#ffff00", "/files/logo.png", "  Acme \n Studio  ", "https://x.test")
	assert base["light"]["brand"] == design.LIGHT["brand"] and base["logo"] == ""
	assert out["logo"] == "https://x.test/files/logo.png" and out["business_name"] == "Acme Studio"


@pytest.mark.parametrize(
	("value", "expected"),
	[
		("https://cdn.example.com/a/logo.png", "https://cdn.example.com/a/logo.png"),
		("/files/logo.png", "/files/logo.png"),
		("/private/files/logo.png", ""),
		("http://example.com/a.png", ""),
		("//evil.example/a.png", ""),
		("data:image/png;base64,AAAA", ""),
		("javascript:alert(1)", ""),
		("https://example.com/a b.png", ""),
		('https://example.com/a".png', ""),
		("https://example.com/a.png\r\nX: y", ""),
		("", ""),
		(None, ""),
		("/" + "a" * 600, ""),
	],
)
def test_the_logo_address_is_inline_safe_or_dropped(value, expected):
	assert design.safe_image_url(value) == expected


def test_css_variables_have_light_dark_and_forced_dark_and_no_external_resource():
	css = design.css_variables(design.default_tokens())
	assert css.count("--fb-brand:") == 3 and ":root {" in css
	assert "prefers-color-scheme: dark" in css and ':root[data-theme="dark"]' in css
	assert ':root:not([data-theme="light"])' in css
	assert "--fb-radius-md: 8px;" in css and "--fb-space-4: 16px;" in css and "--fb-font-sans:" in css
	assert "url(" not in css and "http" not in css and "@import" not in css


def test_css_variables_take_a_selector_and_the_brand():
	tokens = design.apply_brand(design.default_tokens(), "#2563eb")
	css = design.css_variables(tokens, ".booking")
	assert css.startswith(".booking {") and "--fb-brand: #2563eb;" in css


def test_the_font_stacks_name_no_external_font():
	assert "http" not in "".join(design.FONT.values()) and "@font-face" not in "".join(design.FONT.values())


def test_the_email_palette_carries_both_modes_and_the_shared_values():
	palette = design.email_palette(design.default_tokens())
	assert palette["light"]["brand"] == design.LIGHT["brand"] and palette["dark"]["bg"] == design.DARK["bg"]
	assert palette["radius"] == "8px" and "sans-serif" in palette["font"]


def test_mix_moves_toward_the_target():
	assert design.mix("#000000", "#ffffff", 0.5) == "#808080"
	assert design.mix("#123456", "#ffffff", 0) == "#123456"


@pytest.mark.parametrize(
	("value", "expected"),
	[
		("/files/logo.svg", ""),
		("https://cdn.example.com/logo.SVG", ""),
		("https://cdn.example.com/logo.svg?v=2", ""),
		("/files/logo", ""),
		("/files/logo.bmp", ""),
		("/files/logo.PNG", "/files/logo.PNG"),
		("/files/logo.jpg", "/files/logo.jpg"),
		("/files/logo.jpeg", "/files/logo.jpeg"),
		("/files/logo.gif", "/files/logo.gif"),
		("https://cdn.example.com/a/logo.webp?v=2", "https://cdn.example.com/a/logo.webp?v=2"),
	],
)
def test_only_png_jpg_gif_and_webp_logos_are_used(value, expected):
	assert design.safe_image_url(value) == expected
