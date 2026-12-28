"""One credential from every source, read the same way everywhere, and never shown.

The sources come from `SourceKind`, the commands from the harness table, and
the sensitive names and patterns from `core/logging.py`."""

from __future__ import annotations

import contextlib
import inspect
import io
import itertools
import json
import logging
import re
import string
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args
from urllib.parse import quote

import pytest

from aa_auto_sdr.api.auth import credentials_to_aanalytics2_config
from aa_auto_sdr.cli.commands import config as config_commands
from aa_auto_sdr.cli.parser import build_parser
from aa_auto_sdr.core import credentials, notices
from aa_auto_sdr.core import logging as tool_logging
from aa_auto_sdr.core.exceptions import ConfigError
from aa_auto_sdr.core.exit_codes import ExitCode
from tests.contracts._harness import ACTIONS, RSID, Workspace

FIELDS = tuple(credentials._REQUIRED_FIELDS)
KINDS = get_args(credentials.SourceKind)
FLAG_KINDS = ("flag_config", "flag_profile", "profile_variable")
AMBIENT_KINDS = ("environment", "dotenv", "default_config")  # highest first
TEXT_KINDS = {"environment", "dotenv"}  # these hold text only
# The line of `--config-status` that stands for a source.
CHAIN_LINE = {**dict.fromkeys(FLAG_KINDS, 1), "environment": 2, "dotenv": 3, "default_config": 4}


def good(kind: str) -> dict[str, Any]:
    """A complete credential whose values tell which source they came from."""
    n = KINDS.index(kind)
    return {
        "org_id": f"ORG{n}000@AdobeOrg",
        "client_id": f"cid{n}wxyzqrstuvkjhgmn{n}",
        "secret": f"zZ{n}+q/9=Kw%7{n}Tb",
        "scopes": f"openid, AdobeID,,scope{n}",  # untidy, as people write it: every view shows it as it is
    }


class Machine:
    """A home folder, a working folder and the environment, with one writer per source."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.work, self.home = root / "work", root / "home"
        self.work.mkdir(exist_ok=True)
        self.home.mkdir(exist_ok=True)
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.chdir(self.work)

    def path(self, kind: str) -> Path | None:
        return {
            "flag_profile": self.home / ".aa" / "orgs" / "flagged" / "config.json",
            "profile_variable": self.home / ".aa" / "orgs" / "named" / "config.json",
            "flag_config": self.home / "given.json",
            "dotenv": self.work / ".env",
            "default_config": self.work / "config.json",
        }.get(kind)

    def put(self, kind: str, values: dict[str, Any] | None) -> dict[str, str]:
        """Write a source, or remove it when `values` is None. Returns the lookup arguments that name it."""
        path = self.path(kind)
        if path is None:
            for name in FIELDS:
                self.monkeypatch.delenv(name.upper(), raising=False)
                if values and name in values:
                    self.monkeypatch.setenv(name.upper(), values[name])
            return {}
        if kind == "profile_variable":
            self.monkeypatch.delenv("AA_PROFILE", raising=False)
        if values is None:
            path.unlink(missing_ok=True)
            return {}
        path.parent.mkdir(parents=True, exist_ok=True)
        if kind == "dotenv":
            path.write_text("".join(f"{k.upper()}='{v}'\n" for k, v in values.items()), encoding="utf-8")
            return {}
        path.write_text(json.dumps(values), encoding="utf-8")
        if kind == "profile_variable":
            self.monkeypatch.setenv("AA_PROFILE", "named")
        return {"flag_profile": {"profile": "flagged"}, "flag_config": {"config": str(path)}}.get(kind, {})


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    return Machine(tmp_path, monkeypatch)


def quietly(call: Callable[[], Any]) -> tuple[Any, str, str]:
    """The result of `call`, its stdout and its stderr."""
    out, err = io.StringIO(), io.StringIO()
    notices.reset()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        result = call()
    return result, out.getvalue(), err.getvalue()


def test_every_source_has_a_writer(machine: Machine) -> None:
    assert set(FLAG_KINDS) | set(AMBIENT_KINDS) == set(KINDS), "a source was added: give Machine a writer for it"
    for kind in KINDS:
        given = machine.put(kind, good(kind))
        found = credentials.lookup(**given)
        assert [s.kind for s in found.sources if s.used] == [kind]
        machine.put(kind, None)


# --- one field at a time -----------------------------------------------------

TEXT_JUNK: list[Any] = ["", "   ", "\t", "  padded  ", "text"]
JSON_JUNK: list[Any] = [
    *TEXT_JUNK,
    None,
    7,
    1.5,
    float("nan"),
    True,
    False,
    [],
    ["x", "y"],
    [None],
    [["x"]],
    {},
    {"k": "v"},
]

# What str() makes of these: "None", "nan", "['x', 'y']". No command may show it as a value.
PYTHON_TEXT = {str(v) for v in JSON_JUNK if v is None or str(v) == "nan" or (isinstance(v, (list, dict)) and v)}


def accepted_text(field: str, junk: Any) -> str | None:
    """The text a source may give Adobe for this value, or None when it must refuse the value."""
    if isinstance(junk, str):
        return junk.strip() or None
    if type(junk) is int:
        return str(junk)
    if field == "scopes" and isinstance(junk, list) and junk and all(isinstance(i, str) for i in junk):
        return ",".join(junk)
    return None


def test_each_field_reaches_adobe_as_its_own_text_or_is_refused(machine: Machine) -> None:
    failures = []
    for kind, field in itertools.product(KINDS, FIELDS):
        absent = {k: v for k, v in good(kind).items() if k != field}
        cases = [(absent, "absent", None)]
        cases += [
            ({**good(kind), field: junk}, repr(junk), accepted_text(field, junk))
            for junk in (TEXT_JUNK if kind in TEXT_KINDS else JSON_JUNK)
        ]
        for values, label, expected in cases:
            case = f"{kind}: {field} is {label}"
            given = machine.put(kind, values)
            try:
                creds, _, _ = quietly(lambda given=given: credentials.resolve(**given))
            except ConfigError as exc:
                if expected is not None:
                    failures.append(f"{case}: refused: {exc}")
                if good(kind)["secret"] in str(exc):
                    failures.append(f"{case}: the message holds the secret")
                continue
            except Exception as exc:
                failures.append(f"{case}: {type(exc).__name__}: {exc}")
                continue
            sent = credentials_to_aanalytics2_config(creds)
            want = {**good(kind), field: expected}
            if sent != want:
                failures.append(f"{case}: Adobe would get {sent[field]!r}, not {expected!r}")
        machine.put(kind, None)
    assert not failures, "Read each source with credentials.from_fields.\n" + "\n".join(failures)


# Commands that read or show a credential. --profile-add asks for text, and --sample-config prints a template.
CREDENTIAL_ACTIONS = [
    a for a in ACTIONS if ("profile" in a or "config" in a) and a not in ("profile_add", "sample_config")
]
# Short enough that a mask made of the first and last characters would show all of it.
SHORT_CLIENT_ID = "zq7w8x9y"


def test_no_command_shows_junk_as_text_or_shows_the_credential(ws: Workspace) -> None:
    failures = []
    for name in FIELDS:
        ws.monkeypatch.delenv(name.upper())
    parts = [ws.home / ".aa" / "orgs" / "prod" / "config.json", Path(ws.files["creds"]), ws.root / "config.json"]
    assert len(CREDENTIAL_ACTIONS) >= 6
    base = {**good("flag_profile"), "client_id": SHORT_CLIENT_ID}
    ways = [("--log-level", "DEBUG"), ("--format", "json")]
    junk_cases = [(field, junk, ways[0]) for field in FIELDS for junk in (None, 7, ["x", "y"], {"k": "v"})]
    for (field, junk, way), action in itertools.product(
        [("scopes", base["scopes"], way) for way in ways] + junk_cases, CREDENTIAL_ACTIONS
    ):
        for path in parts:
            path.write_text(json.dumps({**base, field: junk}), encoding="utf-8")
        result = ws.action(action, "--profile-overwrite", *way)
        case = f"{ws.argv(action)[0]} {way[1]} with {field}={junk!r}"
        shown = result.out + result.err
        if result.escaped or result.code not in (ExitCode.OK, ExitCode.CONFIG, ExitCode.USAGE):
            failures.append(f"{case}: exit {result.code} {result.escaped!r}")
        if str(junk) in PYTHON_TEXT and re.search(rf"(?<!\w){re.escape(str(junk))}(?!\w)", shown):
            failures.append(f"{case}: shows {junk}")
        if base["secret"] in shown or SHORT_CLIENT_ID in shown:
            failures.append(f"{case}: shows the secret or the whole client ID")
        if (
            action == "profile_import"
            and result.code == ExitCode.OK
            and not credentials.lookup(profile="imported").creds
        ):
            failures.append(f"{case}: wrote a profile that no run can use")
    assert not failures, "\n".join(dict.fromkeys(failures))


# --- which source wins -------------------------------------------------------

STATES = ("absent", "partial", "blank", "complete")


def in_state(kind: str, state: str) -> dict[str, Any] | None:
    values = good(kind)
    if state == "absent":
        return None
    if state == "partial":
        return {**values, "secret": "  "}
    if state == "blank":
        return dict.fromkeys(values, " ")
    return values


def shown_values(text: str) -> dict[str, str]:
    """The `name: value` lines of a text output."""
    pairs = re.findall(r"^\s*(org_id|client_id|scopes):\s+(.*)$", text, flags=re.MULTILINE)
    return dict(pairs)


def test_every_view_of_the_lookup_names_the_source_a_run_uses(machine: Machine) -> None:
    failures = []
    explicit = [None, *((kind, state) for kind in FLAG_KINDS for state in ("complete", "partial"))]
    for states in itertools.product(STATES, repeat=len(AMBIENT_KINDS)):
        # Below a flag, the states of the other sources do not change the winner, so a few are enough.
        few = len(set(states)) == 1
        for kind, state in zip(AMBIENT_KINDS, states, strict=True):
            machine.put(kind, in_state(kind, state))
        for first in explicit if few else [None]:
            given = machine.put(first[0], in_state(*first)) if first else {}
            case = f"{first} {dict(zip(AMBIENT_KINDS, states, strict=True))}"
            # Rule L3.2: the first source that holds any field wins, and it must hold all four.
            order = [first] if first else list(zip(AMBIENT_KINDS, states, strict=True))
            winner = next(((k, s) for k, s in order if s in ("partial", "complete")), None)
            expected = winner[0] if winner and winner[1] == "complete" else None

            config, profile = given.get("config"), given.get("profile")
            credentials.set_config_path(config)
            try:
                used, _, _ = quietly(lambda p=profile: credentials.resolve(profile=p))
            except ConfigError:
                used = None
            wanted = good(expected)["org_id"] if expected else None
            if (used.org_id if used else None) != wanted:
                failures.append(f"{case}: resolve() used {used and used.source}, not {expected}")

            matched = [e.priority for e in credentials.resolution_chain(profile=profile) if e.matched]
            if matched != ([CHAIN_LINE[expected]] if expected else []):
                failures.append(f"{case}: --config-status marks line {matched} for {expected}")
            code, text, _ = quietly(lambda p=profile: config_commands.config_status(profile=p))
            json_code, out, _ = quietly(lambda p=profile: config_commands.config_status(profile=p, format_name="json"))
            payload = json.loads(out)
            if not (code == json_code == (ExitCode.OK if expected else ExitCode.CONFIG)) or payload["ok"] != (
                code == 0
            ):
                failures.append(f"{case}: exit {code}, with JSON {json_code}, ok={payload['ok']}")
            if [s["kind"] for s in payload["sources"] if s["used"]] != ([expected] if expected else []):
                failures.append(f"{case}: the JSON marks another source: {payload['sources']}")
            in_json = {k: payload["credential"][k] for k in ("org_id", "client_id", "scopes") if expected}
            if shown_values(text) != in_json:
                failures.append(f"{case}: text {shown_values(text)} and JSON {in_json} differ")
            entries = payload["problems"] + payload["notices"] + payload["warnings"]
            if not all(isinstance(e["code"], str) and e["code"] and e["message"] for e in entries):
                failures.append(f"{case}: an entry has no code or no message: {entries}")
            if any(good(kind)["secret"] in text + out for kind in KINDS):
                failures.append(f"{case}: the secret is shown")
            if first:
                machine.put(first[0], None)
            credentials.set_config_path(None)
    assert not failures, f"{len(failures)} problems\n" + "\n".join(failures[:20])


# --- the files and folders of a source ----------------------------------------


def _file_forms(text: str) -> dict[str, bytes]:
    return {
        "byte-order mark": b"\xef\xbb\xbf" + text.encode(),
        "UTF-16": text.encode("utf-16"),
        "not UTF-8": b"\xff\xfe\x00\x80",
        "cut short": text.encode()[: len(text) // 2],
        "empty": b"",
        "a list": b'["org_id"]',
        "a text": b'"org_id"',
        "null": b"null",
    }


def test_a_damaged_file_is_a_config_error_and_a_byte_order_mark_is_not(ws: Workspace) -> None:
    failures = []
    for name in FIELDS:
        ws.monkeypatch.delenv(name.upper())
    text = json.dumps(good("default_config"))
    dotenv = "".join(f"{k.upper()}='{v}'\n" for k, v in good("dotenv").items())
    profile = ws.home / ".aa" / "orgs" / "prod" / "config.json"
    files = {
        ws.root / "config.json": (text, ["--config-status"]),
        ws.root / ".env": (dotenv, ["--config-status"]),
        profile: (text, ["--config-status", "--profile", "prod"]),
        ws.home / "given.json": (text, ["--config-status", "--config", str(ws.home / "given.json")]),
        ws.home / "import.json": (
            text,
            ["--profile-import", "new", str(ws.home / "import.json"), "--profile-overwrite"],
        ),
    }
    for path, (good_text, argv) in files.items():
        for form, content in [*_file_forms(good_text).items(), ("a folder", None)]:
            path.unlink(missing_ok=True)
            path.write_bytes(content) if content is not None else path.mkdir()
            for run in (argv, [RSID, *argv[1:]] if "status" in argv[0] else argv):
                result = ws.run(run)
                want = ExitCode.OK if form == "byte-order mark" else ExitCode.CONFIG
                if result.escaped or result.code != want:
                    failures.append(f"{path.name} is {form}: {run[0]} gives exit {result.code}, {result.escaped!r}")
            if path.is_dir():
                path.rmdir()
        path.unlink(missing_ok=True)
    assert not failures, "\n".join(failures)


def test_every_profile_command_agrees_on_which_profiles_exist(ws: Workspace) -> None:
    """A folder that holds only snapshots is not a profile. A folder with a config.json is one."""
    orgs = ws.home / ".aa" / "orgs"
    states = {"none": [], "empty": [""], "snapshots": ["snapshots/x.json"], "saved": ["config.json"]}
    for state, files in states.items():
        for file in files:
            (orgs / state / file).parent.mkdir(parents=True, exist_ok=True)
            if file:
                (orgs / state / file).write_text(json.dumps(good("flag_profile")), encoding="utf-8")
        exists = state == "saved"
        views = {
            "--profile-list": state in ws.run(["--profile-list"]).out.split(),
            "--profile-show": ws.run(["--profile-show", state]).code == ExitCode.OK,
            "--profile-test": ws.run(["--profile-test", state]).code == ExitCode.OK,
            "a run": credentials.lookup(profile=state).creds is not None,
            "--profile-import": ws.run(["--profile-import", state, ws.files["creds"]]).code != ExitCode.OK,
        }
        assert views == dict.fromkeys(views, exists), f"a profile folder with {files}"


def test_a_profile_that_a_command_saves_can_be_used(ws: Workspace) -> None:
    """Each command that writes a profile refuses the answers and the files that a run would refuse."""
    whole = good("flag_profile")
    problems, saved = [], 0
    for field, value in itertools.product(FIELDS, (whole["org_id"], "", "  ", "\t")):
        fields = whole | {field: value}
        source = ws.root / "source.json"
        source.write_text(json.dumps(fields), encoding="utf-8")
        for flag, extra in (("--profile-add", []), ("--profile-import", [str(source)])):
            name = f"new{saved}"
            result = ws.run([flag, name, *extra], stdin="".join(f"{fields[f]}\n" for f in FIELDS))
            usable = credentials.lookup(profile=name).creds is not None
            saved += usable
            exists = (ws.home / ".aa" / "orgs" / name).exists()
            if result.escaped or not (usable == exists == (result.code == ExitCode.OK)):
                problems.append(f"{flag} with {field}={value!r}: exit {result.code}, saved: {exists}, usable: {usable}")
    assert saved == 2 * len(FIELDS)
    assert not problems, "\n".join(problems)


def test_a_profile_name_cannot_leave_the_profiles_folder(ws: Workspace) -> None:
    outside = ws.home / ".aa" / "escape"
    outside.mkdir()
    (outside / "config.json").write_text(json.dumps(good("flag_profile")), encoding="utf-8")
    before = sorted(p for p in ws.home.rglob("*") if "orgs/prod" not in p.as_posix())
    named = {
        a: i for a, spec in ACTIONS.items() for i, t in enumerate(spec.argv) if i == 1 and a.startswith("profile_")
    }
    assert len(named) >= 4
    failures = []
    for bad in ("../escape", "..", ".", "/", str(outside), "..\\escape", ""):
        runs = {f"--{a.replace('_', '-')}": [ws.argv(a)[0], bad, *ws.argv(a)[2:]] for a in named}
        runs["--profile"] = [RSID, "--profile", bad, "--snapshot"]
        if bad:
            runs["AA_PROFILE"] = [RSID, "--snapshot"]
        for way, argv in runs.items():
            ws.monkeypatch.setenv("AA_PROFILE", bad if way == "AA_PROFILE" else "")
            if way == "--profile" and not bad:
                continue  # see EMPTY_FLAG_IS_SILENT
            result = ws.run(argv, stdin="o@AdobeOrg\nclient\nsecret\nscope\n")
            if result.escaped or result.code not in (ExitCode.CONFIG, ExitCode.USAGE):
                failures.append(f"{way} {bad!r}: exit {result.code}, {result.escaped!r}")
        ws.monkeypatch.delenv("AA_PROFILE", raising=False)
    after = sorted(p for p in ws.home.rglob("*") if "orgs/prod" not in p.as_posix())
    created = [str(p) for p in after if p not in before and "orgs/default" not in p.as_posix()]
    assert not failures, "Call profiles.check_profile_name before a path is built.\n" + "\n".join(failures)
    assert not created, f"files were written for a refused name: {created}"


# Flags whose empty value goes unreported, with the reason.
EMPTY_FLAG_IS_SILENT = {"profile": 'cli/main.py documents that --profile "" has always meant "no profile"'}


def test_an_empty_source_flag_is_never_ignored_in_silence(ws: Workspace) -> None:
    """`--config ""` comes from an unset shell variable. The run must not use another credential quietly."""
    flags = set(inspect.signature(credentials.lookup).parameters) & {a.dest for a in build_parser()._actions}
    assert flags == {"config", "profile"}
    for flag in flags:
        result = ws.run([RSID, f"--{flag}", ""])
        reported = result.code != ExitCode.OK or re.search(rf"--{flag}\b.*empty", result.err) is not None
        assert reported == (flag not in EMPTY_FLAG_IS_SILENT), (
            f'warn about --{flag} "" when it is ignored, or correct EMPTY_FLAG_IS_SILENT: {result}'
        )


# --- redaction ----------------------------------------------------------------

PRINTABLE = [c for c in string.printable if not c.isspace()]
# Every printable character at the start, in the middle and at the end of a secret.
SECRETS = [s for c in PRINTABLE for s in (f"{c}Q7x9Kz4vTw", f"Q7x9{c}Kz4{c}vTw", f"Q7x9Kz4vTw{c}")] + [
    "".join(PRINTABLE)
]

NAMED_SHAPES: dict[str, Callable[[str, str], str]] = {
    "form": lambda name, s: f"x=1&{name}={quote(s, safe='')}&y=2",
    "JSON": lambda name, s: json.dumps({"x": 1, name: s, "y": 2}),
    "compact JSON": lambda name, s: json.dumps({"x": 1, name: s, "y": 2}, separators=(",", ":")),
    "Python dict": lambda name, s: repr({"x": 1, name: s, "y": 2}),
    "keyword argument": lambda name, s: f"f(x=1, {name}={s!r}, y=2)",
    "upper-case name": lambda name, s: json.dumps({"x": 1, name.upper(): s, "y": 2}),
}
HEADER_SHAPES: dict[str, Callable[[str], str]] = {
    "header": lambda s: f"GET /\r\nAuthorization: Bearer {s}\r\nHost: y",
    "basic header": lambda s: f"Authorization: Basic {s}",
    "bare token": lambda s: f"token Bearer {s} was refused",
    "headers in JSON": lambda s: json.dumps({"Authorization": f"Bearer {s}", "y": 2}),
    "headers in Python": lambda s: repr({"Authorization": f"Bearer {s}", "y": 2}),
}
# Text around a secret under a name the patterns do not know. Only scrub(), which knows the secret, covers these.
FREE_SHAPES: dict[str, Callable[[str], str]] = {
    "sentence": lambda s: f"Adobe refused {s} today",
    "URL": lambda s: f"https://example.com/?key={quote(s, safe='')}",
    "path": lambda s: f"https://example.com/{quote(s)}",
    "JSON": lambda s: json.dumps({"note": s}),
    "Python": lambda s: repr({"note": s}),
}


def survivors(text: str, secret: str, render: Callable[[str], str]) -> set[str]:
    """The 4-character runs of the secret, in any written form, that are still in `text`."""
    forms = {secret, quote(secret, safe=""), json.dumps(secret)[1:-1], repr(secret)[1:-1]}
    runs = {form[i : i + 4] for form in forms for i in range(len(form) - 3)}
    own_words = render("") + "[REDACTED]" + credentials.MASK
    return {run for run in runs if run in text and run not in own_words}


def _shapes() -> dict[str, Callable[[str], str]]:
    named = {
        f"{label} {name}": lambda s, shape=shape, name=name: shape(name, s)
        for label, shape in NAMED_SHAPES.items()
        for name in tool_logging._SENSITIVE_FIELDS
    }
    return {**named, **HEADER_SHAPES}


def test_every_pattern_is_exercised_and_a_planted_leak_is_seen() -> None:
    for pattern, _ in tool_logging._REDACTION_PATTERNS:
        assert any(pattern.search(shape("abcd1234")) for shape in _shapes().values()), (
            f"no shape in this file reaches the pattern {pattern.pattern}: add one"
        )
    assert survivors("x=[REDACTED]/9KzT", "ab/9KzT", lambda s: s) == {"/9Kz", "9KzT"}


def test_no_part_of_a_secret_survives_redaction() -> None:
    failures = []
    for (label, shape), secret in itertools.product(_shapes().items(), SECRETS):
        text = tool_logging.redact_text(shape(secret))
        if left := survivors(text, secret, shape):
            failures.append(f"redact_text, {label}: {shape(secret)!r} keeps {sorted(left)}")
        if label.startswith(tuple(NAMED_SHAPES)) and not re.search(r"y\W+2", text):
            failures.append(f"redact_text, {label}: {shape(secret)!r} lost the text after the secret: {text!r}")
    # The characters that a server issues, sent without URL encoding.
    for name, secret in itertools.product(tool_logging._SENSITIVE_FIELDS, SECRETS[:-1]):
        if not set(secret) & set("&'\""):
            text = tool_logging.redact_text(f"{name}={secret}")
            if survivors(text, secret, lambda s, name=name: f"{name}={s}"):
                failures.append(f"redact_text, plain form: {name}={secret} -> {text}")
    for (label, shape), secret in itertools.product({**_shapes(), **FREE_SHAPES}.items(), SECRETS):
        creds = credentials.Credentials(**{**good("environment"), "secret": secret}, source="env")
        if left := survivors(credentials.scrub(shape(secret), creds), secret, shape):
            failures.append(f"scrub, {label}: {shape(secret)!r} keeps {sorted(left)}")
    assert not failures, f"{len(failures)} leaks. Widen _REDACTION_PATTERNS.\n" + "\n".join(failures[:25])


def test_every_part_of_a_log_record_is_shown_without_its_token() -> None:
    secret = "Q7x9/Kz4+vTw="
    text = f"Authorization: Bearer {secret}"
    try:
        raise ValueError(text)
    except ValueError as exc:
        exc_info = (type(exc), exc, exc.__traceback__)
    records = {
        "message": {"msg": text},
        "arguments": {"msg": "Authorization: Bearer %s", "args": (secret,)},
        "exception as message": {"msg": ValueError(text)},
        "traceback": {"msg": "failed", "exc_info": exc_info},
        "stack": {"msg": "failed", "stack_info": text},
        "extra": {"msg": "failed", "error": text},
        **{f"extra {n}": {"msg": "failed", n: secret} for n in tool_logging._SENSITIVE_FIELDS},
    }
    formatters = (tool_logging.JSONFormatter(run_mode="single"), logging.Formatter("%(message)s"))
    for (part, fields), formatter in itertools.product(records.items(), formatters):
        record = logging.makeLogRecord(dict(fields))
        tool_logging.SensitiveDataFilter().filter(record)
        line = formatter.format(record)
        assert not survivors(line, secret, lambda s: s), f"the {part} of a record keeps the token: {line}"
        shown = "extra" not in part or isinstance(formatter, tool_logging.JSONFormatter)
        assert ("REDACTED" in line) == shown, f"{type(formatter).__name__} leaves out the {part}: {line}"


def test_a_client_id_is_never_shown_in_full() -> None:
    for length in range(41):
        client_id = (string.ascii_lowercase + string.digits + "@#~!%")[:length]
        for shown in (
            credentials.mask_client_id(client_id),
            credentials.Credentials("o", client_id, "s", "x", "env").shown().client_id,
        ):
            assert client_id not in shown or not client_id, f"{length} characters: {shown}"
            assert sum(c in client_id for c in shown) <= 8, f"{length} characters: {shown}"
