"""Guard the Dependabot config and workflows against version 1 of the standard.

The project has no YAML dependency, so these tests read the files as text.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
CONFIG = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
WORKFLOWS = ROOT / ".github" / "workflows"
POLICY = (WORKFLOWS / "dependabot-policy.yml").read_text(encoding="utf-8")
AUTO_MERGE = (WORKFLOWS / "dependabot-auto-merge.yml").read_text(encoding="utf-8")
TRUSTED = ["ruff", "pytest", "pytest-cov", "pytest-xdist"]


def block(ecosystem: str) -> str:
    parts = re.split(r"^  - package-ecosystem: ", CONFIG, flags=re.MULTILINE)
    return next(p for p in parts if p.startswith(ecosystem))


def test_uv_schedule_cooldown_and_prefix() -> None:
    uv = block("uv")
    assert "day: monday" in uv
    assert re.search(r"cooldown:\n\s+default-days: 4\n", uv)
    assert "prefix: build" in uv


def test_actions_schedule_cooldown_and_prefix() -> None:
    actions = block("github-actions")
    assert "day: wednesday" in actions
    assert re.search(r"cooldown:\n\s+default-days: 7\n", actions)
    assert "prefix: ci" in actions
    assert "actions-minor-and-patch:" in actions


def test_uv_groups_in_order_with_exact_trusted_names() -> None:
    uv = block("uv")
    assert uv.index("dev-minor-and-patch:") < uv.index("runtime-minor-and-patch:")
    dev = uv[uv.index("dev-minor-and-patch:") : uv.index("runtime-minor-and-patch:")]
    names = re.findall(r"^\s+- (\S+)$", dev.split("update-types:")[0], flags=re.MULTILINE)
    assert names == TRUSTED


def test_trusted_names_match_in_both_workflows() -> None:
    for text in (POLICY, AUTO_MERGE):
        assert re.findall(r'--trusted "([^"]+)"', text) == TRUSTED
        assert '--package "aa-auto-sdr"' in text


def test_policy_workflow_never_runs_pull_request_code() -> None:
    assert "ref: ${{ github.event.pull_request.base.sha }}" in POLICY
    assert "persist-credentials: false" in POLICY
    assert "version: 0.13.6" in POLICY


def test_auto_merge_filters_the_branch_and_sets_job_concurrency() -> None:
    assert 'branches: ["dependabot/uv/**"]' in AUTO_MERGE
    assert "startsWith(github.event.workflow_run.head_branch, 'dependabot/uv/')" in AUTO_MERGE
    top = AUTO_MERGE.split("\njobs:")[0]
    assert "concurrency:" not in top
    assert re.search(r"review-and-merge:\n(?:\s+#.*\n)*\s+concurrency:", AUTO_MERGE)
    assert "cancel-in-progress: false" in AUTO_MERGE
    assert "ref: main" in AUTO_MERGE
    assert "version: 0.13.6" in AUTO_MERGE


def test_auto_merge_never_approves_or_enables_auto_merge() -> None:
    for text in (POLICY, AUTO_MERGE):
        assert "--approve" not in text
        assert "pr review" not in text
        assert "--auto" not in text


def test_every_required_workflow_is_listed_for_the_auto_merge_trigger() -> None:
    listed = re.search(r"workflows: \[(.*)\]", AUTO_MERGE)
    assert listed
    names = {n.strip() for n in listed.group(1).split(",")}
    for workflow in (
        "dependabot-policy",
        "tests",
        "lint",
        "version-sync",
        "release-gate",
        "dependency-review",
        "codeql",
    ):
        assert workflow in names
        assert f"name: {workflow}\n" in (WORKFLOWS / f"{workflow}.yml").read_text(encoding="utf-8")
    required = re.findall(r'--required-check "([^"]+)"', AUTO_MERGE)
    assert required == re.findall(r'--required-check "([^"]+)"', POLICY)
    assert "dependabot-policy" in required
    assert "dependency-review" in required


def test_caches_are_off_and_only_auto_merge_applies() -> None:
    for text in (POLICY, AUTO_MERGE):
        assert "enable-cache: false" in text
    assert "--apply" in AUTO_MERGE
    assert "--apply" not in POLICY
    assert "\n  pull_request:" not in AUTO_MERGE
    assert "persist-credentials: false" in AUTO_MERGE
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in AUTO_MERGE
    assert "github.event.workflow_run.conclusion == 'success'" in AUTO_MERGE


def test_every_setup_uv_step_pins_the_uv_version() -> None:
    """The standard asks every workflow to pin the uv that setup-uv installs."""
    found = 0
    for path in sorted(WORKFLOWS.glob("*.yml")):
        steps = re.split(r"^\s*- (?=uses:|name:)", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
        for step in steps:
            if re.search(r"^\s*(?:- )?uses: astral-sh/setup-uv@", step, re.MULTILINE):
                found += 1
                assert re.search(r'^\s+version: "?0\.13\.6"?$', step, re.MULTILINE), path.name
    assert found
