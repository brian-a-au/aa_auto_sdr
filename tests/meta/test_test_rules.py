"""Rules for the tests: isolation, no wall clock, and no check that cannot fail.

`tests/conftest.py` isolates every test. The first part proves that each of its
fixtures works. The second part reads every test file as an AST."""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from aa_auto_sdr import __version__
from aa_auto_sdr.core.exit_codes import ExitCode
from tests import conftest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
SRC = ROOT / "src" / "aa_auto_sdr"
TREES = {p.relative_to(ROOT).as_posix(): ast.parse(p.read_text(encoding="utf-8")) for p in sorted(TESTS.rglob("*.py"))}


# --- isolation ----------------------------------------------------------------


def test_a_test_sees_nothing_of_the_developer(tmp_path_factory: pytest.TempPathFactory) -> None:
    """HOME and the working folder are temporary, and no credential variable is set."""
    temporary = tmp_path_factory.getbasetemp().resolve()
    assert Path.home().resolve().is_relative_to(temporary)
    assert Path.cwd().resolve().is_relative_to(temporary)
    assert not set(os.environ) & {*conftest._CREDENTIAL_VARIABLES, *conftest._SETTING_VARIABLES}


def test_git_reads_no_setting_of_the_developer() -> None:
    """A signing key, a hook folder or another default branch would change what the git tests do."""

    def settings(**extra: str) -> set[str]:
        command = ["git", "config", "--list", "--show-scope"]
        listed = subprocess.run(command, env={**os.environ, **extra}, capture_output=True, encoding="utf-8", check=True)
        return set(listed.stdout.splitlines())

    ours = {f"command\t{conftest._GIT_SETTINGS['GIT_CONFIG_KEY_0']}={conftest._GIT_SETTINGS['GIT_CONFIG_VALUE_0']}"}
    assert settings() == ours
    Path("planted").write_text("[commit]\n\tgpgsign = true\n", encoding="utf-8")
    assert settings(GIT_CONFIG_GLOBAL="planted") == ours | {"global\tcommit.gpgsign=true"}


def _environment_reads(tree: ast.Module, readers: set[str]) -> set[str]:
    """Literal names in `os.environ.get("X")`, `os.environ["X"]`, `os.getenv("X")` and calls of `readers`."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called, argument = ast.unparse(node.func), node.args[0] if node.args else None
        elif isinstance(node, ast.Subscript):
            called, argument = ast.unparse(node.value), node.slice
        else:
            continue
        known = {"os.environ", "os.environ.get", "os.getenv"} | readers
        if called in known and isinstance(argument, ast.Constant):
            names.add(argument.value)
    return names


def test_every_variable_that_the_tool_reads_is_cleared() -> None:
    """Otherwise a test result depends on the shell of the developer, or a test writes to the CI step summary."""
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in SRC.rglob("*.py")]
    # Functions that read the variable which their first parameter names.
    readers = {
        function.name
        for tree in trees
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        and function.args.args
        and re.search(rf"environ(\.get\(|\[){function.args.args[0].arg}\b", ast.unparse(function))
    }
    read = set().union(*(_environment_reads(tree, readers) for tree in trees)) - {
        "HOME"
    }  # points at a temporary folder
    assert {"SECRET", "NOTION_TOKEN"} <= read
    assert read == {*conftest._CREDENTIAL_VARIABLES, *conftest._SETTING_VARIABLES}, (
        "Add the variable to _CREDENTIAL_VARIABLES or _SETTING_VARIABLES in tests/conftest.py, or remove it there."
    )


def test_a_child_process_is_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard in conftest.py refuses the real home, the checkout and real credentials."""
    good = {"HOME": os.environ["HOME"], "USERPROFILE": os.environ["USERPROFILE"]}
    real = {"HOME": str(conftest.REAL_HOME), "USERPROFILE": str(conftest.REAL_HOME)}
    monkeypatch.setitem(conftest.REAL_ENV, "SECRET", "x")
    tool = [sys.executable, "-m", "aa_auto_sdr", "-V"]
    assert conftest.child_process_leaks(tool, good, Path.cwd()) == []
    assert conftest.child_process_leaks(tool, real, Path.cwd()) == ["HOME is the real home"]
    assert conftest.child_process_leaks(tool, {"HOME": good["HOME"]}, Path.cwd()) == ["HOME is the real home"]
    assert conftest.child_process_leaks(tool, good | {"SECRET": "x"}, Path.cwd()) == ["env has SECRET"]
    assert "checkout" in conftest.child_process_leaks(["aa_auto_sdr", "-V"], good, ROOT)[0]
    with pytest.raises(RuntimeError, match="temporary HOME"):
        subprocess.run(tool, cwd=ROOT, check=False)


def test_a_child_process_has_no_web_access() -> None:
    script = "import urllib.request as u; print(u.getproxies()['https'])"
    result = subprocess.run(
        [sys.executable, "-c", script], env={**os.environ}, capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == conftest._NO_WEB["https_proxy"]


# In reverse order, the test that looks runs after the tests that leave something behind.
LEAKY = """
import logging, os, sys
from pathlib import Path
from aa_auto_sdr.core import credentials
from aa_auto_sdr.output import notion_database

def test_sees_nothing():
    assert not [h for h in logging.getLogger().handlers if type(h) is logging.StreamHandler]
    assert logging.getLogger().level != 1
    assert credentials._config_path is None
    assert not notion_database._DATA_SOURCE_CACHE
    assert "LEFT_BEHIND" not in os.environ
    assert not Path("left-behind").exists()

def test_leaves_a_folder(tmp_path):
    os.chdir(tmp_path)
    Path("left-behind").touch()

def test_leaves_a_variable():
    os.environ["LEFT_BEHIND"] = "1"

def test_leaves_module_state():
    logging.getLogger().addHandler(logging.StreamHandler(sys.stderr))
    logging.getLogger().setLevel(1)
    credentials.set_config_path("config.json")
    notion_database._DATA_SOURCE_CACHE["db1"] = "x"
"""


def test_state_of_one_test_does_not_reach_the_next(tmp_path: Path) -> None:
    """Run a small suite of tests that leave state behind, under the real conftest.py, in reverse order."""
    (tmp_path / "conftest.py").write_text((TESTS / "conftest.py").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "test_leaky.py").write_text(LEAKY, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers = unit\n", encoding="utf-8")
    command = [sys.executable, "-m", "pytest", "-rA", "-p", "no:cacheprovider", "--reverse-order", "test_leaky.py"]
    output = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False).stdout
    outcomes = re.findall(r"^(PASSED|FAILED|ERROR) test_leaky.py::(\w+)", output, re.MULTILINE)
    assert outcomes == [
        ("PASSED", "test_leaves_module_state"),
        ("PASSED", "test_leaves_a_variable"),
        ("PASSED", "test_leaves_a_folder"),
        ("PASSED", "test_sees_nothing"),
        ("ERROR", "test_leaves_a_variable"),
    ], output


# --- rules over the AST -------------------------------------------------------

# A sleep is allowed only where it holds a worker thread, and no test compares a clock.
SLEEPS_ALLOWED = {
    "tests/pipeline/test_workers_coverage.py": "holds the other worker while the queue is cancelled",
    "tests/pipeline/test_workers_result_order.py": "makes the workers finish in reverse order",
}


def sleeps(tree: ast.Module) -> list[str]:
    """Do not wait for real time: a clock can tick in steps of 15.6 ms on Windows. Patch the clock instead."""
    found = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) in {"time.sleep", "sleep"}]
    return [f"line {node.lineno}: {ast.unparse(node)}" for node in found]


def skips(tree: ast.Module) -> list[str]:
    """Do not turn a test off for good. A skip needs a condition; importorskip hides a missing test dependency."""
    found = []
    for node in ast.walk(tree):
        text = ast.unparse(node) if isinstance(node, ast.Call | ast.Attribute) else ""
        if (
            re.match(r"pytest\.(importorskip\(|mark\.(skip|xfail)\b)", text)
            or "allow_module_level" in text
            or re.match(r"collect_ignore", getattr(node, "id", ""))
        ):
            found.append(f"line {node.lineno}: {text or node.id}")
    return found


def old_version_literals(tree: ast.Module) -> list[str]:
    """Do not write the current version in a test. Import __version__, or every release must edit the test."""
    return [f"line {n.lineno}" for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value == __version__]


# These test a rule or a fixture of the test suite itself.
SELF_TESTS = {
    "test_outbound_connection_is_refused",
    "test_outbound_connect_ex_is_refused",
    "test_legacy_patterns_catch_known_1_4_entry_points",
    "test_the_import_scan_sees_a_forbidden_import",
    "test_a_matrix_job_does_not_report_its_bare_name",
    "test_the_watch_check_reports_a_planted_fault",
    "test_a_wrong_jq_filter_is_reported",
    "test_the_source_scan_sees_each_kind_of_read",
    "test_a_wrong_json_example_is_reported",
    "test_the_check_reports_a_planted_write",
    "test_only_a_heading_a_first_cell_or_a_list_item_explains_an_option",
}
_NOT_OURS = set(sys.stdlib_module_names) | {"pytest"}


def unrelated_tests(tree: ast.Module) -> list[str]:
    """A test must use the package or a file of the repository. One that compares its own constants cannot fail."""
    ours: set[str] = {"__file__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            module = getattr(node, "module", None)
            for alias in node.names:
                if getattr(node, "level", 0) or (module or alias.name).split(".")[0] not in _NOT_OURS:
                    ours.add((alias.asname or alias.name).split(".")[0])
    # Module-level names, so a helper, a fixture or a constant leads on to what it uses.
    defined: dict[str, list[ast.stmt]] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef):
            defined.setdefault(node.name, []).append(node)
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            for name in ast.walk(node):
                if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store):
                    defined.setdefault(name.id, []).append(node)

    def reaches(node: ast.AST, seen: set[str]) -> bool:
        for part in ast.walk(node):
            if isinstance(part, ast.Constant) and "aa_auto_sdr" in str(part.value):
                return True  # the target of a monkeypatch, or a module name
            name = getattr(part, "id", None) or getattr(part, "arg", None)
            if name in ours:
                return True
            if name in defined and name not in seen:
                seen.add(name)
                if any(reaches(definition, seen) for definition in defined[name]):
                    return True
        return False

    tests = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]
    return [f"line {t.lineno}: {t.name}" for t in tests if t.name not in SELF_TESTS and not reaches(t, {t.name})]


def _logging_modules() -> set[str]:
    return {
        path.relative_to(ROOT).as_posix()
        for path in SRC.rglob("*.py")
        if re.search(r"\blogger\.(debug|info|warning|error|exception|critical)\(", path.read_text(encoding="utf-8"))
    }


VOCABULARIES: dict[str, set[object]] = {
    "exit codes": {int(code) for code in ExitCode},
    "modules": {path.relative_to(ROOT).as_posix() for path in SRC.rglob("*.py")},
    "modules that log": _logging_modules(),
}
# (file, name of the list) -> the test in that file which compares the list with the source.
LISTS_WITH_THEIR_OWN_CHECK = {
    ("tests/core/test_logging_vocabulary.py", "INSTRUMENTED_MODULES"): "test_every_logging_module_is_listed_or_exempt",
}


def _values(node: ast.AST) -> Iterator[tuple[int, set[object]]]:
    """Every literal list, tuple, set or dict (its keys) of constants, also as `Path("...")` elements."""
    for part in ast.walk(node):
        items = getattr(part, "elts", None) or [key for key in getattr(part, "keys", []) if key]
        items = [i.args[0] if isinstance(i, ast.Call) and len(i.args) == 1 else i for i in items]
        if items and all(isinstance(item, ast.Constant) for item in items):
            yield part.lineno, {item.value for item in items}


def incomplete_lists(tree: ast.Module) -> list[str]:
    """A list that holds most exit codes or modules, but not all, is out of date. Read them from ExitCode or from src/."""
    found = []
    for statement in tree.body:
        name = ast.unparse(statement.targets[0]) if isinstance(statement, ast.Assign) else ""
        name = ast.unparse(statement.target) if isinstance(statement, ast.AnnAssign) else name
        for line, values in _values(statement):
            for kind, vocabulary in VOCABULARIES.items():
                missing = vocabulary - values
                if missing and values <= vocabulary and len(values) * 2 >= len(vocabulary):
                    found.append(f"line {line}: {name or 'a list'} of {kind} misses {sorted(missing, key=str)[:5]}")
    return found


_MOST_MODULES = sorted(VOCABULARIES["modules that log"])[1:]
# rule -> (allowed files, a good snippet, bad snippets)
RULES: dict[Callable[[ast.Module], list[str]], tuple[set[str], str, list[str]]] = {
    sleeps: (
        set(SLEEPS_ALLOWED),
        "monkeypatch.setattr('time.sleep', lambda _s: None)",
        ["time.sleep(1.01)", "from time import sleep\nsleep(1)"],
    ),
    skips: (
        set(),
        "pytestmark = pytest.mark.skipif(os.name == 'nt', reason='x')",
        ["pytestmark = pytest.mark.skip", "pytest.skip('x', allow_module_level=True)", "pytest.importorskip('yaml')"],
    ),
    old_version_literals: ({"tests/test_version.py"}, "x = '0.0.0'", [f"assert v == {__version__!r}"]),
    unrelated_tests: (
        set(),
        "from aa_auto_sdr import cli\nX = cli.x\ndef helper(): return X\ndef test_a(): assert helper()",
        ["X = {'a'}\ndef test_a(): assert X == {'a'}", "def test_a(tmp_path): assert tmp_path"],
    ),
    incomplete_lists: (
        set(),
        "for code in (0, 10, 11): pass\nX = [int(c) for c in ExitCode]",
        [
            "def test_a():\n  for code in (0, 1, 2, 10, 11, 12, 13, 14): pass",
            f"MODULES = {_MOST_MODULES!r}",
        ],
    ),
}


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.__name__)
def test_every_test_file_follows_the_rule(rule: Callable[[ast.Module], list[str]]) -> None:
    allowed = RULES[rule][0]
    found = {name: rule(tree) for name, tree in TREES.items()}
    if rule is incomplete_lists:
        for (name, target), check in LISTS_WITH_THEIR_OWN_CHECK.items():
            assert f"def {check}(" in (ROOT / name).read_text(encoding="utf-8")
            found[name] = [text for text in found[name] if f": {target} of " not in text]
    unused = sorted(name for name in allowed if not found.get(name))
    assert not unused, f"Remove the exemption, the file no longer needs it: {unused}"
    bad = [f"{name} {text}" for name, texts in found.items() if name not in allowed for text in texts]
    assert not bad, f"{rule.__doc__}\n" + "\n".join(bad)


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.__name__)
def test_each_rule_reports_a_planted_violation(rule: Callable[[ast.Module], list[str]]) -> None:
    _, good, bad = RULES[rule]
    assert rule(ast.parse(good)) == []
    for snippet in bad:
        assert rule(ast.parse(snippet)), snippet


def test_the_exempt_self_tests_exist() -> None:
    names = {n.name for tree in TREES.values() for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert names >= SELF_TESTS


# --- secrets and guardrails ---------------------------------------------------

# The form of a real Adobe client secret.
_SECRET = re.compile(r"p8e-[A-Za-z0-9_-]{20,}")


def test_no_file_holds_an_adobe_secret() -> None:
    """Write a made-up value that does not look real. A real form sets off secret scanners and can hide a real one."""
    assert _SECRET.search("p8e-" + "a1B2_" * 6)
    folders = ("src", "tests", "docs", "scripts", "benchmarks", "sample_outputs", ".github")
    files = [p for folder in folders for p in (ROOT / folder).rglob("*") if p.is_file() and p.suffix != ".pyc"]
    files += [*ROOT.glob("*.md"), *ROOT.glob("*.example")]  # not config.json, which can be a developer's own
    assert len(files) > 100
    held = [str(p.relative_to(ROOT)) for p in files if _SECRET.search(p.read_text(encoding="utf-8", errors="ignore"))]
    assert not held, f"{test_no_file_holds_an_adobe_secret.__doc__} {held}"


def guardrail_files() -> set[str]:
    patterns = ("contracts/test_*.py", "meta/test_*.py", "docs/test_docs_*.py")
    return {p.relative_to(TESTS).as_posix() for pattern in patterns for p in TESTS.glob(pattern)}


def test_every_guardrail_file_is_listed() -> None:
    """Deleting or renaming a guardrail must also change this list, so a review sees it."""
    listed = set((TESTS / "meta" / "guardrails.txt").read_text(encoding="utf-8").split())
    assert listed == guardrail_files(), (
        f"Update tests/meta/guardrails.txt. Not listed: {sorted(guardrail_files() - listed)}. "
        f"Gone: {sorted(listed - guardrail_files())}. A guardrail may go only when another check covers its rule."
    )


def test_guardrails_are_never_skipped() -> None:
    """A guardrail runs on every platform and Python version: no skip, no skipif, no xfail."""
    pattern = re.compile(r"pytest\.(skip\(|mark\.(skip|xfail))")
    found = [
        f"tests/{name} line {node.lineno}"
        for name in sorted(guardrail_files())
        for node in ast.walk(TREES[f"tests/{name}"])
        if isinstance(node, ast.Call | ast.Attribute) and pattern.match(ast.unparse(node))
    ]
    assert not found, f"{test_guardrails_are_never_skipped.__doc__}\n{found}"
