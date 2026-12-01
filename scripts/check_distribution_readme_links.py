"""Reject repository-relative links in built distribution descriptions.

The description is parsed as CommonMark with markdown-it-py, as PyPI renders
it, so code blocks, code spans and escaped brackets hold no link. Raw HTML is
read for ``href`` and ``src``. The script reads local files only.
"""

from __future__ import annotations

import argparse
import sys
import tarfile
import zipfile
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from markdown_it import MarkdownIt


class _HTMLLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.targets: list[str] = []

    def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.targets.extend(value for name, value in attrs if name in {"href", "src"} and value)

    handle_startendtag = handle_starttag


def _description_from_metadata(metadata: bytes, artifact: Path) -> str:
    message = BytesParser(policy=policy.default).parsebytes(metadata)
    content_type = message.get("Description-Content-Type", "")
    if not content_type.lower().startswith("text/markdown"):
        raise ValueError(f"{artifact}: Description-Content-Type is not text/markdown")

    payload = message.get_payload(decode=True)
    if not isinstance(payload, bytes):
        raise ValueError(f"{artifact}: package description is missing")
    description = payload.decode("utf-8")
    if not description.strip():
        raise ValueError(f"{artifact}: package description is missing")
    return description


def _read_wheel(path: Path) -> bytes:
    with zipfile.ZipFile(path) as archive:
        candidates = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(candidates) != 1:
            raise ValueError(f"{path}: expected one .dist-info/METADATA file, found {len(candidates)}")
        return archive.read(candidates[0])


def _read_sdist(path: Path) -> bytes:
    with tarfile.open(path, "r:*") as archive:
        candidates = [
            member for member in archive.getmembers() if member.isfile() and member.name.endswith("/PKG-INFO")
        ]
        if len(candidates) != 1:
            raise ValueError(f"{path}: expected one top-level PKG-INFO file, found {len(candidates)}")
        extracted = archive.extractfile(candidates[0])
        if extracted is None:
            raise ValueError(f"{path}: could not read PKG-INFO")
        return extracted.read()


def read_description(path: Path) -> str:
    if path.suffix == ".whl":
        metadata = _read_wheel(path)
    elif path.name.endswith((".tar.gz", ".tar.bz2", ".tar.xz")):
        metadata = _read_sdist(path)
    else:
        raise ValueError(f"{path}: unsupported distribution type")
    return _description_from_metadata(metadata, path)


def _html_targets(html: str) -> list[str]:
    parser = _HTMLLinkParser()
    parser.feed(html)
    parser.close()
    return parser.targets


def _targets(description: str) -> list[str]:
    """Return every link, image and raw HTML target that PyPI would render."""
    targets: list[str] = []

    def walk(tokens) -> None:
        for token in tokens:
            if token.type == "link_open":
                targets.append(str(token.attrGet("href") or ""))
            elif token.type == "image":
                targets.append(str(token.attrGet("src") or ""))
            elif token.type in {"html_block", "html_inline"}:
                targets.extend(_html_targets(token.content))
            if token.children:
                walk(token.children)

    parser = MarkdownIt("commonmark").enable("table").enable("strikethrough")
    # Keep every target as written. By default markdown-it drops a link with
    # a scheme such as `file:` and percent-encodes the rest, which would hide
    # a target from the rule below or change how it is reported.
    parser.validateLink = lambda _url: True
    parser.normalizeLink = lambda url: url
    walk(parser.parse(description))
    return targets


def _is_pypi_safe_target(target: str) -> bool:
    if target.startswith("#"):
        return True

    parsed = urlsplit(target)
    if parsed.scheme in {"http", "https"}:
        return bool(parsed.netloc)
    if parsed.scheme == "mailto":
        return bool(parsed.path)
    return not parsed.scheme and bool(parsed.netloc)


def relative_targets(description: str) -> list[str]:
    return sorted({target for target in _targets(description) if not _is_pypi_safe_target(target)})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", nargs="+", type=Path, help="Built wheel and sdist paths")
    args = parser.parse_args(argv)

    try:
        descriptions = {artifact: read_description(artifact) for artifact in args.artifacts}
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    failed = False
    for artifact, description in descriptions.items():
        targets = relative_targets(description)
        if targets:
            failed = True
            print(
                f"error: {artifact}: unsafe or repository-relative README targets are not PyPI-safe:",
                file=sys.stderr,
            )
            for target in targets:
                print(f"  - {target}", file=sys.stderr)

    unique_descriptions = set(descriptions.values())
    if len(unique_descriptions) != 1:
        failed = True
        print("error: wheel and sdist package descriptions differ", file=sys.stderr)

    if failed:
        return 1

    print(f"distribution README links OK: {len(descriptions)} artifact(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
