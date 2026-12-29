"""The domain must stay free of frameworks, storage, network and AI."""

import ast
import sys
from pathlib import Path

import invoice_desk.domain.models as models

FOLDER = Path(models.__file__).parent


def _imported_modules(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "use absolute imports"
            yield node.module


def test_domain_depends_only_on_itself_pydantic_and_the_standard_library():
    files = sorted(FOLDER.glob("**/*.py"))
    assert len(files) >= 5
    for path in files:
        for module in _imported_modules(path):
            root = module.split(".")[0]
            allowed = (
                root in sys.stdlib_module_names
                or root == "pydantic"
                or module.startswith("invoice_desk.domain")
            )
            assert allowed, f"{path.name} imports {module}"
