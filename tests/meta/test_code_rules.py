"""Run every rule of `_code_rules.py` on src/, and check that each rule finds its own bad snippets."""

from __future__ import annotations

import functools

import pytest

from tests.meta._code_rules import DERIVED_OPTIONS, HOMES, OPTIONS, RULES, SRC, VALUE_OPTIONS, Module

# (rule, file::function) -> why the rule does not hold there. An entry that is no longer needed fails the test.
EXEMPT: dict[tuple[str, str], str] = {
    ("snapshot_folder_has_one_reader", "cli/commands/watch.py::_usable_history"): (
        "tells an absent folder from one it may not read, and keeps only files with a time in the name"
    ),
    ("text_names_no_release", "snapshot/comparator.py::compare"): "tells how a file of an older release is read",
}


@functools.cache
def _modules() -> list[Module]:
    return [Module(p.relative_to(SRC).as_posix(), p.read_text(encoding="utf-8")) for p in sorted(SRC.rglob("*.py"))]


@pytest.mark.parametrize("name", RULES)
def test_source_follows_the_rule(name: str) -> None:
    rule = RULES[name]
    found = [
        (module.where(node), f"src/aa_auto_sdr/{module.path}:{node.lineno}")
        for module in _modules()
        for node in rule.check(module)
    ]
    unexplained = [line for where, line in found if (name, where) not in EXEMPT]
    assert not unexplained, f"{name}: {rule.fix}\n" + "\n".join(unexplained)
    unused = {where for rule_name, where in EXEMPT if rule_name == name} - {where for where, _ in found}
    assert not unused, f"remove these entries from EXEMPT, the rule {name} holds there now: {sorted(unused)}"


@pytest.mark.parametrize("name", RULES)
def test_rule_reports_its_bad_snippets_only(name: str) -> None:
    rule = RULES[name]
    for snippet in rule.bad:
        assert list(rule.check(Module(rule.at, snippet))), f"{name} does not report:\n{snippet}"
    assert not list(rule.check(Module(rule.at, rule.good))), f"{name} reports good code:\n{rule.good}"


def test_the_rules_look_at_the_real_code() -> None:
    paths = {module.path for module in _modules()}
    assert len(paths) > 100
    assert set(HOMES.values()) <= paths
    assert {"profile_add", "list_metrics", "limit"} <= VALUE_OPTIONS
    assert not VALUE_OPTIONS & {"quiet", "batch", "workers"}
    assert not set(DERIVED_OPTIONS) & set(OPTIONS), "a derived name is a real option now; remove it"
    assert {rule_name for rule_name, _ in EXEMPT} <= set(RULES)
