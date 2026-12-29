"""Check what only GitHub knows: red workflows on main, the required checks and the release settings.

- The last finished run on main of every workflow passed. A workflow that no
  pull request waits for can fail for weeks before somebody sees it.
- Branch protection requires exactly the checks that the two dependabot
  workflows name with --required-check. tests/meta/test_workflow_rules.py
  checks that a job reports each of these names.
- The release documents name the merge method that main really has, and say
  whether a person must approve an upload to PyPI.
- The Actions cache is well below the 10 GB at which GitHub deletes entries
  that main still uses.

Uses only the standard library and `gh`. Exits 0 when all hold, 1 otherwise.

Usage: check_repository_health.py --repo OWNER/NAME"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / ".github" / "workflows" / "dependabot-policy.yml"
RELEASE_DOCS = ("RELEASING.md", "CLAUDE.md")
# A run ends as cancelled when a newer one replaces it, and as skipped when its `if:` is false.
_NO_RESULT = {"cancelled", "skipped", "neutral", None}


CACHE_LIMIT_GB = 8


def gh_api(endpoint: str) -> Any:
    result = subprocess.run(
        ["gh", "api", endpoint], capture_output=True, text=True, encoding="utf-8", check=True, timeout=60
    )
    return json.loads(result.stdout)


def red_workflows(repo: str, api: Callable[[str], Any]) -> list[str]:
    """Workflows of this repository whose last finished run on main failed, except the one that runs this script."""
    found = []
    for workflow in api(f"repos/{repo}/actions/workflows?per_page=100")["workflows"]:
        if not workflow["path"].startswith(".github/workflows/") or workflow["state"] != "active":
            continue
        endpoint = f"repos/{repo}/actions/workflows/{workflow['id']}/runs?branch=main&status=completed&per_page=20"
        runs = [r for r in api(endpoint)["workflow_runs"] if r["conclusion"] not in _NO_RESULT]
        if runs and runs[0]["conclusion"] != "success" and workflow["path"] != ".github/workflows/scheduled-checks.yml":
            found.append(
                f"the last run of {workflow['name']} on main ended as {runs[0]['conclusion']}: {runs[0]['html_url']}"
            )
    return found


def required_checks(repo: str, api: Callable[[str], Any], policy: str) -> list[str]:
    named = set(re.findall(r'--required-check "([^"]+)"', policy))
    protection = api(f"repos/{repo}/branches/main")["protection"]
    required = set((protection.get("required_status_checks") or {}).get("contexts", []))
    found = [f"branch protection does not require '{name}'" for name in sorted(named - required)]
    return found + [f"the dependabot workflows do not name the check '{name}'" for name in sorted(required - named)]


def release_settings(repo: str, api: Callable[[str], Any], docs: dict[str, str]) -> list[str]:
    """What the release documents say that the repository does not do."""
    found = []
    merged = len(api(f"repos/{repo}/commits/main")["parents"]) > 1
    rules = api(f"repos/{repo}/environments/pypi")["protection_rules"]
    reviewed = any(rule["type"] == "required_reviewers" for rule in rules)
    for name, text in docs.items():
        methods = set(re.findall(r"gh pr merge [^\n`]*--(merge|squash|rebase)\b", text))
        if not methods or ("merge" in methods) != merged:
            found.append(f"{name} says to merge with {sorted(methods)}, but main has a merge commit: {merged}")
        if ("no required reviewer" in " ".join(text.split())) == reviewed:
            found.append(f"{name} must say 'no required reviewer' only while the pypi environment has none")
    return found


def full_cache(repo: str, api: Callable[[str], Any]) -> list[str]:
    size = api(f"repos/{repo}/actions/cache/usage")["active_caches_size_in_bytes"] / 1e9
    fix = "see scripts/prune_actions_cache.py"
    return [f"the Actions cache holds {size:.1f} GB of 10 GB; {fix}"] if size > CACHE_LIMIT_GB else []


def main(argv: list[str] | None = None, api: Callable[[str], Any] = gh_api) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    repo = parser.parse_args(argv).repo
    docs = {name: (ROOT / name).read_text(encoding="utf-8") for name in RELEASE_DOCS}
    found = red_workflows(repo, api) + required_checks(repo, api, POLICY.read_text(encoding="utf-8"))
    found += release_settings(repo, api, docs) + full_cache(repo, api)
    for problem in found:
        print(f"error: {problem}", file=sys.stderr)
    if not found:
        print("every workflow is green on main, and the settings match the documents")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
