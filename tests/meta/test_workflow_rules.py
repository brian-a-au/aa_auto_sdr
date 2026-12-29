"""Shape rules for every file in .github/workflows.

The files are read with PyYAML, which the dev environment holds through
apache-ossie. Every rule is a function that returns its violations, so
`test_each_rule_reports_a_planted_violation` can prove that it finds one."""

from __future__ import annotations

import copy
import re
import tomllib
from collections.abc import Callable, Iterator
from functools import cache
from itertools import product
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FILES = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
UV_VERSION = "0.13.6"
# What `uv run` and `uv sync` must say about the lock. The last two re-resolve on
# purpose: the lowest and the newest versions that pyproject.toml allows.
LOCK_FLAGS = {"--locked", "--frozen", "--no-project", "--resolution", "--upgrade"}

Workflow = dict[Any, Any]


def triggers(workflow: Workflow) -> dict[str, Any]:
    """The `on:` block. YAML 1.1 reads the bare key `on` as True."""
    on = workflow.get("on", workflow.get(True))
    if isinstance(on, str):
        return {on: None}
    return dict.fromkeys(on) if isinstance(on, list) else on


def steps(workflow: Workflow) -> Iterator[tuple[str, dict[str, Any], dict[str, Any]]]:
    for name, job in workflow["jobs"].items():
        for step in job.get("steps", []):
            yield name, job, step


def commands(script: str) -> list[str]:
    """The lines of a `run:` script without comments, with `\\` continuations joined."""
    lines = re.sub(r"\\\n\s*", " ", script).splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def scripts(workflow: Workflow) -> Iterator[tuple[str, dict[str, Any], dict[str, Any], list[str]]]:
    for name, job, step in steps(workflow):
        if "run" in step:
            yield name, job, step, commands(step["run"])


# --- the rules ---------------------------------------------------------------


def permissions_are_set(_text: str, workflow: Workflow) -> list[str]:
    """Set `permissions:` at the top of the workflow. Without it, the job token gets the repository default."""
    top = workflow.get("permissions")
    if top is None:
        return ["no top-level permissions"]
    return [f"top-level {scope}: write; ask for it on the job" for scope, level in top.items() if level == "write"]


def jobs_have_a_timeout(_text: str, workflow: Workflow) -> list[str]:
    """Set `timeout-minutes` on every job. The default is six hours."""
    return [name for name, job in workflow["jobs"].items() if not isinstance(job.get("timeout-minutes"), int)]


def push_is_limited(_text: str, workflow: Workflow) -> list[str]:
    """Limit `push` to main or to tags, or a pull request runs the workflow twice."""
    on = triggers(workflow)
    push = on.get("push") or {}
    if "push" not in on or push.get("branches") == ["main"] or (push.get("tags") and not push.get("branches")):
        return []
    return [f"push: {push}"]


def pull_request_runs_are_cancelled(_text: str, workflow: Workflow) -> list[str]:
    """A workflow for push and pull_request sets `concurrency`, so a new commit stops the old run."""
    on = triggers(workflow)
    return ["no concurrency"] if {"push", "pull_request"} <= set(on) and "concurrency" not in workflow else []


def can_be_started_by_hand(_text: str, workflow: Workflow) -> list[str]:
    """A workflow that no pull request runs has `workflow_dispatch`, so a change to it can be tried."""
    on = set(triggers(workflow))
    return ["no workflow_dispatch"] if not on & {"pull_request", "workflow_dispatch"} else []


def uv_is_pinned(_text: str, workflow: Workflow) -> list[str]:
    """Pin the same uv in every setup-uv step. Another uv can write another lockfile format."""
    return [
        f"{job}: version {step.get('with', {}).get('version')!r}, not {UV_VERSION}"
        for job, _, step in steps(workflow)
        if step.get("uses", "").startswith("astral-sh/setup-uv@") and step.get("with", {}).get("version") != UV_VERSION
    ]


def uv_cache_keeps_wheels(_text: str, workflow: Workflow) -> list[str]:
    """Say `enable-cache` in every setup-uv step, and `prune-cache: false` with it, or wheels are downloaded each run."""
    found = []
    for job, _, step in steps(workflow):
        if step.get("uses", "").startswith("astral-sh/setup-uv@"):
            options = step.get("with", {})
            if options.get("enable-cache") is not False and options.get("prune-cache") is not False:
                found.append(f"{job}: cache is on without prune-cache: false")
    return found


def uv_commands_use_the_lock(_text: str, workflow: Workflow) -> list[str]:
    """Give `uv run` and `uv sync` one of LOCK_FLAGS, or CI can test other versions than uv.lock holds."""
    found = []
    for job, _, _, lines in scripts(workflow):
        for line in lines:
            found += [
                f"{job}: {call}"
                for call in re.findall(r"\buv (?:run|sync)\b[^|;&]*", line)
                if not LOCK_FLAGS & set(re.split(r"[\s=]+", call))
            ]
    return found


def uvx_tools_are_pinned(_text: str, workflow: Workflow) -> list[str]:
    """Name an exact version in every `uvx` call: `uvx tool@1.2.3`."""
    return [
        f"{job}: {call}"
        for job, _, _, lines in scripts(workflow)
        for line in lines
        for call in re.findall(r"\buvx .*", line)
        if not re.match(r"uvx (?:--\S+ )*[\w-]+@\d+\.\d+\.\d+(?:\s|$)", call)
    ]


def actions_are_pinned(text: str, _workflow: Workflow) -> list[str]:
    """Pin every action to a 40-digit commit SHA and name the version: `uses: owner/name@<sha> # v1.2.3`."""
    uses = re.findall(r"^\s*(?:- )?uses:\s*(.+?)\s*$", text, re.MULTILINE)
    return [u for u in uses if not u.startswith("./") and not re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v\d+(\.\d+)*", u)]


def pipes_keep_the_exit_code(_text: str, workflow: Workflow) -> list[str]:
    """A script with a pipe needs `set -o pipefail` or `shell: bash`, or a failed command on the left looks like success."""
    return [
        f"{job}: {step.get('name')}"
        for job, _, step, lines in scripts(workflow)
        if any(re.search(r"(?<!\|)\|(?!\|)", line) for line in lines)
        and step.get("shell") != "bash"
        and not any(re.match(r"set -\w*o pipefail", line) for line in lines)
    ]


def failures_are_not_ignored(text: str, workflow: Workflow) -> list[str]:
    """Explain every `|| true` and `continue-on-error` in a comment above it, or on its line."""
    found = [
        f"{name}: continue-on-error"
        for name, job in workflow["jobs"].items()
        if job.get("continue-on-error") or any(s.get("continue-on-error") for s in job.get("steps", []))
    ]
    lines = text.splitlines()
    for number, line in enumerate(lines):
        if re.search(r"\|\|\s*(true|:)(\s|\)|$)", line) and not line.lstrip().startswith("#"):
            above = lines[number - 1].lstrip() if number else ""
            if "#" not in line and not above.startswith("#"):
                found.append(f"line {number + 1}: {line.strip()}")
    return found


def scripts_do_not_parse_with_grep(_text: str, workflow: Workflow) -> list[str]:
    """Do not use grep. It exits 1 when nothing matches, which ends the step. Put the parsing in scripts/, with a test."""
    return [
        f"{job}: {line}"
        for job, _, _, lines in scripts(workflow)
        for line in lines
        if re.search(r"(?:^|[|;(&]|\bif|!)\s*[ef]?grep\b", line)
    ]


def event_data_goes_through_env(_text: str, workflow: Workflow) -> list[str]:
    """Pass event data and inputs through `env:`. Text such as a title in `${{ }}` runs as shell code."""
    return [
        f"{job}: {value}"
        for job, _, step in steps(workflow)
        for value in re.findall(r"\$\{\{[^}]*\}\}", step.get("run", ""))
        if re.search(r"github\.(event\b|head_ref)|\binputs\.", value)
    ]


# rule -> an edit that breaks it, applied to a small good workflow.
GOOD = f"""
name: sample
on:
  push:
    branches: [main]
  pull_request:
permissions:
  contents: read
concurrency:
  group: x
jobs:
  one:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: astral-sh/setup-uv@{"a" * 40} # v1.2.3
        with:
          version: "{UV_VERSION}"
          enable-cache: true
          prune-cache: false
      - name: script
        run: |
          set -euo pipefail
          uv sync --locked
          uv run --locked pytest | tee out.txt
          # The file may be missing.
          rm out.txt || true
          uvx tool@1.2.3 check
"""
RULES: dict[Callable[[str, Workflow], list[str]], list[tuple[str, str]]] = {
    permissions_are_set: [("permissions:\n  contents: read\n", ""), ("contents: read", "contents: write")],
    jobs_have_a_timeout: [("    timeout-minutes: 5\n", "")],
    push_is_limited: [("    branches: [main]\n", ""), ("branches: [main]", "branches: ['**']")],
    pull_request_runs_are_cancelled: [("concurrency:\n  group: x\n", "")],
    can_be_started_by_hand: [("  push:\n    branches: [main]\n  pull_request:\n", "  schedule: []\n")],
    uv_is_pinned: [(f'          version: "{UV_VERSION}"\n', ""), (UV_VERSION, "0.11.0")],
    uv_cache_keeps_wheels: [("          prune-cache: false\n", "")],
    uv_commands_use_the_lock: [("uv sync --locked", "uv sync"), ("uv run --locked", "uv run")],
    uvx_tools_are_pinned: [("uvx tool@1.2.3", "uvx tool")],
    actions_are_pinned: [("a" * 40, "v1"), (" # v1.2.3", "")],
    pipes_keep_the_exit_code: [("set -euo pipefail\n", "set -eu\n")],
    failures_are_not_ignored: [("          # The file may be missing.\n", "")],
    scripts_do_not_parse_with_grep: [("rm out.txt || true", "N=$(cat out.txt | grep -c x)")],
    event_data_goes_through_env: [("tool@1.2.3 check", "tool@1.2.3 ${{ github.event.pull_request.title }}")],
}


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.__name__)
def test_every_workflow_follows_the_rule(rule: Callable[[str, Workflow], list[str]]) -> None:
    found = []
    for path in FILES:
        found += [f"{path.name}: {problem}" for problem in rule(path.read_text(encoding="utf-8"), load(path.name))]
    assert not found, f"{rule.__doc__}\n" + "\n".join(found)


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.__name__)
def test_each_rule_reports_a_planted_violation(rule: Callable[[str, Workflow], list[str]]) -> None:
    assert rule(GOOD, yaml.safe_load(GOOD)) == []
    for old, new in RULES[rule]:
        assert GOOD.count(old) >= 1, old
        bad = GOOD.replace(old, new)
        assert rule(bad, yaml.safe_load(bad)), f"{rule.__name__} misses {new!r}"


def test_the_workflows_are_found() -> None:
    assert {"tests.yml", "lint.yml", "release.yml"} <= {path.name for path in FILES}


# --- the check commands are the same everywhere -------------------------------


@cache
def load(name: str) -> Workflow:
    """A parsed workflow. PyYAML is slow, so each file is read once."""
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def checks(lines: list[str]) -> set[str]:
    """The ruff, mypy and uv lock commands, without the options that only CI needs."""
    found = {line for line in lines if re.match(r"uv (run|lock)\b.*(ruff|mypy|--check)\b", line)}
    return {re.sub(r" --(locked|no-dev)\b", "", line) for line in found}


def test_check_commands_are_the_same_in_ci_release_and_contributing() -> None:
    """lint.yml, the `checks` job of release.yml, CONTRIBUTING.md and RELEASING.md name one set of checks."""
    lint = checks([line for _, _, _, lines in scripts(load("lint.yml")) for line in lines])
    assert {
        tool for line in lint for tool in ("ruff check", "ruff format --check", "mypy", "lock") if tool in line
    } == {
        "ruff check",
        "ruff format --check",
        "mypy",
        "lock",
    }
    release = checks([line for job, _, _, lines in scripts(load("release.yml")) if job == "checks" for line in lines])
    contributing = checks(commands((ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")))
    assert release == lint, "Run the same checks in lint.yml and in the `checks` job of release.yml."
    assert contributing == lint, "List the checks of lint.yml in CONTRIBUTING.md, under 'Check your change'."
    releasing = (ROOT / "RELEASING.md").read_text(encoding="utf-8")
    for tool in ("ruff check", "ruff format --check", "mypy", "uv lock --check"):
        assert f"`{tool}`" in releasing, f"Name `{tool}` in the list of release checks in RELEASING.md."


def test_the_release_guide_lists_the_jobs_of_the_workflow() -> None:
    releasing = (ROOT / "RELEASING.md").read_text(encoding="utf-8")
    listed = re.findall(r"^\d+\. `([a-z-]+)` ", releasing.partition("## Steps")[0], re.MULTILINE)
    assert listed == list(load("release.yml")["jobs"]), "List each job of release.yml in RELEASING.md, in order."


def test_ci_runs_the_whole_suite() -> None:
    """No pytest command in CI leaves out a test: no path, no -k, no -m, no --ignore, no --deselect."""
    allowed = {"-q", "-n", "auto", "--no-cov", "--collect-only", "--reverse-order", "$PYTEST_OPTIONS"}
    calls = {
        f"{path.name}: {line}": re.split(r"\s(?:\d?>|\|)", line.partition(" pytest ")[2])[0].split()
        for path in FILES
        for _, _, _, lines in scripts(load(path.name))
        for line in lines
        if re.search(r"\buv run( --\S+)* pytest\b", line)
    }
    matrix = load("tests.yml")["jobs"]["test-matrix"]["strategy"]["matrix"]
    calls["tests.yml: pytest-options"] = " ".join(row.get("pytest-options", "") for row in matrix["include"]).split()
    pytest_settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"][
        "ini_options"
    ]
    assert pytest_settings["testpaths"] == ["tests"]
    calls["pyproject.toml: addopts"] = [o for o in pytest_settings["addopts"].split() if not o.startswith("--cov")]
    assert len(calls) >= 5
    bad = {call: extra for call, options in calls.items() if (extra := set(options) - allowed)}
    assert not bad, f"{test_ci_runs_the_whole_suite.__doc__}\n{bad}"


# --- required checks ----------------------------------------------------------


def check_names(workflow: Workflow) -> set[str]:
    """The names GitHub reports for the jobs: a matrix job gets its values in brackets."""
    names = set()
    for key, job in workflow["jobs"].items():
        matrix = copy.copy(job.get("strategy", {}).get("matrix", {}))
        include = matrix.pop("include", [])
        matrix.pop("exclude", None)
        rows = [list(row) for row in product(*matrix.values())] if matrix else [list(i.values()) for i in include]
        names |= {f"{job.get('name', key)} ({', '.join(map(str, row))})" for row in rows} or {job.get("name", key)}
    return names


def test_every_required_check_is_the_name_of_a_pull_request_job() -> None:
    """Branch protection waits forever for a check that no job reports. A matrix job reports one name per cell."""
    policy = (ROOT / ".github" / "workflows" / "dependabot-policy.yml").read_text(encoding="utf-8")
    required = set(re.findall(r'--required-check "([^"]+)"', policy))
    reported: set[str] = set()
    for path in FILES:
        workflow = load(path.name)
        if "pull_request" in triggers(workflow):
            reported |= check_names(workflow)
    assert {"test", "lint", "actionlint", "lockfile"} <= required
    assert required <= reported, (
        f"No pull request job reports {sorted(required - reported)}. "
        f"Keep the job name, or change it in branch protection and in both dependabot workflows."
    )


def test_every_python_matrix_runs_the_floor_and_the_ceiling() -> None:
    """A Python matrix that misses the oldest or newest supported version hides a break there."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    supported = [c.rpartition(" ")[2] for c in project["classifiers"] if re.search(r":: 3\.\d+$", c)]
    supported.sort(key=lambda version: int(version.partition(".")[2]))
    matrices = {
        f"{path.name}: {name}": job["strategy"]["matrix"]["python-version"]
        for path in FILES
        for name, job in load(path.name)["jobs"].items()
        if "python-version" in job.get("strategy", {}).get("matrix", {})
    }
    assert matrices
    wrong = {job: v for job, v in matrices.items() if not {supported[0], supported[-1]} <= set(v) <= set(supported)}
    assert not wrong, f"Use Python {supported[0]} and {supported[-1]}, and only versions of the classifiers: {wrong}"


def test_a_matrix_job_does_not_report_its_bare_name() -> None:
    workflow = {"jobs": {"test": {"strategy": {"matrix": {"os": ["a", "b"]}}}, "lint": {}}}
    assert check_names(workflow) == {"test (a)", "test (b)", "lint"}
