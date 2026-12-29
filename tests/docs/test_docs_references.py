"""Everything the docs point to is there: files, headings, and names from the code."""

from __future__ import annotations

import ast
import functools
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.docs._markdown import (
    CONTRIBUTOR_DOCS,
    ROOT,
    USER_DOCS,
    all_docs,
    anchors,
    code,
    links,
    read,
    rel,
    repo_files,
    slug,
)

_OUR_REPO = re.compile(r"https://github\.com/brian-a-au/aa_auto_sdr/(?:blob|tree)/main/?")

# Names in backticks that belong to somebody else, or that are examples.
NOT_IN_SOURCE = {
    "cja_auto_sdr": "the sister project",
    "ossie_portability": "an input of sdr-grader",
    "NOT_EVALUATED": "a value of cja_auto_sdr",
    "FrozenInstanceError": "an exception of the standard library",
    "GITHUB_TOKEN": "set by GitHub Actions",
    "workflow_run": "an event of GitHub Actions",
    "standards/dependabot-v1.md": "a file of another repository",
    "sync_dependabot.py": "a file of another repository",
    "page_name": "an example of a case style",
    "PageName": "an example of a case style",
    "YYYYMMDD_HHMMSS": "a date pattern",
    "id_token": "a credential form that the tool does not redact",
    "refresh_token": "a credential form that the tool does not redact",
    "jwt_token": "a credential form that the tool does not redact",
    "vrs_expansion_fallback": "an old log event, in the history table",
    "ABS": "part of a formula summary",
    "ROUND": "part of a formula summary",
    "CEIL": "part of a formula summary",
    "FLOOR": "part of a formula summary",
    "getSegment": "an SDK method that the tool does not call",
    "getCalculatedMetric": "an SDK method that the tool does not call",
    "get_oauth_token_and_expiry_for_config": "an SDK method",
    "AdobeRequest": "an SDK class",
    "NaN": "a value",
    "_v2": "an example of a version suffix",
    ".git/index.lock": "a file that git makes",
    "urllib3": "a dependency of the SDK",
}


# --- links ------------------------------------------------------------------


def _is_in_repo(name: str) -> bool:
    return name in ("", ".") or name in repo_files() or any(f.startswith(name.rstrip("/") + "/") for f in repo_files())


def broken_link(page: Path, target: str) -> str | None:
    """Why a link inside the repository leads nowhere. None for a good link and for another site."""
    if ours := _OUR_REPO.match(target):
        folder, target = ROOT, target[ours.end() :]
    elif re.match(r"[a-z]+:", target):
        return None
    else:
        folder = page.parent
    name, _, anchor = target.partition("#")
    file = (folder / name).resolve() if name or (folder == ROOT and ours) else page
    if file != page and not (file.is_relative_to(ROOT) and _is_in_repo(file.relative_to(ROOT).as_posix())):
        return f"{name} is not a file of the repository"
    if anchor and file.suffix == ".md" and anchor not in anchors(file):
        return f"{rel(file)} has no heading #{anchor}"
    return None


def test_links_lead_to_a_tracked_file_and_an_existing_heading() -> None:
    found = [(path, line, target) for path in all_docs() for line, target in links(path)]
    assert len(found) > 100, "no links found: the reader in _markdown.py is broken"
    problems = [f"{rel(p)}:{n}: {t}: {why}" for p, n, t in found if (why := broken_link(p, t))]
    assert not problems, "Broken links (a git-ignored file is missing for every other reader):\n" + "\n".join(problems)


def test_a_broken_link_is_reported() -> None:
    page = ROOT / "docs" / "CLI_REFERENCE.md"
    assert broken_link(page, "NO_SUCH_PAGE.md")
    assert broken_link(page, "superpowers/specs/design.md")
    assert broken_link(page, "#no-such-heading")
    assert broken_link(page, "../AGENTS.md#retry-budget")
    assert broken_link(page, "https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/GONE.md")
    assert broken_link(page, "../AGENTS.md#exit-codes") is None
    assert (
        broken_link(page, "https://github.com/brian-a-au/aa_auto_sdr/blob/main/docs/CLI_REFERENCE.md#exit-codes")
        is None
    )


_SECTION_BY_NAME = re.compile(r"""\.md`?(?:\]\([^)#]*\))?[\s,]*\(?(?:section\s|under\s|§\s?)?["“][A-Z][^"”]+["”]""")


def sections_named_without_link(text: str) -> list[str]:
    """Phrases such as: see `AGENTS.md` "Retry Budget". Nothing can check them, so a rename breaks them."""
    return [f"{text.count(chr(10), 0, m.start()) + 1}: {m[0]}" for m in _SECTION_BY_NAME.finditer(text)]


def test_a_section_of_another_page_is_named_with_a_link() -> None:
    problems = [f"{rel(path)}:{p}" for path in USER_DOCS for p in sections_named_without_link(read(path))]
    assert not problems, "Link to the heading, e.g. [Exit codes](AGENTS.md#exit-codes):\n" + "\n".join(problems)
    assert sections_named_without_link('See [`AGENTS.md`](../AGENTS.md) "Retry Budget" for the math.')
    assert sections_named_without_link('See `docs/OUTPUT_FORMATS.md`\n("Definition summaries").')
    assert not sections_named_without_link("See [Exit codes](AGENTS.md#exit-codes).")


# --- names from the code ----------------------------------------------------


@functools.cache
def _source() -> tuple[frozenset[str], tuple[tuple[str, str], ...]]:
    """All words of the code in src/, and all of its comments and docstrings with their place."""
    words, prose = set[str](), []
    for path in sorted((ROOT / "src").rglob("*.py")):
        docstrings = {
            node.body[0].lineno
            for node in ast.walk(ast.parse(read(path)))
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and ast.get_docstring(node) is not None
        }
        with path.open("rb") as handle:
            for token in tokenize.tokenize(handle.readline):
                is_docstring = token.type == tokenize.STRING and token.start[0] in docstrings
                if token.type == tokenize.COMMENT or is_docstring:
                    prose.append((f"{rel(path)}:{token.start[0]}", token.string))
                elif token.type != tokenize.ENCODING:
                    words.update(re.findall(r"\w+", token.string))
    return frozenset(words | {path.stem for path in (ROOT / "src").rglob("*.py")}), tuple(prose)


@functools.cache
def _defined_in_tests() -> frozenset[str]:
    """Constants and functions of the test suite, which contributor docs may name."""
    names = set[str]()
    for path in (ROOT / "tests").rglob("*.py"):
        names.update(re.findall(r"^(?:def |class )?(\w+)(?:\(|:| =)", read(path), re.MULTILINE))
    return frozenset(names)


_FILE = re.compile(r"(?:\./)?([\w.-]+(?:/[\w.*-]+)*\.(?:py|md|yml|toml|lock))(?:::(\w+))?")
_NAME = re.compile(r"(?:\w+\.)*\w+(?:\(.*\))?")
# snake_case, CamelCase, UPPER_CASE with an underscore. A plain word is not enough to tell.
_LOOKS_LIKE_CODE = re.compile(
    r"_*[a-z0-9]+(?:_[a-z0-9]+)+|_[A-Za-z]\w+|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+|[A-Z]+(?:_[A-Z]+)+"
)


def missing_names(span: str, used: set[str] | None = None) -> list[str]:
    """The parts of a span of code that name nothing in the repository."""
    span, files = span.strip(), repo_files()
    if any(name == span or name.endswith("/" + span) for name in files):
        return []
    if file := _FILE.fullmatch(span):
        found = [f for f in files if f == file[1] or f.endswith("/" + file[1])]
        missing = [] if found or "*" in file[1] else [file[1]]
        if found and file[2] and not any(re.search(rf"\b{file[2]}\b", read(ROOT / f)) for f in found):
            missing = [span]
    elif _NAME.fullmatch(span):
        parts, called = span.split("(")[0].split("."), span.endswith(")")
        named = [part for part in parts if _LOOKS_LIKE_CODE.fullmatch(part) or called]
        missing = [part for part in named if part not in _source()[0] and part not in _defined_in_tests()]
    else:
        return []
    if used is not None:
        used.update(missing)
    return [name for name in missing if name not in NOT_IN_SOURCE and name != "aa_auto_sdr"]


def _spans() -> Iterator[tuple[str, str]]:
    for path in USER_DOCS + CONTRIBUTOR_DOCS:
        yield from ((block.where, block.text) for block in code(path) if block.lang is None)
    for where, text in _source()[1]:
        for match in re.finditer(r"``([^`]+)``|(?<!`)`([^`\n]+)`(?!`)", text):
            yield where, match[1] or match[2]


def test_names_in_backticks_exist() -> None:
    used, problems, spans = set[str](), [], list(_spans())
    assert len(spans) > 3000, "no spans of code found: the reader in _markdown.py is broken"
    for where, span in spans:
        problems += [f"{where}: `{span}`: no {name}" for name in missing_names(span, used)]
    assert not problems, (
        "These names are in no file of the repository. Use the present name. For a name that is not ours, "
        "add it to NOT_IN_SOURCE:\n" + "\n".join(problems)
    )
    assert not set(NOT_IN_SOURCE) - used, f"remove from NOT_IN_SOURCE: {sorted(set(NOT_IN_SOURCE) - used)}"


def test_a_missing_name_is_reported() -> None:
    assert missing_names("ReportSuiteDiff")
    assert missing_names("_classify_transient_sdk_call")
    assert missing_names("cli/commands/notion_create_database.py")
    assert missing_names("api/fetch.py::no_such_function")
    assert missing_names("SdrDocument.from_payload()")
    assert not missing_names("SdrDocument")
    assert not missing_names("core/exit_codes.py")
    assert not missing_names("demo.prod")


def test_file_trees_name_existing_files() -> None:
    problems, seen = [], 0
    for block in (block for path in USER_DOCS + CONTRIBUTOR_DOCS for block in code(path) if "├──" in block.text):
        for name in re.findall(r"[\w./-]+\.(?:py|md|toml|lock|example)\b", block.text):
            seen += 1
            if not any(f == name or f.endswith("/" + name) for f in repo_files()):
                problems.append(f"{block.where}: {name}")
    assert seen > 40, "the project tree in CONTRIBUTING.md was not found"
    assert not problems, "The file tree names files that do not exist:\n" + "\n".join(problems)


# --- wording ----------------------------------------------------------------


_ADDED_IN = re.compile(
    r"\b(?:added|introduced|new|available|shipped|as of|since|starting) (?:in |with |from )?v?1\.\d+(?:\.\d+)?\b",
    re.IGNORECASE,
)


@pytest.mark.parametrize("path", USER_DOCS, ids=rel)
def test_docs_do_not_say_in_which_version_a_feature_came(path: Path) -> None:
    """CLAUDE.md: a feature is part of the tool once it ships. CHANGELOG.md says when."""
    problems = [
        f"{rel(path)}:{n}: {m[0]}" for n, line in enumerate(read(path).split("\n"), 1) if (m := _ADDED_IN.search(line))
    ]
    assert not problems, "Say what the tool does, and leave the version to CHANGELOG.md:\n" + "\n".join(problems)


def test_slug_is_the_anchor_of_github() -> None:
    assert slug("Capture scope (`collected_components`)") == "capture-scope-collected_components"
    assert slug("The company check, and exit codes 11 & 12") == "the-company-check-and-exit-codes-11--12"
