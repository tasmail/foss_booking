import ast
import sys
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2] / "foss_booking" / "engine"


def test_the_engine_imports_only_the_standard_library_and_itself():
	allowed = {"foss_booking"}
	for path in ENGINE.glob("*.py"):
		for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
			names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
			if isinstance(node, ast.ImportFrom) and node.level == 0:
				names = [node.module]
			for name in names:
				root = name.split(".")[0]
				assert root in allowed or root in sys.stdlib_module_names, (path.name, name)
