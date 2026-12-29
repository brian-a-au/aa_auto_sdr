"""Which command `cli.main` runs, what it passes on, and which error comes first.

Every command is replaced, so these tests stop where the command starts."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.cli import main as cli_main
from aa_auto_sdr.cli.commands import (
    batch,
    compare_with_prev,
    completion,
    config,
    diff,
    discovery,
    exit_codes,
    generate,
    inspect,
    interactive,
    inventory,
    notion_create,
    notion_prune,
    notion_repair,
    notion_schema,
    profiles,
    push_to_notion,
    snapshots,
    stats,
    trending,
    watch,
)
from aa_auto_sdr.cli.parser import build_parser
from aa_auto_sdr.core import colors

ACTIONS = [
    (config, "profile_add", ["--profile-add", "p"]),
    (config, "show_config", ["--show-config"]),
    (config, "config_status", ["--config-status"]),
    (config, "validate_config", ["--validate-config"]),
    (config, "sample_config", ["--sample-config"]),
    (inventory, "run", ["--inventory-summary"]),
    (trending, "run", ["--trending-window", "30d"]),
    (watch, "run", ["--watch", "--interval", "1h"]),
    (compare_with_prev, "run", ["--compare-with-prev"]),
    (stats, "run", ["--stats"]),
    (interactive, "run", ["--interactive"]),
    (snapshots, "list_run", ["--list-snapshots"]),
    (snapshots, "prune_run", ["--prune-snapshots"]),
    (profiles, "list_run", ["--profile-list"]),
    (profiles, "test_run", ["--profile-test", "p"]),
    (profiles, "show_run", ["--profile-show", "p"]),
    (profiles, "import_run", ["--profile-import", "p", "f.json"]),
    (exit_codes, "run_list_exit_codes", ["--exit-codes"]),
    (exit_codes, "run_explain_exit_code", ["--explain-exit-code", "10"]),
    (completion, "run_completion", ["--completion", "bash"]),
    (discovery, "run_list_reportsuites", ["--list-reportsuites"]),
    (discovery, "run_list_virtual_reportsuites", ["--list-virtual-reportsuites"]),
    (inspect, "run_describe_reportsuite", ["--describe-reportsuite", "rs1"]),
    (inspect, "run_list_metrics", ["--list-metrics", "rs1"]),
    (inspect, "run_list_dimensions", ["--list-dimensions", "rs1"]),
    (inspect, "run_list_segments", ["--list-segments", "rs1"]),
    (inspect, "run_list_calculated_metrics", ["--list-calculated-metrics", "rs1"]),
    (inspect, "run_list_classification_datasets", ["--list-classification-datasets", "rs1"]),
    (diff, "run", ["--diff", "a.json", "b.json"]),
    (batch, "run", ["--batch", "rs1"]),
    (notion_schema, "run_notion_print_schema", ["--notion-print-database-schema"]),
]
# These flags are outside the parser's group of actions; checks of their own reject a second action.
NOTION_ACTIONS = [
    (push_to_notion, "run_push_to_notion", ["--push-to-notion", "f.json"]),
    (notion_prune, "run_notion_prune_orphans", ["--notion-prune-orphans"]),
    (notion_repair, "run_notion_repair_database", ["--notion-repair-database", "--notion-registry-database", "db"]),
    (notion_create, "run_notion_create_database", ["--notion-create-database"]),
]


@pytest.fixture
def called(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple, dict]]:
    """Replaces every command. Each one returns 0, which must end the run too."""
    calls: list[tuple[str, tuple, dict]] = []

    def replace(module, name: str) -> None:
        label = f"{module.__name__.rpartition('.')[2]}.{name}"

        def command(*args, **kwargs) -> int:
            calls.append((label, args, kwargs))
            return 0

        monkeypatch.setattr(module, name, command)

    for module, name, _argv in [*ACTIONS, *NOTION_ACTIONS, (generate, "run", [])]:
        replace(module, name)
    monkeypatch.setattr(cli_main, "setup_logging", MagicMock())
    for variable in ("NOTION_REGISTRY_DATABASE_ID", "NOTION_DATABASE_ID"):
        monkeypatch.delenv(variable, raising=False)
    return calls


def _label(action) -> str:
    return f"{action[0].__name__.rpartition('.')[2]}.{action[1]}"


@pytest.mark.parametrize("action", [*ACTIONS, *NOTION_ACTIONS], ids=_label)
def test_each_action_runs_one_command(action, called) -> None:
    assert cli_main.run(action[2]) == 0
    assert [label for label, _, _ in called] == [_label(action)]


def test_the_parser_rejects_two_actions(capsys) -> None:
    parser = build_parser()
    for i, first in enumerate(ACTIONS):
        for second in ACTIONS[i + 1 :]:
            with pytest.raises(SystemExit) as exc:
                parser.parse_args([*first[2], *second[2]])
            assert exc.value.code == 2
            assert "not allowed with argument" in capsys.readouterr().err


@pytest.mark.parametrize("first", NOTION_ACTIONS, ids=_label)
def test_a_notion_action_rejects_a_second_action(first, called) -> None:
    for second in [*ACTIONS, *NOTION_ACTIONS]:
        if second is not first:
            assert cli_main.run([*first[2], *second[2]]) == 2, second
    assert called == []


POSITIONAL = "takes its RSID inline; extra positional arguments are not supported"


# (command line, exit code, start of the error). Where two things are wrong,
# the order of the checks decides which error a person sees.
REJECTED = [
    (["rs1", "--interval", "1h", "--git-push"], 2, "error: --interval requires --watch"),
    (["rs1", "--git-push", "--template-organization", "x"], 2, "error: --git-push requires --git-commit"),
    (["rs1", "--template-organization", "x", "--interval", "1h"], 2, "error: --interval requires --watch"),
    (["rs1", "--template-organization", "x"], 2, "error: --template-organization requires --template"),
    (
        ["rs1", "--notion-prune-orphans", "--template-organization", "x"],
        2,
        "error: --template-organization requires --template",
    ),
    (["--push-to-notion", "f.json", "--git-push"], 2, "error: --git-push requires --git-commit"),
    (
        ["--push-to-notion", "f.json", "--stats", "--quality-policy", "gone.json"],
        2,
        "error: --push-to-notion cannot be combined with ",
    ),
    (
        ["--notion-print-database-schema", "rs1"],
        2,
        "error: --notion-print-database-schema cannot be combined with positional arguments",
    ),
    (["--list-metrics", "rs1", "rs2"], 2, f"error: --list-metrics {POSITIONAL}"),
    (["rs1", "--profile-test", ""], 2, f"error: --profile-test {POSITIONAL}"),
    (
        ["rs1", "--profile-import", "p", "f.json"],
        2,
        "error: --profile-import takes <NAME> <FILE> inline; extra positional arguments are not supported",
    ),
    (
        ["--list-metrics", "rs1", "rs2", "--quality-policy", "gone.json"],
        2,
        f"error: --list-metrics {POSITIONAL}",
    ),
    (["--stats", "--quality-policy", "gone.json"], 10, "error: --quality-policy file not found: gone.json"),
    (["--show-config", "--quality-policy", "gone.json"], 10, "error: --quality-policy file not found: gone.json"),
    (
        ["--stats", "--quality-report", "json"],
        2,
        "error: --quality-report / --quality-policy / --fail-on-quality require single-RSID or --batch SDR generation",
    ),
    (["--list-snapshots", "a", "b"], 2, "error: --list-snapshots accepts at most one positional <RSID> filter"),
    (["--prune-snapshots", "a", "b"], 2, "error: --prune-snapshots accepts at most one positional <RSID> filter"),
    (["rs1", "--diff", "a", "b"], 2, "error: --diff cannot be combined with positional RSIDs"),
    (
        ["rs1", "--batch", "rs2", "--output", "-", "--run-summary-json", "-"],
        15,
        "error: --run-summary-json - and --output - both want stdout",
    ),
    (["rs1", "--batch", "rs2", "--output", "-"], 2, "error: cannot combine --batch with positional RSIDs"),
    ([], 2, "usage: "),
    (["rs1", "rs2", "--output", "-", "--dry-run"], 15, "error: --output - is ambiguous for batch runs"),
    (["rs1", "--output", "-", "--dry-run"], 2, "error: --dry-run prints a text preview and cannot be used with"),
]


@pytest.mark.parametrize(
    ("argv", "code", "message"), REJECTED, ids=lambda v: " ".join(v) if isinstance(v, list) else ""
)
def test_the_first_failed_check_gives_the_error(argv, code, message, called, monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli_main.run(argv) == code
    assert capsys.readouterr().err.startswith(message)
    assert called == []


# Options of one run, with the name and the value that the command gets.
SHARED_OPTIONS = [
    (["--format", "json"], "format_name", "json"),
    (["--output-dir", "out"], "output_dir", Path("out")),
    (["--profile", "p"], "profile", "p"),
    (["--snapshot"], "snapshot", True),
    (["--auto-snapshot"], "auto_snapshot", True),
    (["--auto-prune"], "auto_prune", True),
    (["--keep-last", "3"], "keep_last", 3),
    (["--keep-since", "30d"], "keep_since", "30d"),
    (["--dry-run"], "dry_run", True),
    (["--metrics-only"], "metrics_only", True),
    (["--dimensions-only"], "dimensions_only", True),
    (["--open"], "open_after", True),
    (["--yes"], "assume_yes", True),
    (["--show-timings"], "show_timings", True),
    (["--run-summary-json", "s.json"], "run_summary_json", "s.json"),
    (["--audit-naming"], "audit_naming", True),
    (["--flag-stale"], "flag_stale", True),
    (["--name-match", "exact"], "name_match", "exact"),
    (["--fail-on-quality", "HIGH"], "fail_on_quality", "HIGH"),
    (["--quality-report", "csv"], "quality_report", "csv"),
    (["--snapshot-dir", "snaps"], "snapshot_dir", Path("snaps")),
    (["--format", "notion", "--notion-force-new"], "notion_force_new", True),
    (["--format", "notion", "--notion-registry-database", "db"], "notion_registry_database", "db"),
    (["--format", "notion", "--no-notion-registry"], "no_notion_registry", True),
    (["--format", "notion", "--notion-company", "Co"], "notion_company", "Co"),
    (["--git-commit"], "git_commit", True),
    (["--git-commit", "--git-push"], "git_push", True),
    (["--git-commit", "--git-message", "m"], "git_message", "m"),
    (["--max-retries", "7"], "retry_policy", RetryPolicy(max_retries=7)),
]
BATCH_OPTIONS = [
    (["--workers", "3"], "workers", 3),
    (["--fail-fast"], "fail_fast", True),
    (["--enable-cache"], "enable_cache", True),
    (["--clear-cache"], "clear_cache", True),
    (["--cache-ttl", "5"], "cache_ttl", 5),
    (["--cache-size", "6"], "cache_size", 6),
    (["--sample", "2"], "sample_size", 2),
    (["--sample", "2", "--sample-seed", "7"], "sample_seed", 7),
    (["--sample", "2", "--sample-stratified"], "sample_stratified", True),
]


COMPARISON_OPTIONS = [
    (["--format", "json"], "format_name", "json"),
    (["--output", "f.json"], "output", "f.json"),
    (["--format", "json", "--agent-mode"], "output", "-"),
    (["--format", "html", "--agent-mode"], "output", None),
    (["--profile", "p"], "profile", "p"),
    (["--snapshot-dir", "snaps"], "snapshot_dir", Path("snaps")),
    (["--side-by-side"], "side_by_side", True),
    (["--summary"], "summary", True),
    (["--ignore-fields", "a, b,"], "ignore_fields", frozenset({"a", "b"})),
    (["--show-only", "metrics, segments"], "show_only", frozenset({"metrics", "segments"})),
    (["--extended-fields"], "extended_fields", True),
    (["--quiet-diff"], "quiet", True),
    (["--quiet"], "quiet", False),
    (["--diff-labels", "A=x", "B=y=z"], "labels", ("x", "y=z")),
    (["--reverse-diff"], "reverse", True),
    (["--changes-only"], "changes_only", True),
    (["--max-issues", "3"], "max_issues", 3),
    (["--warn-threshold", "4"], "warn_threshold", 4),
    (["--color-theme", "accessible"], "color_theme", "accessible"),
]
PROFILE = (["--profile", "p"], "profile", "p")
FORMAT = (["--format", "json"], "format_name", "json")
RETRY = (["--max-retries", "7"], "retry_policy", RetryPolicy(max_retries=7))
NAME_MATCH = (["--name-match", "exact"], "name_match", "exact")
SNAPSHOT_DIR = (["--snapshot-dir", "snaps"], "snapshot_dir", Path("snaps"))
LIST_OUTPUT = [
    PROFILE,
    FORMAT,
    RETRY,
    (["--output", "f.json"], "output", "f.json"),
    (["--format", "json", "--agent-mode"], "output", "-"),
]
LIST_OPTIONS = [
    *LIST_OUTPUT,
    (["--filter", "x"], "name_filter", "x"),
    (["--exclude", "x"], "name_exclude", "x"),
    (["--sort", "id"], "sort_field", "id"),
    (["--limit", "5"], "limit", 5),
]
YES = (["--yes"], "dry_run", False)
DATABASE = ["--notion-registry-database", "db"]
# (action, command, options it takes). An option with no flags is always passed on.
COMMAND_OPTIONS = [
    (["--diff", "a.json", "b.json"], "diff.run", [([], "a", "a.json"), ([], "b", "b.json"), *COMPARISON_OPTIONS]),
    (["rs1", "--compare-with-prev"], "compare_with_prev.run", [([], "rsids", ["rs1"]), *COMPARISON_OPTIONS]),
    (["--list-reportsuites"], "discovery.run_list_reportsuites", LIST_OPTIONS),
    (["--list-virtual-reportsuites"], "discovery.run_list_virtual_reportsuites", LIST_OPTIONS),
    (["--list-metrics", "rs1"], "inspect.run_list_metrics", [([], "identifier", "rs1"), NAME_MATCH, *LIST_OPTIONS]),
    (
        ["--describe-reportsuite", "rs1"],
        "inspect.run_describe_reportsuite",
        [([], "identifier", "rs1"), NAME_MATCH, *LIST_OUTPUT],
    ),
    (["--show-config"], "config.show_config", [PROFILE, FORMAT]),
    (["--config-status"], "config.config_status", [PROFILE, FORMAT]),
    (["--validate-config"], "config.validate_config", [PROFILE]),
    (
        ["rs1", "--inventory-summary"],
        "inventory.run",
        [([], "rsids", ["rs1"]), PROFILE, FORMAT, RETRY, NAME_MATCH],
    ),
    (["rs1", "--stats"], "stats.run", [([], "rsids", ["rs1"]), PROFILE, FORMAT, RETRY, NAME_MATCH]),
    (["--interactive"], "interactive.run", [PROFILE, RETRY]),
    (
        ["rs1", "--trending-window", "30d"],
        "trending.run",
        [
            ([], "rsids", ["rs1"]),
            ([], "duration", "30d"),
            PROFILE,
            FORMAT,
            SNAPSHOT_DIR,
            (["--output", "f.json"], "output", "f.json"),
            (["--extended-fields"], "extended_fields", True),
            (["--ignore-fields", "a, b,"], "ignore_fields", ("a", "b")),
        ],
    ),
    (["rs1", "--list-snapshots"], "snapshots.list_run", [([], "rsid", "rs1"), PROFILE, FORMAT, SNAPSHOT_DIR]),
    (["--list-snapshots"], "snapshots.list_run", [([], "rsid", None)]),
    (
        ["rs1", "--prune-snapshots"],
        "snapshots.prune_run",
        [
            ([], "rsid", "rs1"),
            PROFILE,
            SNAPSHOT_DIR,
            (["--keep-last", "3"], "keep_last", 3),
            (["--keep-since", "30d"], "keep_since", "30d"),
            (["--dry-run"], "dry_run", True),
            (["--yes"], "assume_yes", True),
        ],
    ),
    (["--prune-snapshots"], "snapshots.prune_run", [([], "rsid", None)]),
    (["--profile-list"], "profiles.list_run", [FORMAT]),
    (["--profile-test", "p"], "profiles.test_run", [FORMAT, RETRY]),
    (["--profile-import", "p", "f.json"], "profiles.import_run", [(["--profile-overwrite"], "overwrite", True)]),
    (
        ["--push-to-notion", "f.json"],
        "push_to_notion.run_push_to_notion",
        [
            ([], "output_dir", None),
            (["--output-dir", "."], "output_dir", "."),
            (["--output-dir=out"], "output_dir", "out"),
            (["--notion-force-new"], "force_new", True),
            (DATABASE, "notion_registry_database", "db"),
            (["--no-notion-registry"], "no_notion_registry", True),
            (["--notion-company", "Co"], "notion_company", "Co"),
        ],
    ),
    (["--notion-prune-orphans"], "notion_prune.run_notion_prune_orphans", [([], "dry_run", True), YES]),
    (
        ["--notion-repair-database", *DATABASE],
        "notion_repair.run_notion_repair_database",
        [([], "dry_run", True), YES],
    ),
    (
        ["--notion-create-database"],
        "notion_create.run_notion_create_database",
        [
            ([], "title", notion_create.DEFAULT_REGISTRY_TITLE),
            (["--notion-database-title", "T"], "title", "T"),
            ([], "registry_already_configured", False),
            (DATABASE, "registry_already_configured", True),
            ([], "dry_run", True),
            YES,
        ],
    ),
]


@pytest.mark.parametrize(
    ("argv", "command", "name", "value"),
    [
        pytest.param([*action, *flags], command, name, value, id=" ".join([*action, *flags, name]))
        for action, command, options in COMMAND_OPTIONS
        for flags, name, value in options
    ],
)
def test_option_reaches_an_action(argv, command, name, value, called) -> None:
    assert cli_main.run(argv) == 0
    [(label, _args, kwargs)] = called
    assert label == command
    assert kwargs[name] == value
    assert type(kwargs[name]) is type(value)


@pytest.mark.parametrize(
    ("argv", "command", "args"),
    [
        (["--profile-add", "p"], "config.profile_add", ("p",)),
        (["--profile-test", "p"], "profiles.test_run", ("p",)),
        (["--profile-show", "p"], "profiles.show_run", ("p",)),
        (["--profile-import", "p", "f.json"], "profiles.import_run", ("p", "f.json")),
        (["--explain-exit-code", "10"], "exit_codes.run_explain_exit_code", (10,)),
        (["--completion", "bash"], "completion.run_completion", ("bash",)),
        (["--push-to-notion", "f.json"], "push_to_notion.run_push_to_notion", ("f.json",)),
        (["--notion-prune-orphans", "--output-dir", "o"], "notion_prune.run_notion_prune_orphans", (Path("o"),)),
        (["--notion-repair-database", *DATABASE], "notion_repair.run_notion_repair_database", ("db",)),
    ],
    ids=lambda v: " ".join(v) if isinstance(v, list) else "",
)
def test_value_reaches_an_action(argv, command, args, called) -> None:
    assert cli_main.run(argv) == 0
    assert [(label, passed) for label, passed, _ in called] == [(command, args)]


def test_quality_policy_fills_the_options_that_are_not_given(called, tmp_path: Path, caplog) -> None:
    policy = tmp_path / "policy.json"
    policy.write_text(
        '{"fail_on_quality": "HIGH", "quality_report": "json", "naming": {"metrics": {"pattern": "^m"}}}',
        encoding="utf-8",
    )
    with caplog.at_level("INFO", logger="aa_auto_sdr.cli.main"):
        assert cli_main.run(["rs1", "--quality-policy", str(policy), "--quality-report", "csv"]) == 0
    [(_, _, kwargs)] = called
    assert (kwargs["fail_on_quality"], kwargs["quality_report"]) == ("HIGH", "csv")
    assert kwargs["quality_rules"].naming["metrics"].pattern == "^m"
    assert kwargs["audit_naming"] is True  # a quality flag turns the audits on
    [record] = [r for r in caplog.records if r.getMessage().startswith("quality_policy_loaded")]
    assert (record.name, record.policy_path) == ("aa_auto_sdr.cli.main", str(policy))
    assert (record.fail_on_quality, record.quality_report) == ("HIGH", "json")


def test_color_theme_is_set_for_every_command(called, monkeypatch: pytest.MonkeyPatch) -> None:
    themes: list[str] = []
    monkeypatch.setattr(colors, "set_theme", themes.append)
    cli_main.run(["rs1", "--color-theme", "accessible"])
    assert themes[-1] == "accessible"
    cli_main.run(["rs1"])
    assert themes[-1] == "default"


def test_template_reaches_the_command(called, tmp_path: Path) -> None:
    import openpyxl

    template = tmp_path / "t.xlsx"
    openpyxl.Workbook().save(template)
    for positional in (["rs1"], ["rs1", "rs2"]):
        assert cli_main.run([*positional, "--template", str(template), "--template-organization", "Org"]) == 0
    assert [(k["template_path"], k["template_organization"]) for _, _, k in called] == [(template, "Org")] * 2


def test_stdout_reaches_generate_as_a_dash(called) -> None:
    assert cli_main.run(["rs1", "--output", "-", "--format", "json"]) == 0
    [(_, _, kwargs)] = called
    assert kwargs["output_dir"] == Path("-")


@pytest.mark.parametrize(
    ("positional", "command", "options", "name", "value"),
    [
        *[(["rs1"], "generate.run", *option) for option in SHARED_OPTIONS],
        *[(["rs1", "rs2"], "batch.run", *option) for option in SHARED_OPTIONS + BATCH_OPTIONS],
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_option_reaches_the_command(positional, command, options, name, value, called) -> None:
    assert cli_main.run([*positional, *options]) == 0
    [(label, args, kwargs)] = called
    assert label == command
    assert args == ()
    assert kwargs[name] == value
    assert kwargs["retry_policy"] is not None
    assert kwargs.get("rsids", [kwargs.get("rsid")]) == positional


def test_generate_and_batch_take_the_same_shared_options(called) -> None:
    cli_main.run(["rs1"])
    cli_main.run(["rs1", "rs2"])
    single, many = (kwargs for _, _, kwargs in called)
    assert single.keys() - many.keys() == {"rsid"}
    assert many.keys() - single.keys() == {"rsids", *[name for _, name, _ in BATCH_OPTIONS]}
    assert {name: many[name] for name in single if name != "rsid"} == {
        name: value for name, value in single.items() if name != "rsid"
    }


@pytest.mark.parametrize(
    ("argv", "name", "preset", "typed"),
    [
        (["--diff", "a.json", "b.json", "--format", "html"], "output", None, "-"),
        (["--list-metrics", "rs1", "--format", "excel"], "output", None, "-"),
        (["rs1", "--format", "excel"], "output_dir", Path("."), Path("-")),
    ],
    ids=lambda v: " ".join(v) if isinstance(v, list) else "",
)
def test_agent_mode_keeps_a_stdout_output_that_the_person_typed(argv, name, preset, typed, called) -> None:
    """The preset `--output -` is dropped for a format that needs a file. A typed one is not."""
    assert cli_main.run([*argv, "--agent-mode"]) == 0
    assert cli_main.run([*argv, "--agent-mode", "--output", "-"]) == 0
    assert [kwargs[name] for _, _, kwargs in called] == [preset, typed]


def test_agent_mode_batch_rejects_only_a_typed_stdout_output(called) -> None:
    assert cli_main.run(["rs1", "rs2", "--agent-mode"]) == 0
    assert cli_main.run(["rs1", "rs2", "--agent-mode", "--output", "-"]) == 15
    assert [label for label, _, _ in called] == ["batch.run"]
