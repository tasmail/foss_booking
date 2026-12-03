import importlib
from pathlib import Path

try:
	import tomllib
except ModuleNotFoundError:  # Python 3.10
	import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent


def test_the_licence_is_mit_everywhere():
	assert (ROOT / "LICENSE").read_text().startswith("MIT License")
	assert importlib.import_module("foss_booking.hooks").app_license == "mit"
	project = tomllib.loads((ROOT / "pyproject.toml").read_text())
	assert project["project"]["license"] == {"file": "LICENSE"}


def test_no_file_of_the_app_carries_another_licence_header():
	for path in (ROOT / "foss_booking").rglob("*.py"):
		text = path.read_text(encoding="utf-8")
		assert "GNU General Public License" not in text and "AGPL" not in text, path
