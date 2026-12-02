"""Meta-test: the Ossie format adds no runtime dependency.

`--format ossie` writes with the standard library only. PyYAML, pydantic,
jsonschema and the Apache Ossie Python package are development dependencies
for the tests, so no module under `src/` may import them."""

from __future__ import annotations

import ast
from pathlib import Path

SRC_DIR = Path(__file__).parent.parent.parent / "src" / "aa_auto_sdr"
TEST_ONLY = {"yaml", "pydantic", "jsonschema", "ossie"}


def _imported_top_level_modules(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def test_src_never_imports_the_test_only_ossie_dependencies() -> None:
    files = sorted(SRC_DIR.rglob("*.py"))
    assert files
    offenders = {
        str(path.relative_to(SRC_DIR)): sorted(_imported_top_level_modules(path) & TEST_ONLY)
        for path in files
        if _imported_top_level_modules(path) & TEST_ONLY
    }
    assert offenders == {}


def test_the_import_scan_sees_a_forbidden_import(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text("import os\nimport yaml.parser\nfrom pydantic import BaseModel\nfrom . import ossie\n")
    assert _imported_top_level_modules(sample) & TEST_ONLY == {"yaml", "pydantic"}
