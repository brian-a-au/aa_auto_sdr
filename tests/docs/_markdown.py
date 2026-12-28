"""Read the Markdown docs of the repository: code, commands, links, headings and check markers.

Markdown is parsed with markdown-it-py, as GitHub does it, and not with regular expressions."""

from __future__ import annotations

import functools
import itertools
import re
import shlex
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token

ROOT = Path(__file__).resolve().parents[2]
# Docs that say how the tool works now. A new file in docs/ is included at once.
USER_DOCS = [ROOT / "README.md", ROOT / "AGENTS.md", *sorted((ROOT / "docs").glob("*.md"))]
CONTRIBUTOR_DOCS = [ROOT / "CLAUDE.md", ROOT / "CONTRIBUTING.md", ROOT / "RELEASING.md"]
# What a placeholder in an example stands for. An unknown one fails the test that reads it.
NUMBERS = {
    w: n
    for n, w in enumerate(
        ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
    )
}

PLACEHOLDERS = {
    r"(?i)[\w-]*rsid[\w-]*|IDENTIFIER": "demo.prod",
    r"a|b|path|PATH|FILE|file|snapshot|token|TOKEN|source|target": "x.json",
    r"name|NAME|profile": "prod",
    r"ts|timestamp": "2026-01-02T03-04-05+00-00",
    r"CODE": "0",
    r"duration|DURATION": "1h",
    r"ref": "HEAD",
}
METAVARS = {"N": "1", "CODE": "0", "DURATION": "1h"}
_COMMAND_NAMES = {"aa_auto_sdr", "aa-auto-sdr"}
# The word before the name shows that the name is a folder or a package, not a command.
_NOT_A_COMMAND_AFTER = {"cd", "clone", "install", "upgrade", "uninstall", "show", "add", "--package"}
_OPERATORS = re.compile(r"[|&;<>()]+")


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name


@functools.cache
def repo_files() -> frozenset[str]:
    """Every file of the repository that git tracks or would add. Ignored files are not there for other readers."""
    git = ["git", "ls-files", "--cached", "--others", "--exclude-standard"]
    return frozenset(
        subprocess.run(git, cwd=ROOT, capture_output=True, encoding="utf-8", check=True).stdout.split("\n")
    )


def all_docs() -> list[Path]:
    return [ROOT / name for name in sorted(repo_files()) if name.endswith(".md") and (ROOT / name).exists()]


@functools.cache
def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@functools.cache
def tokens(path: Path) -> tuple[Token, ...]:
    return tuple(MarkdownIt("commonmark").enable("table").parse(read(path)))


@dataclass(frozen=True)
class Code:
    """A fenced block, or one span of inline code (`lang` is None)."""

    path: Path
    line: int
    text: str
    lang: str | None = None

    @property
    def where(self) -> str:
        return f"{rel(self.path)}:{self.line}"


def code(path: Path) -> Iterator[Code]:
    """Every fenced block and every span of inline code of a page."""
    line = 0
    for token in tokens(path):
        line = token.map[0] + 1 if token.map else line
        if token.type in ("fence", "code_block"):
            yield Code(path, line + (token.type == "fence"), token.content, token.info.strip().split(" ")[0])
        for child in token.children or ():
            if child.type == "code_inline":
                yield Code(path, line, child.content)


@dataclass(frozen=True)
class Command:
    """One documented run of the tool: the arguments, and the jq filter that reads its output."""

    where: str
    text: str
    argv: tuple[str, ...]
    jq: str | None = None


def fill_placeholders(text: str) -> str:
    """Turn a usage line such as `[--format a|b] <RSID>` into one that can run."""

    def value(match: re.Match[str]) -> str:
        for names, replacement in PLACEHOLDERS.items():
            if re.fullmatch(names, match[1]):
                return replacement
        raise ValueError(f"unknown placeholder <{match[1]}>: add it to PLACEHOLDERS in tests/docs/_markdown.py")

    # ` | --x` gives a choice between options, since a shell pipe is never followed by an option.
    text = re.sub(r" \| --[^|()\[\]]*(?=[|\]]|$)|\| --[^|()\[\]]*(?=[()])", "", text)
    text = re.sub(r"(?<!\$)\((--[^()]*)\)", r"\1", text)
    # An option in square brackets is optional, so it must be valid too.
    text = re.sub(r"\[((?:--|<)[^\[\]]*)\]", r"\1", text)
    text = re.sub(r"\$\{\{.*?\}\}|\$[A-Z_]+\b", "demo.prod", text).replace("$profile", "prod")
    text = re.sub(r"<([\w-]+)(?:\.\.\.)?>", value, text)
    text = re.sub(r"(?<=\s)\.\.\.(?=\s|$)", "demo.prod", text).replace("...", "").replace("…", "x")
    text = re.sub(r"(?<= )(N|CODE|DURATION)(?=\s|$)", lambda m: METAVARS[m[1]], text)
    text = re.sub(r"\{([\w-]+)(?:,[\w-]+)+\}", r"\1", text)  # {json,csv}
    return re.sub(r"(?<=[\w-])(?:\|[\w./-]+)+", "", text)  # json|csv


def commands_in(text: str, where: str) -> Iterator[Command]:
    """The runs of the tool in one shell line."""
    while inner := re.search(r"\$\(([^()]*)\)", text):
        yield from commands_in(inner[1], where)
        text = text.replace(inner[0], "demo.prod")
    if not any(name in text for name in _COMMAND_NAMES):
        return
    lexer = shlex.shlex(fill_placeholders(text), posix=True, punctuation_chars="|&;<>()")
    lexer.whitespace_split, lexer.commenters = True, "#"
    parts: list[list[str]] = [[]]
    operators: list[str] = []
    for word in lexer:
        if _OPERATORS.fullmatch(word):
            operators.append(word)
            parts.append([])
        else:
            parts[-1].append(word)
    for i, part in enumerate(parts):
        for word in part:
            if " " in word:  # a scheduler that takes the whole command as one argument
                yield from commands_in(word, where)
        start = next((k for k, word in enumerate(part) if word in _COMMAND_NAMES), None)
        if start is None or (start and part[start - 1] in _NOT_A_COMMAND_AFTER):
            continue
        after = parts[i + 1] if i < len(operators) and operators[i] == "|" else []
        jq = next((w for w in after[1:] if not w.startswith("-")), None) if after[:1] == ["jq"] else None
        yield Command(where, text.strip(), tuple(part[start + 1 :]), jq)


def commands(path: Path) -> list[Command]:
    """Every run of the tool that a page shows, in a fenced block or as inline code."""
    found: list[Command] = []
    for block in code(path):
        if block.lang is None:
            if re.match(r"(uv run |uvx )?aa[_-]auto[_-]sdr\s", block.text):
                found += commands_in(block.text.replace("\\|", "|"), block.where)
            continue
        if not any(name in block.text for name in _COMMAND_NAMES):
            continue
        # A backslash (bash), a backtick (PowerShell) or a caret (cmd) continues a line.
        joined = re.sub(r"[ \t]*[\\`^]\n\s*", lambda m: " " + "\0" * m[0].count("\n"), block.text)
        line = block.line
        for text in joined.split("\n"):
            found += commands_in(text.replace("\0", ""), f"{rel(path)}:{line}")
            line += 1 + text.count("\0")
    return found


def slug(heading: str) -> str:
    """The anchor that GitHub makes from a heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


@functools.cache
def anchors(path: Path) -> frozenset[str]:
    seen: dict[str, int] = {}
    found = set(re.findall(r"<a (?:id|name)=\"([^\"]+)\"", read(path)))
    page = tokens(path)
    for opening, inline in itertools.pairwise(page):
        if opening.type == "heading_open":
            text = "".join(c.content for c in inline.children or () if c.type in ("text", "code_inline"))
            base = slug(text)
            found.add(f"{base}-{seen[base]}" if base in seen else base)
            seen[base] = seen.get(base, 0) + 1
    return frozenset(found)


def links(path: Path) -> Iterator[tuple[int, str]]:
    line = 0
    for token in tokens(path):
        line = token.map[0] + 1 if token.map else line
        for child in token.children or ():
            target = child.attrGet("href") if child.type == "link_open" else child.attrGet("src")
            if target:
                yield line, str(target)


@dataclass
class Marked:
    """What a `<!-- check: name -->` comment is about: the next table, list, paragraph or fenced block.

    A comment inside a table cell or a list item is about that cell or item."""

    path: Path
    line: int
    name: str
    text: str = ""  # Markdown source of the block
    rows: list[list[str]] = field(default_factory=list)  # cells of a table, without its header

    @property
    def where(self) -> str:
        return f"{rel(self.path)}:{self.line}"

    @property
    def words(self) -> set[str]:
        """Everything in backticks."""
        return set(re.findall(r"`([^`]+)`", self.text))


_MARKER = re.compile(r"<!--\s*check:\s*(.*?)\s*-->")


def marked_blocks(path: Path) -> list[Marked]:
    found: list[Marked] = []
    source, page = read(path).split("\n"), tokens(path)
    for i, token in enumerate(page):
        marker = _MARKER.search(token.content) if token.type in ("html_block", "inline") else None
        if not marker:
            continue
        if token.type == "inline":  # inside a table cell or a list item, the comment is about that text
            found.append(Marked(path, token.map[0] + 1 if token.map else 0, marker[1], token.content))
            continue
        following = page[i + 1] if i + 1 < len(page) else None
        block = Marked(path, token.map[0] + 1 if token.map else 0, marker[1])
        if following is not None and following.map and following.type != "heading_open":
            start, end = following.map
            block.text = following.content if following.type == "fence" else "\n".join(source[start:end])
            if following.type == "table_open":
                block.rows = table_rows(source[start:end])
        found.append(block)
    return found


def table_rows(lines: list[str]) -> list[list[str]]:
    cells = [re.split(r"(?<!\\)\|", line.strip().strip("|")) for line in lines if line.strip()]
    return [[cell.strip().replace("\\|", "|") for cell in row] for row in cells[2:]]
