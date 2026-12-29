"""Bad option values: every option of the parser that takes a value, with values no one should pass.

The rule for each run: the tool refuses the value before it signs in to Adobe or
writes a file, or it takes the value and finishes. A traceback, exit code 1, a
failure after the sign-in, and an empty value that nobody mentions all break it."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace

import pytest

from aa_auto_sdr.output import registry
from tests.contracts._flags import (
    FORMS,
    RSIDS,
    SAMPLES,
    Outcome,
    Stage,
    action_options,
    forms_that_apply,
    options,
    stage,  # noqa: F401  (fixture)
    takes_value,
)
from tests.contracts._harness import RSID, Result, ws  # noqa: F401  (fixture)

NUMBERS = ("nan", "inf", "-inf", "0", "-1", "1e300", "1" + "0" * 30, "seven")
DURATIONS = ("nan", "0h", "-1d", "5000000w", "9" * 30 + "h", "30", "seven")
FLAG_AS_VALUE = "--completion bash"  # quoted as one word, so argparse takes it as a value

_VALUE_OPTIONS = {name: a for name, a in options().items() if takes_value(name)}


def _bad_numbers(option: str) -> tuple[str, ...]:
    """The bad values for a number or duration option, else nothing. The parser says which it is."""
    action = _VALUE_OPTIONS[option]
    if action.metavar == "DURATION":
        return DURATIONS
    try:
        return NUMBERS if isinstance(action.type("1"), int | float) else ()  # type: ignore[operator]
    except TypeError:
        return ()


def problem(outcome: Outcome) -> str | None:
    """What is wrong with a run that got a bad value, or None."""
    code = outcome.result.code
    if outcome.result.escaped is not None:
        return f"traceback: {outcome.result.traceback.splitlines()[-1]}"
    if code == 1 and "error: --" not in outcome.result.err:
        return "exit 1 and no message that names the option"
    if code in (0, 3, 17):
        return None
    if outcome.signed_in:
        return f"exit {code} only after the sign-in: {outcome.result.err.strip().splitlines()[-1]}"
    if outcome.files:
        return f"exit {code} after it wrote {sorted(outcome.files)}"
    return None


def _run_all(
    stage: Stage,  # noqa: F811
    values_of: dict[str, tuple[str, ...]],
    check: Callable[[str, Outcome], str | None] = lambda _option, outcome: problem(outcome),
) -> list[str]:
    """Run each option with each of its values, on every action that applies the option."""
    found = []
    for option, values in values_of.items():
        nargs = _VALUE_OPTIONS[option].nargs
        forms = forms_that_apply(option)
        assert forms, f"no action uses {option}"
        for form in forms:
            for value in values:
                # The outage must last as long as the retries allow, or the longest delay is not reached.
                outage = {"--max-retries": _retries(value), "--retry-base-delay": 70, "--retry-max-delay": 70}
                stage.failures = outage.get(option, 1)
                words = [value] * (nargs if isinstance(nargs, int) else 1)
                argv = stage.command(form, option, *words)[1]
                if option in ("--retry-base-delay", "--retry-max-delay"):
                    argv += ["--max-retries", "70"]
                if bad := check(option, stage.run(argv)):
                    found.append(f"{' '.join(a or repr(a) for a in argv)}: {bad}")
    return found


def _retries(value: str) -> int:
    try:
        return max(0, min(int(value), 1100))
    except ValueError:
        return 1


def test_bad_numbers_and_durations(stage: Stage) -> None:  # noqa: F811
    cases = {option: bad for option in _VALUE_OPTIONS if (bad := _bad_numbers(option))}
    assert {"--limit", "--keep-since", "--interval", "--retry-base-delay"} <= cases.keys()
    found = _run_all(stage, cases)
    assert not found, (
        "Refuse a bad number with exit 2 in the parser (a bounded `type=`) or before the sign-in, "
        "or make the code that uses it work:\n" + "\n".join(found)
    )


# Never a count, a delay, a threshold or a duration. Zero and huge values may be fine.
NEVER_VALID = ("nan", "inf", "-inf", "-1", "-1d", "seven")
ANY_NUMBER = {"--sample-seed": "a seed can be negative"}


def test_a_negative_number_is_never_accepted(stage: Stage) -> None:  # noqa: F811
    """A negative cap drops the last items and a negative threshold always fires, both without a word."""
    cases = {o: tuple(v for v in _bad_numbers(o) if v in NEVER_VALID) for o in _VALUE_OPTIONS if _bad_numbers(o)}
    found = _run_all(stage, cases, lambda _option, o: None if o.refused else f"accepted, exit {o.result.code}")
    bad = [line for line in found if not any(f" {option} " in line for option in ANY_NUMBER)]
    assert not bad, "Give the option a bounded `type=` in the parser:\n" + "\n".join(bad)
    stale = [option for option in ANY_NUMBER if not any(f" {option} " in line for line in found)]
    assert not stale, f"these options refuse a negative number now, so remove them from ANY_NUMBER: {stale}"


def test_a_flag_quoted_as_a_value(stage: Stage) -> None:  # noqa: F811
    """`"--completion bash"` as one word. A report suite name of that form is always a mistake."""
    found = _run_all(stage, dict.fromkeys(_VALUE_OPTIONS, (FLAG_AS_VALUE,)))
    assert not found, (
        "Refuse a value that starts with `--` where it names something (see _reject_bad_identifiers):\n"
        + "\n".join(found)
    )


# Options for which an empty value is the same as leaving the option out, and nobody is told.
_NO_CHOICE = "no text to look for, so nothing is left out"
_FROM_ENVIRONMENT = "the environment variable is used, as documented"
EMPTY_IS_NOT_GIVEN = {
    "--exclude": _NO_CHOICE,
    "--filter": _NO_CHOICE,
    "--format": "the default format of the action",
    "--ignore-fields": "an empty list",
    "--notion-company": _FROM_ENVIRONMENT,
    "--notion-registry-database": _FROM_ENVIRONMENT,
    "--output-dir": "the working folder, which is also its default",
    "--profile": "the lookup goes on to AA_PROFILE and the other sources",
    "--show-only": "an empty list",
    "--sort": "the default order",
}


def _silent(option: str, outcome: Outcome) -> str | None:
    if bad := problem(outcome):
        return bad
    err = "\n".join(line for line in outcome.result.err.splitlines() if " - INFO - " not in line)
    if outcome.result.code:
        return "only the usage text, no reason" if "usage:" in err and "error" not in err else None
    return None if option in err or "empty" in err else "accepted without a word"


def test_an_empty_value_is_never_ignored_silently(stage: Stage) -> None:  # noqa: F811
    """An empty value mostly comes from an unset shell variable."""
    found = _run_all(stage, {o: ("",) for o in _VALUE_OPTIONS if o not in EMPTY_IS_NOT_GIVEN}, _silent)
    assert not found, (
        "Refuse an empty value, warn about it, or add the option to EMPTY_IS_NOT_GIVEN with a reason:\n"
        + "\n".join(found)
    )
    stale = [o for o in EMPTY_IS_NOT_GIVEN if not _run_all(stage, {o: ("",)}, _silent)]
    assert not stale, f"these options report an empty value now, so remove them from EMPTY_IS_NOT_GIVEN: {stale}"


def test_an_action_with_an_empty_value_never_becomes_another_action(stage: Stage) -> None:  # noqa: F811
    """`--trending-window "$WINDOW" RSID` with WINDOW unset must not generate an SDR."""
    found = []
    actions = sorted(action_options() & _VALUE_OPTIONS.keys())
    assert {"--diff", "--profile-test", "--trending-window"} <= set(actions)
    for option in actions:
        argv = [option, *[""] * len(SAMPLES[option]), RSID]
        outcome = stage.run(argv)
        if not outcome.refused:
            found.append(f"{argv} -> {outcome.result.code}")
    assert not found, "Compare the option with None in main.py, not by truth value:\n" + "\n".join(found)


@pytest.mark.parametrize("value", ["MARKER", "- MARKER x", "--MARKER x"])
def test_the_log_never_holds_the_value_of_an_option(stage: Stage, value: str) -> None:  # noqa: F811
    """`run_start` logs the names of the options. A value can be a secret or a customer's text."""
    found, logged = [], 0
    for option, action in _VALUE_OPTIONS.items():
        if option == RSIDS:
            continue
        free = action.type in (None, str) and action.choices is None
        words = [value if free else word for word in SAMPLES[option]]
        base = [] if option in action_options() else ["--sample-config"]  # the quickest action
        for argv in ([*base, option, *words], [*base, f"{option}={words[0]}", *words[1:]]):
            start = stage.run(argv).start
            summary = [] if start is None else start.argv_summary
            logged += bool(summary)
            if not set(summary) <= {option, *base}:
                found.append(f"{argv} logs {summary}")
    assert logged > len(_VALUE_OPTIONS)
    assert not found, "_argv_summary must keep only the option names:\n" + "\n".join(found)


def _formats() -> list[str]:
    """Every format of the writers and of the --format help, and one that does not exist."""
    lists = re.findall(r"[a-z-]+(?:\|[a-z-]+)+", _VALUE_OPTIONS["--format"].help or "")
    return sorted({*registry._CONCRETE, *registry._ALIASES, *"|".join(lists).split("|"), "table", "no-such-format"})


def test_every_format_works_or_is_refused_before_the_sign_in(stage: Stage) -> None:  # noqa: F811
    """On every action that uses --format. If it works, it also works with --agent-mode."""
    formats = _formats()
    assert {"json", "excel-template", "pr-comment"} <= set(formats)
    found = []
    for form in forms_that_apply("--format"):
        for name in formats:
            argv = [*stage.command(form)[0], "--format", name]
            plain = stage.run(argv)
            if bad := problem(plain):
                found.append(f"{' '.join(argv)}: {bad}")
            if (
                plain.result.code == 0
                and not FORMS[form].generates
                and (code := stage.run([*argv, "--agent-mode"]).result.code)
            ):
                found.append(f"{' '.join(argv)} --agent-mode: exit {code}, but 0 without --agent-mode")
    assert not found, "Check the format before the credentials are read:\n" + "\n".join(found)


def test_problem_reports_each_kind() -> None:
    fine = Outcome(Result(0, "", ""), signed_in=True, files={}, effect=(), log=(), start=None)
    refused = Result(2, "", "error: x")
    assert problem(fine) is None
    assert problem(replace(fine, result=refused, signed_in=False)) is None
    assert "after the sign-in" in str(problem(replace(fine, result=refused)))
    assert "after it wrote" in str(problem(replace(fine, result=refused, signed_in=False, files={"a": "b"})))
    assert "traceback" in str(problem(replace(fine, result=Result(1, "", "", OverflowError("big")))))
    assert "names the option" in str(problem(replace(fine, result=Result(1, "", ""))))
