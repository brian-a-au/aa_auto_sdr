"""Compare the lowest versions that pyproject.toml allows with the ones uv resolves.

Run it after `uv lock` or `uv sync` with `--resolution lowest-direct`, which
rewrites uv.lock. uv skips a floor that is yanked or not on PyPI and takes the
next release, so the suite then tests a version that pyproject.toml does not
name. The script also fails when the floors bring a development tool, such as
pytest, into the packages that users install.

Exits 0 when both hold, 1 otherwise.

Usage: check_dependency_floors.py [--project DIR]"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

PACKAGE = "aa-auto-sdr"
# In a dependency group, and also a library that a runtime dependency needs.
SHARED_LIBRARIES = {"markdown-it-py": "aanalytics2 needs rich, which needs it"}


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def release(version: str) -> tuple[int, ...]:
    """The numbers of a version without trailing zeros, so 3.1 equals 3.1.0. A post release differs."""
    numbers = [int(part) for part in re.findall(r"\d+", version)]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def floors(project: dict[str, Any]) -> dict[str, str | None]:
    """The `>=` version of every runtime dependency and optional extra, None where there is no floor."""
    requirements = list(project["dependencies"])
    for extra in project.get("optional-dependencies", {}).values():
        requirements += extra
    found: dict[str, str | None] = {}
    for requirement in requirements:
        name = re.match(r"[\w.-]+", requirement)
        assert name, requirement
        floor = re.search(r">=\s*([\w.]+)", requirement)
        found[normalize(name.group())] = floor.group(1) if floor else None
    return found


def runtime_closure(lock: dict[str, Any]) -> set[str]:
    """Every package that users can get: runtime dependencies and extras, and all that these need."""
    packages: dict[str, list[dict[str, Any]]] = {}
    for package in lock["package"]:
        packages.setdefault(package["name"], []).append(package)

    def needs(package: dict[str, Any]) -> list[str]:
        members = list(package.get("dependencies", []))
        for extra in package.get("optional-dependencies", {}).values():
            members += extra
        return [member["name"] for member in members]

    pending, seen = needs(packages[PACKAGE][0]), set()
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending += [other for package in packages[name] for other in needs(package)]
    return seen


def problems(pyproject: dict[str, Any], lock: dict[str, Any]) -> list[str]:
    declared = floors(pyproject["project"])
    found = []
    for name, floor in declared.items():
        resolved = [package["version"] for package in lock["package"] if package["name"] == name]
        if floor is None:
            found.append(f"{name} has no >= floor in pyproject.toml")
        elif release(floor) not in {release(version) for version in resolved}:
            found.append(
                f"{name}>={floor}: uv resolves {', '.join(resolved) or 'nothing'}. "
                f"The floor is yanked or not on PyPI; raise it to a version that exists."
            )
    return found + development_tools(pyproject, lock)


def development_tools(pyproject: dict[str, Any], lock: dict[str, Any]) -> list[str]:
    """Development dependencies that a runtime dependency brings to users."""
    groups = pyproject["dependency-groups"].values()
    tools = {normalize(re.split(r"[^\w.-]", item)[0]) for group in groups for item in group if isinstance(item, str)}
    leaked = (tools - floors(pyproject["project"]).keys() - SHARED_LIBRARIES.keys()) & runtime_closure(lock)
    return [f"{name} is a development tool, but a runtime dependency installs it" for name in sorted(leaked)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", type=Path, default=Path())
    folder = parser.parse_args(argv).project
    pyproject, lock = (
        tomllib.loads((folder / name).read_text(encoding="utf-8")) for name in ("pyproject.toml", "uv.lock")
    )
    found = problems(pyproject, lock)
    for problem in found:
        print(f"error: {problem}", file=sys.stderr)
    if not found:
        print(f"{len(floors(pyproject['project']))} floors resolve to the version that pyproject.toml names")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
