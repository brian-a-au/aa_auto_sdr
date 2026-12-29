"""The code rules that `test_code_rules.py` runs on src/. Ruff and mypy cover the rest.

A rule is a function that takes one parsed `Module` and yields the nodes that
break it. `@rule` adds it to `RULES` with the fix that the failure message
gives, one or more bad snippets and one good snippet. The snippets are checked
as if they stood in the file named by `at`."""

from __future__ import annotations

import argparse
import ast
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from aa_auto_sdr.cli.parser import build_parser

SRC = Path(__file__).parent.parent.parent / "src" / "aa_auto_sdr"

# Attributes that cli/main.py adds to the parsed namespace.
DERIVED_OPTIONS = {
    "retry_policy": "built from the three retry flags",
    "quality_rules": "the naming rules and exceptions of --quality-policy",
}


def name_of(node: ast.AST | None) -> str:
    """The last part of a name: `open` for `open`, `path.open` and `path.open(...)`."""
    if isinstance(node, ast.Call):
        node = node.func
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def keywords(call: ast.Call) -> dict[str | None, ast.expr]:
    return {k.arg: k.value for k in call.keywords}


def is_const(node: ast.AST | None, *values: object) -> bool:
    return isinstance(node, ast.Constant) and node.value in values


@dataclass
class Module:
    """One source file, with the lookups that several rules need."""

    path: str
    source: str
    tree: ast.Module = field(init=False)
    parents: dict[ast.AST, ast.AST] = field(init=False)

    def __post_init__(self) -> None:
        self.tree = ast.parse(self.source)
        self.parents = {child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}

    def all(self, *kinds: type[ast.AST]) -> Iterator[ast.AST]:
        return (node for node in ast.walk(self.tree) if isinstance(node, kinds))

    def calls(self, *names: str) -> Iterator[ast.Call]:
        return (n for n in self.all(ast.Call) if isinstance(n, ast.Call) and (not names or name_of(n) in names))

    def ancestors(self, node: ast.AST) -> Iterator[ast.AST]:
        while node in self.parents:
            node = self.parents[node]
            yield node

    def function(self, node: ast.AST) -> ast.AST:
        """The innermost function around `node`, or the module."""
        return next((a for a in self.ancestors(node) if isinstance(a, ast.FunctionDef)), self.tree)

    def where(self, node: ast.AST) -> str:
        """`file::function`, the key of an exemption. It does not change when lines move."""
        return f"{self.path}::{getattr(self.function(node), 'name', '<module>')}"

    def caught(self, node: ast.AST) -> set[str]:
        """The exception names that the `try` statements around `node` handle."""
        found: set[str] = set()
        child = node
        for parent in self.ancestors(node):
            if isinstance(parent, ast.Try) and child in parent.body:
                for handler in parent.handlers:
                    found |= self.handled(handler)
            child = parent
        return found

    def handled(self, handler: ast.ExceptHandler) -> set[str]:
        if handler.type is None:
            return {"BaseException"}
        names = {name_of(n) for n in ast.walk(handler.type)}
        # A constant such as `_LOAD_ERRORS = (OSError, ValueError)` stands for its items.
        for node in self.tree.body:
            if isinstance(node, ast.Assign) and name_of(node.targets[0]) in names:
                names |= {name_of(n) for n in ast.walk(node.value)}
        return names


@dataclass(frozen=True)
class Rule:
    name: str
    fix: str
    check: Callable[[Module], Iterator[ast.AST]]
    at: str
    bad: tuple[str, ...]
    good: str


RULES: dict[str, Rule] = {}


def rule(*, fix: str, at: str, bad: tuple[str, ...], good: str):
    def add(check: Callable[[Module], Iterator[ast.AST]]) -> Callable[[Module], Iterator[ast.AST]]:
        name = check.__name__
        RULES[name] = Rule(name, fix, check, at, bad, good)
        return check

    return add


# --- text and files ---------------------------------------------------------


@rule(
    fix="Pass encoding= (utf-8). Without it Windows uses its own code page. For subprocess, that goes for text=True.",
    at="core/x.py",
    bad=(
        "path.write_text(body)",
        "path.open('a')",
        "open(path)",
        "RotatingFileHandler(path, maxBytes=1)",
        "subprocess.run(args, text=True)",
        "os.fdopen(fd, 'w')",
    ),
    good="path.open('rb')\nos.open(path, flags)\nopen(path, encoding='utf-8')\nsubprocess.run(args)\npath.read_text('utf-8')",
)
def text_needs_encoding(m: Module) -> Iterator[ast.AST]:
    """Ruff PLW1514 does not see a path of unknown type, a log handler or a subprocess."""
    for call in m.calls():
        given, name = keywords(call), name_of(call)
        if "encoding" in given:
            continue
        if name in ("open", "fdopen") and not ast.unparse(call.func).startswith(("os.open", "webbrowser.", "zipfile.")):
            position = 0 if isinstance(call.func, ast.Attribute) and name == "open" else 1
            mode = given.get("mode") or (call.args[position] if len(call.args) > position else None)
            if not (isinstance(mode, ast.Constant) and "b" in str(mode.value)):
                yield call
        elif (
            (name == "read_text" and not call.args)
            or (name == "write_text" and len(call.args) < 2)
            or name.endswith(("FileHandler", "TextIOWrapper"))
            or (name in ("run", "Popen", "check_output") and is_const(given.get("text"), True))
        ):
            yield call


@rule(
    fix="Only core/stdout.py writes CSV to stdout: call write_stdout_exact(). A plain write doubles the line ends on Windows.",
    at="cli/x.py",
    bad=("body = csv_text(rows)\nsys.stdout.write(body)", "body = csv_text(rows)\nprint(body)"),
    good="write_stdout_exact(csv_text(rows))\nsys.stdout.write(json.dumps(x) + '\\n')\nprint(f'{n} rows')",
)
def csv_on_stdout_is_exact(m: Module) -> Iterator[ast.AST]:
    """A variable that holds CSV is found by its nearest assignment above the call."""
    assigned = [n for n in m.all(ast.Assign) if isinstance(n, ast.Assign)]
    for call in m.calls("write", "print"):
        if ast.unparse(call.func) not in ("sys.stdout.write", "print") or not call.args or "file" in keywords(call):
            continue
        value: ast.AST = call.args[0]
        above = [n for n in assigned if name_of(n.targets[0]) == name_of(value) and n.lineno < call.lineno]
        if isinstance(value, ast.Name) and above:
            value = max(above, key=lambda n: n.lineno).value
        if any(name_of(n) == "csv_text" for n in ast.walk(value)):
            yield call


@rule(
    fix="Put the call in a try that handles OSError, print one error line and return ExitCode.OUTPUT.",
    at="cli/commands/x.py",
    bad=(
        "def run():\n    atomic_write_text(p, t, encoding='utf-8')",
        "def _save():\n    p.write_text(t, encoding='utf-8')\ndef run():\n    _save()",
        "def setup():\n    RotatingFileHandler(p, encoding='utf-8')",
    ),
    good="def _save():\n    p.write_text(t)\ndef run():\n    try:\n        _save()\n    except OSError:\n        return 15",
)
def file_write_handles_oserror(m: Module) -> Iterator[ast.AST]:
    """In cli/ and the log setup. A helper may leave the error to its callers, if each caller in the file handles it."""
    if not m.path.startswith("cli/") and m.path != "core/logging.py":
        return
    leaking: set[str] = set()
    writers = {
        "atomic_write_text",
        "atomic_write_path",
        "atomic_write_built",
        "write_json",
        "write_text",
        "write_bytes",
        "write_profile",
    }
    handles = {"OSError", "Exception", "BaseException"}
    while True:
        open_calls = [
            call
            for call in m.calls()
            if (name_of(call) in writers | leaking or name_of(call).endswith("FileHandler"))
            and not m.caught(call) & handles
        ]
        called = {name_of(c) for c in m.calls()}
        passed_on = {getattr(m.function(c), "name", "") for c in open_calls} & called
        if passed_on <= leaking:
            break
        leaking |= passed_on
    yield from (c for c in open_calls if getattr(m.function(c), "name", "") not in leaking)


@rule(
    fix="Handle UnicodeDecodeError and OSError too (ValueError covers JSONDecodeError and UnicodeDecodeError).",
    at="core/x.py",
    bad=(
        "try:\n    d = json.loads(p.read_text())\nexcept json.JSONDecodeError:\n    raise E",
        "try:\n    d = json.load(p.open())\nexcept (json.JSONDecodeError, OSError):\n    raise E",
    ),
    good="try:\n    d = json.loads(p.read_text())\nexcept (OSError, ValueError):\n    raise E",
)
def json_file_errors_are_complete(m: Module) -> Iterator[ast.AST]:
    for call in m.calls("read_text", "open", "load"):
        caught = m.caught(call)
        any_error = caught & {"Exception", "BaseException"}
        unicode = caught & {"ValueError", "UnicodeError", "UnicodeDecodeError"}
        if "JSONDecodeError" in caught and not any_error and not (unicode and "OSError" in caught):
            yield call


@rule(
    fix='The one name for stdout is "-". Every other word is a file path, so do not compare with it.',
    at="cli/x.py",
    bad=("if output in ('-', 'stdout'): pass", "NAMES = frozenset({'-', '/dev/stdout'})", "x = output == 'stdout'"),
    good="x = output == '-'\nprint('writes to stdout')",
)
def stdout_has_one_name(m: Module) -> Iterator[ast.AST]:
    groups = (ast.Compare, ast.Set, ast.List, ast.Tuple)
    yield from (
        n for n in m.all(ast.Constant) if is_const(n, "stdout", "/dev/stdout") and isinstance(m.parents[n], groups)
    )


@rule(
    fix="Test os.altsep in the same function. On Windows a path can hold / as well as \\.",
    at="snapshot/x.py",
    bad=("def f(t):\n    return os.sep in t",),
    good="def f(t):\n    return os.sep in t or (os.altsep is not None and os.altsep in t)",
)
def separator_test_knows_altsep(m: Module) -> Iterator[ast.AST]:
    for node in m.all(ast.Attribute):
        if ast.unparse(node) in ("os.sep", "os.path.sep") and "altsep" not in ast.unparse(m.function(node)):
            yield node


@rule(
    fix="Read snapshot folders through folder_entries() or list_snapshots() in snapshot/store.py. They report a folder that cannot be read.",
    at="cli/commands/x.py",
    bad=("files = sorted(folder.glob('*.json'))", "for e in os.scandir(folder): pass"),
    good="files = list_snapshots(folder, rsid=rsid)",
)
def snapshot_folder_has_one_reader(m: Module) -> Iterator[ast.AST]:
    """core/ is left out: it knows no snapshots, and lists only the profile folders."""
    for call in m.calls("glob", "rglob", "iglob", "scandir", "listdir", "iterdir"):
        if not m.path.startswith("core/") and m.where(call) != "snapshot/store.py::folder_entries":
            yield call


@rule(
    fix="Pass allow_abbrev=False. With it, `--form` works as `--format`, and code that looks for the full name misses it.",
    at="cli/x.py",
    bad=("p = argparse.ArgumentParser(prog='x')",),
    good="p = argparse.ArgumentParser(prog='x', allow_abbrev=False)",
)
def parser_takes_no_short_forms(m: Module) -> Iterator[ast.AST]:
    for call in m.calls("ArgumentParser"):
        if not any(k.arg == "allow_abbrev" and is_const(k.value, False) for k in call.keywords):
            yield call


# --- text for the person ------------------------------------------------------


@rule(
    fix="Say what the tool does now. The release that changed it belongs in CHANGELOG.md (CLAUDE.md, Documentation conventions).",
    at="cli/x.py",
    bad=(
        "p.add_argument('--fast', help='No effect until v9.8.0')",
        "print(f'{key} was removed in 9.8.1')",
        "TEXT = 'Cache (since v9.8):\\n'",
    ),
    good=(
        "'''New in v9.8.0.'''\nTABLE_VERSION = 'v9.8.0'\nprint('Analytics API 2.0, delay 0.5, schema v4')\n"
        "print(f'version {__version__}')"
    ),
)
def text_names_no_release(m: Module) -> Iterator[ast.AST]:
    """Any text with a space in it can reach the person. A docstring cannot, and a bare version is data."""
    for node in m.all(ast.Constant):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and not isinstance(m.parents[node], ast.Expr):
            text = node.value.strip()
            if re.search(r"\s", text) and re.search(r"\bv\d+\.\d+|\b\d+\.\d+\.\d+\b", text):
                yield node


# --- stdout, stderr and prompts ----------------------------------------------


def leading_text(node: ast.AST) -> str:
    """The literal text of a message, with `{}` for each value in it."""
    if isinstance(node, ast.JoinedStr):
        return "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return str(node.value) if isinstance(node, ast.Constant) else ""


def prints_on_stdout(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
        return False
    call = node.value
    return ast.unparse(call.func) == "sys.stdout.write" or (name_of(call) == "print" and "file" not in keywords(call))


@rule(
    fix="Pass file=sys.stderr. stdout holds only the result, which a caller can parse.",
    at="cli/x.py",
    bad=("print(f'error: {e}')", "print(f'api error on {r}: {e}', flush=True)", "print('Warning: old file')"),
    good="print(f'error: {e}', file=sys.stderr)\nprint('0 errors found')",
)
def error_text_goes_to_stderr(m: Module) -> Iterator[ast.AST]:
    for call in m.calls("print"):
        text = leading_text(call.args[0]) if call.args else ""
        if "file" not in keywords(call) and re.match(r"(?i)[^:]{0,40}\b(error|warning)\b[^:]{0,40}:", text.strip()):
            yield call


@rule(
    fix="Pass file=sys.stderr. When a run fails, stdout must not hold text that a caller reads as the result.",
    at="cli/x.py",
    bad=(
        "def f():\n    print('(none visible)')\n    exit_code = ExitCode.NOT_FOUND.value\n    return exit_code",
        "def f():\n    print('aborted')\n    print('try --yes')\n    return int(ExitCode.USAGE)",
        "def f():\n    sys.stdout.write('no')\n    raise SystemExit(2)",
    ),
    good="def f():\n    print('done')\n    return ExitCode.OK.value\ndef g():\n    print('no', file=sys.stderr)\n    return 2",
)
def failure_prints_nothing_on_stdout(m: Module) -> Iterator[ast.AST]:
    """A print that is directly followed, in the same block, by a nonzero exit code."""
    for node in ast.walk(m.tree):
        for block in (getattr(node, part, None) for part in ("body", "orelse", "finalbody")):
            if not isinstance(block, list):
                continue
            for index, statement in enumerate(block):
                if not prints_on_stdout(statement):
                    continue
                rest = [
                    s for s in block[index + 1 :] if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Call))
                ]
                if rest and _is_failure(rest[0]):
                    yield statement


def _is_failure(statement: ast.stmt) -> bool:
    value: ast.AST | None = None
    if isinstance(statement, (ast.Return, ast.Assign)):
        value = statement.value
    elif (
        isinstance(statement, ast.Raise)
        and isinstance(statement.exc, ast.Call)
        and name_of(statement.exc) == "SystemExit"
    ):
        value = statement.exc.args[0] if statement.exc.args else None
    if value is None:
        return False
    text = ast.unparse(value)
    is_code = isinstance(value, ast.Constant) and type(value.value) is int and value.value != 0
    return is_code or ("ExitCode." in text and "ExitCode.OK" not in text)


@rule(
    fix="Call ask() or ask_hidden() in core/_confirm.py. They prompt on stderr and handle Ctrl+C and Ctrl+D.",
    at="cli/x.py",
    bad=("answer = input('Name: ')", "secret = getpass.getpass('Secret: ')"),
    good="answer = ask('Name: ')",
)
def prompts_use_the_helper(m: Module) -> Iterator[ast.AST]:
    for call in m.calls("input", "getpass"):
        if ast.unparse(call.func) in ("input", "getpass", "getpass.getpass") and m.path != "core/_confirm.py":
            yield call


# --- values from outside ------------------------------------------------------


@rule(
    fix="str(None) is the text 'None'. Use text_or() from core/text.py, or _str_or()/_object_field()/_list() in api/fetch.py.",
    at="api/x.py",
    bad=(
        "x = str(r.get('name', ''))",
        "x = dict(r.get('definition') or {})",
        "x = str(_get(r, 'name', rsid))",
    ),
    good="x = _str_or(r, 'name', '')\ny = text_or(r.get('name'), '')\nz = str(r['id'])",
)
def no_conversion_of_get(m: Module) -> Iterator[ast.AST]:
    """In api/ also with `or`, since the NaN of an empty table cell counts as true."""
    in_api = m.path.startswith("api/")
    for call in m.calls("str", "dict", "list", "int"):
        if not isinstance(call.func, ast.Name) or not call.args or (name_of(call) != "str" and not in_api):
            continue
        value: ast.AST = call.args[0]
        if in_api and isinstance(value, ast.BoolOp):
            value = value.values[0]
        if isinstance(value, ast.Call) and name_of(value) in ("get", "_get"):
            yield call


@rule(
    fix="Read the cell with _get(), _str_or() or a sibling. A missing table cell is NaN, which .get() returns as it is.",
    at="api/x.py",
    bad=("import pandas as pd\nn = raw.get('name')",),
    good="import pandas as pd\nn = _get(raw, 'name')\nok = raw.get('rsid') == rsid\nt = isinstance(raw.get('id'), str)",
)
def table_cells_are_read_nan_safe(m: Module) -> Iterator[ast.AST]:
    """In a module that uses pandas. A comparison or a type test of the raw cell is safe."""
    if not re.search(r"^import pandas", m.source, re.MULTILINE):
        return
    for call in m.calls("get"):
        parent = m.parents[call]
        safe = isinstance(parent, ast.Compare) or name_of(parent) == "isinstance"
        if call.args and isinstance(call.args[0], ast.Constant) and not safe:
            yield call


@rule(
    fix="Import it only in its one home, so that a change in the package reaches one file. See HOMES in this module.",
    at="output/x.py",
    bad=("import pandas as pd", "from aanalytics2 import Login"),
    good="import json",
)
def package_has_one_home(m: Module) -> Iterator[ast.AST]:
    for node in m.all(ast.Import, ast.ImportFrom):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else [getattr(node, "module", None) or ""]
        if any(HOMES.get(name.split(".")[0], m.path) != m.path for name in names):
            yield node


HOMES = {"aanalytics2": "api/client.py", "pandas": "api/fetch.py"}


@rule(
    fix="Do not turn a failure into an empty result, which looks like success. Raise a typed error, or log a warning first.",
    at="output/x.py",
    bad=("def f():\n    try:\n        return load()\n    except OSError:\n        return {}",),
    good="def f():\n    try:\n        return load()\n    except OSError as e:\n        raise OutputError(str(e)) from e",
)
def handler_returns_no_empty_result(m: Module) -> Iterator[ast.AST]:
    for handler in m.all(ast.ExceptHandler):
        first = handler.body[0]
        value = first.value if isinstance(first, ast.Return) else None
        if (isinstance(value, ast.Dict) and not value.keys) or (
            isinstance(value, (ast.List, ast.Tuple)) and not value.elts
        ):
            yield handler


@rule(
    fix="Handle re.error, OverflowError and RecursionError. A pattern from a user can raise each of them.",
    at="sdr/x.py",
    bad=("try:\n    re.compile(pattern)\nexcept re.error:\n    raise E",),
    good="A = re.compile('a+')\ntry:\n    re.compile(p)\nexcept (re.error, OverflowError, RecursionError):\n    raise E",
)
def user_pattern_errors_are_complete(m: Module) -> Iterator[ast.AST]:
    for call in m.calls("compile"):
        literal = all(isinstance(n, (ast.Constant, ast.JoinedStr, ast.BinOp)) for n in call.args[:1])
        complete = {"error", "OverflowError", "RecursionError"} <= m.caught(call)
        if ast.unparse(call.func) == "re.compile" and not literal and not complete:
            yield call


@rule(
    fix="Check math.isfinite() in the same function. float() accepts 'nan' and 'inf', and nan passes every range check.",
    at="cli/x.py",
    bad=("def f(s):\n    v = float(s)\n    if v <= 0:\n        raise E\n    return v",),
    good="def f(s):\n    v = float(s)\n    if not math.isfinite(v) or v <= 0:\n        raise E\n    return v",
)
def parsed_float_is_finite(m: Module) -> Iterator[ast.AST]:
    for call in m.calls("float"):
        if call.args and not isinstance(call.args[0], ast.Constant) and "isfinite" not in ast.unparse(m.function(call)):
            yield call


@rule(
    fix="The last row wins in this form, but sdr/builder.py keeps the first. Fill the dict with setdefault() in a loop.",
    at="snapshot/x.py",
    bad=("by_id = {item['id']: item for item in rows}", "by_id = {r.id: r for r in rows}"),
    good="names = {r.id: r.name for r in rows}\nfor r in rows:\n    by_id.setdefault(r['id'], r)",
)
def index_by_id_keeps_the_first(m: Module) -> Iterator[ast.AST]:
    for node in m.all(ast.DictComp):
        key, value = node.key, node.value
        by_id = (isinstance(key, ast.Subscript) and is_const(key.slice, "id")) or (
            isinstance(key, ast.Attribute) and key.attr == "id"
        )
        if by_id and isinstance(value, ast.Name) and value.id == name_of(node.generators[0].target):
            yield node


@rule(
    fix="Pass the value to mask_client_id(), or print Credentials.shown(). Only sign-in code reads the real value.",
    at="cli/x.py",
    bad=("print(creds.client_id)", "extra = {'client_id_prefix': creds.client_id[:8]}", "s = creds.secret"),
    good="print(mask_client_id(creds.client_id))\ndef f(shown: ShownCredential):\n    print(shown.client_id)\nok = bool(c and c.secret)",
)
def credential_values_stay_masked(m: Module) -> Iterator[ast.AST]:
    if m.path in ("core/credentials.py", "api/auth.py", "api/sign_in.py"):
        return
    for node in m.all(ast.Attribute):
        if node.attr not in ("client_id", "secret"):
            continue
        function = m.function(node)
        shown = {
            a.arg
            for a in (function.args.args + function.args.kwonlyargs if isinstance(function, ast.FunctionDef) else [])
            if a.annotation is not None and name_of(a.annotation) == "ShownCredential"
        }
        used_by = {name_of(a) for a in m.ancestors(node) if isinstance(a, ast.Call)}
        if name_of(node.value) not in shown and not used_by & {"mask_client_id", "fixed_mask", "bool"}:
            yield node


# --- command line options -----------------------------------------------------

_PARSER = build_parser()
OPTIONS = {action.dest: action for action in _PARSER._actions}


def accepts_falsy_value(action: argparse.Action) -> bool:
    """True when the person can give the option a value that is false in a test, e.g. `""` or `0`."""
    if action.nargs is not None:
        return False
    for raw in ("", "0"):
        try:
            value = action.type(raw) if callable(action.type) else raw
        except (argparse.ArgumentTypeError, ValueError):
            continue
        if not value and (action.choices is None or value in action.choices):
            return True
    return False


VALUE_OPTIONS = {dest for dest, action in OPTIONS.items() if accepts_falsy_value(action)}


def namespaces(m: Module) -> set[str]:
    """The variables of a file that hold the parsed command line."""
    names = {a.arg for a in m.all(ast.arg) if a.annotation is not None and name_of(a.annotation) == "Namespace"}
    return names | {name_of(n.targets[0]) for n in m.all(ast.Assign) if name_of(n.value) == "parse_args" and n.targets}


def option_read(node: ast.AST | None, held_by: set[str]) -> str | None:
    """The option that `ns.x` or `getattr(ns, "x", ...)` reads. "*" when the name is a variable."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in held_by:
        return node.attr
    if isinstance(node, ast.Call) and name_of(node) == "getattr" and name_of(node.args[0]) in held_by:
        return str(node.args[1].value) if isinstance(node.args[1], ast.Constant) else "*"
    return None


@rule(
    fix="Fix the name. Each name read from the parsed command line is a parser destination or is in DERIVED_OPTIONS.",
    at="cli/x.py",
    bad=("def f(ns: argparse.Namespace):\n    return getattr(ns, 'snapshot_folder', None)",),
    good="def f(ns: argparse.Namespace):\n    return ns.snapshot_dir, getattr(ns, 'retry_policy', None)",
)
def option_names_exist(m: Module) -> Iterator[ast.AST]:
    held_by = namespaces(m)
    for node in m.all(ast.Attribute, ast.Call):
        option = option_read(node, held_by)
        if option not in (None, "*") and option not in OPTIONS and option not in DERIVED_OPTIONS:
            yield node


@rule(
    fix="Test the option with `is not None`. An empty value or 0 is still the option being given.",
    at="cli/x.py",
    bad=(
        "def f(ns: argparse.Namespace):\n    if ns.profile_add:\n        return 1",
        "def f(ns: argparse.Namespace):\n    return bool(getattr(ns, 'list_metrics', None))",
        "def f(ns: argparse.Namespace):\n    x = getattr(ns, name)\n    if x and y:\n        return 1",
    ),
    good=(
        "def f(ns: argparse.Namespace):\n    if ns.profile_add is not None or ns.quiet or ns.batch:\n"
        "        return ns.format or 'excel'"
    ),
)
def value_options_are_compared_with_none(m: Module) -> Iterator[ast.AST]:
    """`ns.x or <constant>` is allowed: it names the default for an empty value."""
    held_by = namespaces(m)
    # Local variables that hold an option, by function.
    local = {
        (m.function(n), name_of(n.targets[0])): option_read(n.value, held_by)
        for n in m.all(ast.Assign)
        if isinstance(n.targets[0], ast.Name)
    }
    for node in ast.walk(m.tree):
        if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)):
            tested = [node.test]
        elif isinstance(node, ast.BoolOp):
            tested = node.values
            if isinstance(node.op, ast.Or) and (
                isinstance(node.values[-1], (ast.Constant, ast.List, ast.Tuple)) or name_of(node.values[-1]).isupper()
            ):
                continue
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            tested = [node.operand]
        elif isinstance(node, ast.Call) and name_of(node) == "bool":
            tested = node.args
        else:
            continue
        for value in tested:
            option = option_read(value, held_by)
            if option is None and isinstance(value, ast.Name):
                option = local.get((m.function(value), value.id))
            if option in VALUE_OPTIONS or (option == "*" and _may_be_value_option(m, value)):
                yield value


def _may_be_value_option(m: Module, node: ast.AST) -> bool:
    """For `getattr(ns, name)` in a loop: True unless the table of the loop names only options without a value."""
    loop = next((a for a in m.ancestors(node) if isinstance(a, ast.For)), None)
    table: ast.AST | None = loop.iter if loop else None
    if isinstance(table, ast.Name):
        table = next((n.value for n in m.all(ast.Assign) if name_of(n.targets[0]) == table.id), None)
    named = {n.value for n in ast.walk(table) if isinstance(n, ast.Constant)} & set(OPTIONS) if table else set()
    return not named or bool(named & VALUE_OPTIONS)


@rule(
    fix="Use a named type that states the range: _positive_int, _non_negative_int, _positive_float, or _any_int for no range.",
    at="cli/parser.py",
    bad=("p.add_argument('--limit', type=int)", "p.add_argument('--delay', type=float)"),
    good="p.add_argument('--limit', type=_non_negative_int)",
)
def number_options_state_their_range(m: Module) -> Iterator[ast.AST]:
    yield from (c for c in m.calls("add_argument") if name_of(keywords(c).get("type")) in ("int", "float"))
