"""Action x option matrix: no action may take an option and silently ignore it.

Each cell is found by running the tool. An option is refused (usage, config or
output exit code before the sign-in), applied (the run with it differs from the
run without it), or ignored. `IGNORED` in `_flags.py` lists the ignored cells of
today, so a new silent ignore fails, and so does an entry that is out of date."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import aa_auto_sdr
from aa_auto_sdr import __main__ as entry
from tests.contracts._flags import (
    COMPANIONS,
    FORMS,
    IGNORED,
    RSIDS,
    RUN_MODES,
    SAMPLES,
    Outcome,
    Stage,
    action_options,
    exclusive_with,
    forms_that_apply,
    options,
    parser,
    stage,  # noqa: F401  (fixture)
    takes_value,
)
from tests.contracts._harness import ACTIONS, RSID, RSID_2, parser_actions, ws  # noqa: F401  (fixture)

SRC = Path(aa_auto_sdr.__file__).parent
MODIFIERS = sorted(options().keys() - action_options())


def _state(stage: Stage, form: str, option: str, without: dict[tuple[str, ...], Outcome]) -> str:  # noqa: F811
    base, argv = stage.command(form, option)
    outcome = stage.run(argv)
    if outcome.refused:
        return "refused"
    if tuple(base) not in without:
        without[tuple(base)] = stage.run(base)
    return "ignored" if outcome.same_as(without[tuple(base)], option) else "applied"


def _ignored_together(stage: Stage, form: str, wanted: frozenset[str]) -> set[str]:  # noqa: F811
    """Those of `wanted` that one run with all of them shows to be ignored. Saves most of the runs."""
    done: set[str] = set()
    base = stage.command(form)[0]
    before = stage.run(base)
    rest = {o for o in wanted if {c for c in COMPANIONS.get(o, ()) if c.startswith("--")} <= wanted}
    while rest:
        batch: list[str] = []
        for option in sorted(rest - {RSIDS}) + sorted(rest & {RSIDS}):
            if not exclusive_with(option) & {*batch, *base}:
                batch.append(option)
        if not batch:
            break
        rest -= set(batch)
        argv = list(base)
        for option in batch:
            argv += [*([] if option == RSIDS else [option]), *(SAMPLES[option] if takes_value(option) else ())]
        if stage.run(argv).effect == before.effect:
            done |= set(batch)
    return done


def mismatches(stage: Stage, form: str, declared: frozenset[str]) -> list[str]:  # noqa: F811
    """The options whose state differs from the declared one, as messages."""
    without: dict[tuple[str, ...], Outcome] = {}
    seen = _ignored_together(stage, form, declared)
    found = []
    for option in MODIFIERS:
        state = "ignored" if option in seen else _state(stage, form, option, without)
        if state == "ignored" and option not in declared:
            found.append(f"{form} takes {option} and ignores it")
        elif state != "ignored" and option in declared:
            found.append(f"{form}: {option} is {state} now, so remove it from IGNORED")
    return found


def test_samples_and_tables_are_complete() -> None:
    values = {o for o in options() if takes_value(o)}
    assert values == SAMPLES.keys(), "give every option that takes a value one in SAMPLES, and remove old ones"
    assert FORMS.keys() == IGNORED.keys() == RUN_MODES.keys(), "a new action needs a row in IGNORED and in RUN_MODES"
    unknown = {o for row in IGNORED.values() for o in row} - options().keys()
    assert not unknown, f"IGNORED names options that the parser does not have: {sorted(unknown)}"


@pytest.mark.parametrize("part", range(4))
def test_no_action_ignores_an_option_silently(stage: Stage, part: int) -> None:  # noqa: F811
    found = [line for form in list(FORMS)[part::4] for line in mismatches(stage, form, IGNORED[form])]
    assert not found, (
        "An option that does nothing must exit 2, so that nobody relies on it. Refuse it in cli/main.py, "
        "or add it to the group of its users in tests/contracts/_flags.py:\n" + "\n".join(found)
    )


def test_the_matrix_reports_both_kinds_of_mismatch(stage: Stage) -> None:  # noqa: F811
    planted = IGNORED["list_metrics"] - {"--open"} | {"--limit"}
    assert mismatches(stage, "list_metrics", planted) == [
        "list_metrics: --limit is applied now, so remove it from IGNORED",
        "list_metrics takes --open and ignores it",
    ]


def test_every_item_of_a_list_counts(stage: Stage) -> None:  # noqa: F811
    """`a,b` is not the same as `a` or `b`. Spaces and the order make no difference."""
    lists = [o for o, a in options().items() if re.search(r"CSV|omma-separated", f"{a.metavar} {a.help}")]
    assert {"--ignore-fields", "--show-only"} <= set(lists)
    checked, found = 0, []
    for option in lists:
        first, second = SAMPLES[option][0].split(",")
        for form in forms_that_apply(option):
            values = (f"{first},{second}", f" {second} , {first}", first, second)
            both, turned, *single = (stage.run(stage.command(form, option, value)[1]) for value in values)
            if both.refused:
                continue
            checked += 1
            if not both.same_as(turned, option):
                found.append(f"{form} {option}: the order or a space changes the result")
            if any(both.same_as(one, option) for one in single):
                found.append(f"{form} {option} {first},{second}: one of the two does nothing")
    assert checked > len(lists)
    assert not found, "Split the text at the commas and strip each item:\n" + "\n".join(found)


def _both_orders(stage: Stage, first: list[str], second: list[str]) -> list[str]:  # noqa: F811
    runs = [stage.run([*first, *second]), stage.run([*second, *first])]
    return [f"{o.result.argv} -> {o.result.code}" for o in runs if not o.refused]


def test_two_actions_never_run_together(stage: Stage) -> None:  # noqa: F811
    """argparse keeps the actions of its group apart. The Notion modes are outside of it."""
    in_group = next(g for g in parser()._mutually_exclusive_groups if any(a.dest == "diff" for a in g._group_actions))
    outside = parser_actions(parser()) - {a.dest for a in in_group._group_actions}
    assert outside
    found = []
    for mode in sorted(outside):
        for name, action in ACTIONS.items():
            if name != mode:
                found += _both_orders(stage, list(ACTIONS[mode].argv), list(action.argv))
    assert not found, "Refuse two actions in one command line with exit 2:\n" + "\n".join(found)


def test_every_action_logs_its_declared_run_mode(stage: Stage) -> None:  # noqa: F811
    """Also with report suites next to it, when the action takes them."""
    found = []
    for form, mode in RUN_MODES.items():
        base = stage.command(form)[0]
        assert stage.run(base).start, f"{form} logs no run_start"
        suites = [] if mode == "single" or RSIDS in IGNORED[form] else [RSID, RSID_2]
        for argv in (base, [*base, *suites]):
            outcome = stage.run(argv)
            if outcome.start and not outcome.refused and outcome.start.run_mode != mode:
                found.append(f"{argv} logs {outcome.start.run_mode}, not {mode}")
    assert not found, "Add the action to infer_run_mode, before the positional suites are looked at:\n" + "\n".join(
        found
    )


def test_agent_mode_works_with_every_action(stage: Stage) -> None:  # noqa: F811
    found = []
    for form, action in FORMS.items():
        plain, agent = stage.run([*action.argv]), stage.run([*action.argv, "--agent-mode"])
        if agent.result.escaped or agent.result.code != plain.result.code:
            found.append(f"{form}: {plain.result.code} without --agent-mode, {agent.result.code} with it")
    assert not found, "--agent-mode only picks defaults, so it must not change the result:\n" + "\n".join(found)


# "Requires --a", "requires --a or --b", "Required with --a"
_REQUIRES = re.compile(r"[Rr]equire[sd]?( with)? ((?:--[\w-]+(?:, | or |\|)?)+)")


def test_an_option_that_requires_another_is_refused_without_it(stage: Stage) -> None:  # noqa: F811
    checked, found = 0, []
    for option, action in options().items():
        match = _REQUIRES.search(action.help or "")
        if match is None:
            continue
        others = re.findall(r"--[\w-]+", match[2])
        words = [option, *SAMPLES.get(option, ())]
        if match[1]:  # the other way round: --watch without --interval
            words = [others[0]]
        if words[0] not in action_options() or words[0] == "--watch":
            words = [RSID, *words]
        checked += 1
        outcome = stage.run(words)
        if not outcome.refused:
            found.append(f"{' '.join(words)} -> {outcome.result.code}, but the help of {option} says: {match[0]}")
    assert checked >= 5
    assert not found, "Refuse the option with exit 2, or correct its help:\n" + "\n".join(found)


def test_print_and_exit_flags_work_in_any_position(stage: Stage) -> None:  # noqa: F811
    """`__main__` answers some flags itself when they come first. The parser must know them too."""
    tree = ast.parse(Path(entry.__file__).read_text(encoding="utf-8"))
    code = [n for n in tree.body if getattr(n, "name", "") != "_print_help"]
    literals = [n.value for part in code for n in ast.walk(part) if isinstance(n, ast.Constant)]
    fast = sorted({v for v in literals if isinstance(v, str) and re.fullmatch(r"--[a-z-]+", v)})
    assert {"--version", "--help", "--exit-codes"} <= set(fast)
    found = []
    for flag in fast:
        words = [flag, *SAMPLES.get(flag, ())]
        runs = [stage.run(argv).result for argv in (words, ["--quiet", *words], ["--log-format", "json", *words])]
        # `--help` prints a shorter text by the short way.
        same = flag == "--help" or len({r.out for r in runs}) == 1
        if not same or not all(r.code == 0 and r.out for r in runs):
            found.append(f"{flag}: exit codes {[r.code for r in runs]}, same output: {same}")
    assert not found, "Add the flag to build_parser() and to _dispatch:\n" + "\n".join(found)


_FLAG = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*[a-z0-9]")

# Files that name options of another program, and words that stand for any option.
_NOT_OURS = {"snapshot/git.py": "options of git", "cli/option_resolution.py": "`--option` stands for any option"}
_PLACEHOLDERS = {"--opt": "stands for any option", "--list": "`--list-...` stands for the list commands"}


def unknown_flags(source: str) -> list[str]:
    """`line: --flag` for each flag in a string of `source`, docstrings included, that the parser lacks."""
    known = {o for a in parser()._actions for o in a.option_strings} | _PLACEHOLDERS.keys()
    strings = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return [f"{n.lineno}: {flag}" for n in strings for flag in _FLAG.findall(n.value) if flag not in known]


def test_every_flag_named_in_the_source_exists() -> None:
    found = {p.relative_to(SRC).as_posix(): unknown_flags(p.read_text(encoding="utf-8")) for p in SRC.rglob("*.py")}
    assert len(found) > 50
    stale = [name for name in _NOT_OURS if not found.get(name)]
    assert not stale, f"these files need no exemption any more: {stale}"
    bad = [f"{name}:{flag}" for name, flags in sorted(found.items()) if name not in _NOT_OURS for flag in flags]
    assert not bad, "A message or a check names a flag that build_parser() does not have:\n" + "\n".join(bad)


def test_the_flag_scan_finds_a_wrong_name() -> None:
    assert unknown_flags('print("use --reverse")') == ["1: --reverse"]
    assert unknown_flags('print("use --reverse-diff")') == []
