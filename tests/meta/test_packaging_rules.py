"""Rules for the dependencies, uv.lock, the packaged README, and the scripts that nothing else runs."""

from __future__ import annotations

import ast
import copy
import html.parser
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from packaging.markers import Marker
from packaging.utils import parse_wheel_filename

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "aa_auto_sdr"
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
LOCK = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))


def script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


floors = script("check_dependency_floors")
pins = script("check_action_pins")
health = script("check_repository_health")
metrics = script("report_test_metrics")


# --- uv.lock ------------------------------------------------------------------

# What the uv of UV_VERSION in test_workflow_rules.py writes.
LOCK_FORMAT = (1, 5)


def test_the_lock_has_the_format_of_the_pinned_uv() -> None:
    """An older local uv rewrites uv.lock in an older format, and the Dependabot review then refuses every update."""
    assert (LOCK["version"], LOCK["revision"]) == LOCK_FORMAT, (
        "Write the lock with the uv that CI pins: uvx uv@0.13.6 lock. "
        "When the pin moves to a uv with a newer format, change LOCK_FORMAT with it."
    )


# package -> why it may be built from source. Empty: every package has a wheel for every supported Python.
SOURCE_BUILDS: dict[str, str] = {}


def without_a_wheel(lock: dict[str, Any], pythons: list[str]) -> set[str]:
    """`name version on Python X` for each locked package that pip or uv must compile."""
    found = set()
    for package in lock["package"]:
        if "registry" not in package["source"]:
            continue
        tags = [tag for w in package.get("wheels", []) for tag in parse_wheel_filename(w["url"].rpartition("/")[2])[3]]
        for python in pythons:
            environment = {"python_version": python, "python_full_version": f"{python}.0"}
            systems = [environment | {"sys_platform": name} for name in ("linux", "darwin", "win32")]
            markers = [Marker(text) for text in package.get("resolution-markers", [])]
            if markers and not any(marker.evaluate(system) for marker in markers for system in systems):
                continue
            minor = int(python.partition(".")[2])
            if not any(
                tag.interpreter in {"py3", f"cp3{minor}"}
                or (tag.abi == "abi3" and tag.interpreter.startswith("cp3") and int(tag.interpreter[3:]) <= minor)
                for tag in tags
            ):
                found.add(f"{package['name']} {package['version']} on Python {python}")
    return found


def test_every_locked_package_has_a_wheel_for_every_python() -> None:
    """A package without a wheel is compiled in each CI job, and by each user, which can take minutes or fail."""
    if "resolution-mode" in LOCK.get("options", {}):
        return  # min-versions.yml rewrote uv.lock with the floors, which need not support the newest Python
    classifiers = PYPROJECT["project"]["classifiers"]
    pythons = [c.rpartition(" ")[2] for c in classifiers if re.search(r":: 3\.\d+$", c)]
    assert len(pythons) >= 5
    found = {text for text in without_a_wheel(LOCK, pythons) if text.split()[0] not in SOURCE_BUILDS}
    assert not found, (
        f"{sorted(found)}: take a newer version with `uvx uv@0.13.6 lock --upgrade-package NAME`, "
        f"or add it to SOURCE_BUILDS with the reason."
    )
    # The planted fault: no locked package has a wheel for a Python that does not exist, unless it is pure Python.
    assert without_a_wheel({"package": [p for p in LOCK["package"] if p["name"] == "numpy"]}, ["3.99"])


# --- dependencies -------------------------------------------------------------

# Imported, but declared only by another dependency, which must keep it.
BROUGHT_BY = {"httpx": "notion-client"}
# Declared, but not imported by src/.
NOT_IMPORTED = {"argcomplete": "the `completion` extra stays so that `pip install aa-auto-sdr[completion]` works"}


def imported_packages(sources: list[str]) -> set[str]:
    """The distributions that the code imports."""
    modules = set()
    for source in sources:
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                modules |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                modules.add(node.module.split(".")[0])
    modules -= set(sys.stdlib_module_names) | {"aa_auto_sdr", "_typeshed"}
    owners = importlib.metadata.packages_distributions()
    return {floors.normalize(owner) for module in modules for owner in owners.get(module, [module])}


def test_the_declared_dependencies_are_the_imported_ones() -> None:
    """Declare what src/ imports, and import what is declared. A package that only a dependency brings can go away."""
    declared = set(floors.floors(PYPROJECT["project"]))
    imported = imported_packages([path.read_text(encoding="utf-8") for path in SRC.rglob("*.py")])
    assert {"pandas", "aanalytics2"} <= imported
    assert imported_packages(["import numpy\nimport os\nfrom . import x"]) == {"numpy"}
    needs = {p["name"]: {d["name"] for d in p.get("dependencies", [])} for p in LOCK["package"]}
    assert all(name in needs[owner] for name, owner in BROUGHT_BY.items())
    assert imported - declared == set(BROUGHT_BY), f"imported, but not declared: {sorted(imported - declared)}"
    unused = declared - imported
    assert unused == set(NOT_IMPORTED), f"declared, but not imported: {sorted(unused)}. Remove it, or give a reason."


def test_users_get_no_development_tool() -> None:
    assert floors.development_tools(PYPROJECT, LOCK) == []
    planted = copy.deepcopy(LOCK)
    next(p for p in planted["package"] if p["name"] == "requests")["dependencies"].append({"name": "pytest"})
    assert floors.development_tools(PYPROJECT, planted) == [
        "pytest is a development tool, but a runtime dependency installs it"
    ]


def test_the_dependabot_review_reads_the_real_lock() -> None:
    """The script that merges with no person must work on uv.lock as it is, and know every package that users get."""
    review = script("dependabot_review")
    policy = review.Policy("aa-auto-sdr", frozenset({"ruff"}), frozenset())
    packages = review._packages(LOCK)
    assert floors.runtime_closure(LOCK) <= review._protected_packages(review._root(packages, policy), packages)

    ruff = next(package for package in LOCK["package"] if package["name"] == "ruff")
    major, minor, patch = ruff["version"].split(".")
    newer = json.loads(json.dumps(ruff).replace(ruff["version"], f"{major}.{minor}.{int(patch) + 1}"))

    def review_ruff_update(lock: dict[str, Any]) -> bool:
        after = {**lock, "package": [newer if package["name"] == "ruff" else package for package in lock["package"]]}
        return review.review_locks(lock, after, policy)[0]

    assert review_ruff_update(LOCK)
    # The same update needs a person when a runtime package can bring the tool, directly or with an extra.
    for path in ({"dependencies": [{"name": "ruff"}]}, {"optional-dependencies": {"extra": [{"name": "ruff"}]}}):
        packages = [package | path if package["name"] == "idna" else package for package in LOCK["package"]]
        assert not review_ruff_update({**LOCK, "package": packages}), path


# --- the packaged README --------------------------------------------------------


def image_faults(readme: str) -> list[str]:
    """PyPI limits the width of an image, so a fixed height stretches it. An image also needs an absolute URL and a text."""
    found: list[str] = []

    class Images(html.parser.HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag == "img":
                given = dict(attrs)
                if "height" in given or not given.get("alt") or not (given.get("src") or "").startswith("https://"):
                    found.append(str(given))

    Images().feed(readme)
    return found


def test_readme_images_render_on_pypi() -> None:
    assert image_faults('<img height="9" alt="a" src="https://x/y.png">')
    assert image_faults('<img alt="a" src="docs/y.png">')
    assert not image_faults((ROOT / "README.md").read_text(encoding="utf-8")), image_faults.__doc__


# --- scripts --------------------------------------------------------------------

_SAMPLE = ("--source-root", str(ROOT))
# The smallest input for each script. A script without an entry fails the test below.
SMALLEST_RUN: dict[str, tuple[str, ...]] = {
    "benchmarks/component_counts.py": (*_SAMPLE, "--case", "stats-small"),
    "benchmarks/json_write.py": ("--components", "5", "--repeats", "1"),
    "benchmarks/performance_arc.py": (*_SAMPLE, "--workload", "resolution-exact", "--suites", "2"),
    "benchmarks/vrs_invocation_sharing.py": (*_SAMPLE, "--workload", "stats", "--suites", "1", "--latency-ms", "0"),
    "scripts/check_action_pins.py": ("nothing-pinned.yml",),
    "scripts/check_dependency_floors.py": ("--help",),
    "scripts/check_distribution_readme_links.py": ("--help",),
    "scripts/check_repository_health.py": ("--help",),
    "scripts/check_version_sync.py": (),
    "scripts/dependabot_review.py": ("--help",),
    "scripts/extract_release_notes.py": ("--help",),
    "scripts/import_every_module.py": (),
    "scripts/make_showcase.py": ("--check",),
    "scripts/prune_actions_cache.py": ("--help",),
    "scripts/report_test_metrics.py": ("--help",),
}
# tests/test_sample_outputs.py runs these in full.
RUN_ELSEWHERE = {"scripts/build_sample_outputs.py": "tests/test_sample_outputs.py"}
EXIT_CODES = {"scripts/check_action_pins.py": 1}


def _is_program(path: Path) -> bool:
    return "__main__" in path.read_text(encoding="utf-8")


def test_every_script_still_runs(tmp_path: Path) -> None:
    """Nothing imports a benchmark or a script, so a change in src/ can break one with no test that fails."""
    # Files that Git ignores are somebody's own.
    listing = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "scripts/*.py", "benchmarks/*.py"]
    found = subprocess.run(listing, cwd=ROOT, capture_output=True, encoding="utf-8", check=True).stdout.splitlines()
    programs = {name for name in found if (ROOT / name).exists() and _is_program(ROOT / name)}
    assert programs == SMALLEST_RUN.keys() | RUN_ELSEWHERE.keys(), "Add the script to SMALLEST_RUN, or remove it there."
    for name, runner in RUN_ELSEWHERE.items():
        assert Path(name).name in (ROOT / runner).read_text(encoding="utf-8")
    # A working folder of its own, with the files that check_version_sync.py reads there.
    (tmp_path / "src/aa_auto_sdr/core").mkdir(parents=True)
    for name in ("pyproject.toml", "CHANGELOG.md", "src/aa_auto_sdr/core/version.py"):
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "nothing-pinned.yml").write_text("on: push\n", encoding="utf-8")
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    # The benchmarks run on Linux and macOS only.
    runs = {n: a for n, a in SMALLEST_RUN.items() if os.name != "nt" or not n.startswith("benchmarks/")}
    children = {
        name: subprocess.Popen(
            [sys.executable, str(ROOT / name), *arguments],
            cwd=tmp_path,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        for name, arguments in runs.items()
    }
    failed = []
    for name, child in children.items():
        output, _ = child.communicate(timeout=300)
        if child.returncode != EXIT_CODES.get(name, 0) or not output.strip() or "Traceback" in output:
            failed.append(f"{name} ended with {child.returncode}:\n{output[-1500:]}")
    assert not failed, "\n".join(failed)


def test_the_weekly_job_runs_every_benchmark_in_full() -> None:
    weekly = (ROOT / ".github/workflows/scheduled-checks.yml").read_text(encoding="utf-8")
    missing = [name for name in SMALLEST_RUN if name.startswith("benchmarks/") and f"python {name} " not in weekly]
    assert not missing, f"Add a run with a small input to scheduled-checks.yml: {missing}"


SHA, TAG_OBJECT = "a" * 40, "b" * 40


@pytest.mark.parametrize(
    ("sha", "version", "right"),
    [
        (SHA, "v1.2.3", True),
        (SHA, "v1", True),  # a major tag moves, so any v1.x.y counts
        (TAG_OBJECT, "v1.2.3", False),
        (SHA, "v2.0.0", False),
        ("c" * 40, "v1.2.3", False),
    ],
)
def test_an_action_pin_is_the_commit_of_its_version(tmp_path: Path, sha: str, version: str, right: bool) -> None:
    refs = {"refs/tags/v1.2.3": TAG_OBJECT, "refs/tags/v1.2.3^{}": SHA, "refs/tags/v2.0.0": "d" * 40}
    workflow = tmp_path / "w.yml"
    workflow.write_text(f"    - uses: owner/name/sub@{sha} # {version}\n", encoding="utf-8")
    assert pins.main([str(workflow)], refs_of=lambda _repository: refs) == (0 if right else 1)


def test_the_floor_check_reports_a_skipped_floor() -> None:
    project = {"project": {"dependencies": ["Some_Lib>=1.2.0,<4", "bare"]}, "dependency-groups": {}}

    def lock(version: str) -> dict[str, Any]:
        names = {"aa-auto-sdr": "0", "some-lib": version, "bare": "1"}
        return {"package": [{"name": n, "version": v} for n, v in names.items()]}

    assert floors.problems(project, lock("1.2")) == ["bare has no >= floor in pyproject.toml"]
    assert "uv resolves 1.2.1" in floors.problems(project, lock("1.2.1"))[0]
    assert "uv resolves 1.2.0.post1" in floors.problems(project, lock("1.2.0.post1"))[0]


def _github(
    conclusions: list[str], required: list[str], *, parents: int = 1, rules: tuple[str, ...] = (), cache: float = 1e9
) -> Any:
    def api(endpoint: str) -> Any:
        if endpoint.endswith("/commits/main"):
            return {"parents": [{}] * parents}
        if endpoint.endswith("/environments/pypi"):
            return {"protection_rules": [{"type": rule} for rule in ("branch_policy", *rules)]}
        if endpoint.endswith("/cache/usage"):
            return {"active_caches_size_in_bytes": cache}
        if endpoint.endswith("/branches/main"):
            return {"protection": {"required_status_checks": {"contexts": required}}}
        if "/runs?" in endpoint:
            return {"workflow_runs": [{"conclusion": c, "html_url": "https://run"} for c in conclusions]}
        return {"workflows": [{"id": 1, "name": "w", "path": ".github/workflows/w.yml", "state": "active"}]}

    return api


def test_the_health_check_reports_a_red_workflow_and_a_changed_required_check(
    capsys: pytest.CaptureFixture[str],
) -> None:
    named = re.findall(r'--required-check "([^"]+)"', health.POLICY.read_text(encoding="utf-8"))
    assert health.main(["--repo", "o/r"], _github(["cancelled", "success", "failure"], named)) == 0
    assert health.main(["--repo", "o/r"], _github(["skipped", "failure"], named)) == 1
    assert "the last run of w on main ended as failure" in capsys.readouterr().err
    assert health.main(["--repo", "o/r"], _github(["success"], [*named[1:], "renamed"])) == 1
    error = capsys.readouterr().err
    assert f"does not require '{named[0]}'" in error
    assert "do not name the check 'renamed'" in error


def test_the_health_check_reports_release_docs_that_do_not_fit_the_repository(
    capsys: pytest.CaptureFixture[str],
) -> None:
    named = re.findall(r'--required-check "([^"]+)"', health.POLICY.read_text(encoding="utf-8"))
    for change, problem in (
        ({"parents": 2}, "main has a merge commit: True"),
        ({"rules": ("required_reviewers",)}, "only while the pypi environment has none"),
        ({"cache": 9.5e9}, "the Actions cache holds 9.5 GB"),
    ):
        assert health.main(["--repo", "o/r"], _github(["success"], named, **change)) == 1
        assert problem in capsys.readouterr().err
    settings = _github([], [])
    assert not health.release_settings("o/r", settings, {"a.md": "gh pr merge <PR> --squash, no required\nreviewer"})
    assert len(health.release_settings("o/r", settings, {"a.md": "Merge it, and approve the upload."})) == 2


def test_the_metrics_script_reads_pytest_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run, collected, summary, values = (tmp_path / name for name in ("run", "collected", "summary", "values"))
    arguments = [str(run), str(collected), "--summary", str(summary), "--metrics", str(values)]
    run.write_text("a.py   10  1  90%   7\nTOTAL  9200  12  99%\n", encoding="utf-8")
    collected.write_text("4776 tests collected in 0.74s\n", encoding="utf-8")
    assert metrics.main(arguments) == 0
    assert values.read_text(encoding="utf-8") == "coverage=99\ntests=4776\n"
    assert "**99%**" in summary.read_text(encoding="utf-8")

    values.unlink()
    run.write_text("no table here\n", encoding="utf-8")
    assert metrics.main(arguments) == 0
    assert "::warning::" in capsys.readouterr().out
    assert not values.exists()
