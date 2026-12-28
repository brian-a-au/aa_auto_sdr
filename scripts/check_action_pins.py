"""Check on GitHub that every pinned action is a commit of the version in its comment.

An annotated tag has a SHA of its own, which also has 40 digits. A pin to that
SHA works, but it is not the commit that a reviewer sees, and Dependabot does
not recognise it. The script asks `git ls-remote` for the tags of each action.

Exits 0 when every pin is right, 1 otherwise.

Usage: check_action_pins.py [WORKFLOW ...]"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
_USES = re.compile(r"^\s*(?:- )?uses:\s*([\w.-]+/[\w.-]+)[\w./-]*@([0-9a-f]{40})\s*#\s*(v[\w.]+)", re.MULTILINE)


def pins(text: str) -> set[tuple[str, str, str]]:
    """(repository, sha, version comment) of every pinned action."""
    return set(_USES.findall(text))


def ls_remote(repository: str) -> dict[str, str]:
    """Tag refs of a repository. `refs/tags/v1^{}` is the commit of an annotated tag."""
    command = ["git", "ls-remote", "--tags", f"https://github.com/{repository}"]
    for attempt in range(3):
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False, timeout=60)
        if result.returncode == 0:
            return {ref: sha for sha, ref in (line.split("\t") for line in result.stdout.splitlines())}
        time.sleep(5 * (attempt + 1))  # noqa: TID251 — waits for the network, not for a test
    raise RuntimeError(f"{' '.join(command)}: {result.stderr.strip()}")


def problem(pin: tuple[str, str, str], refs: dict[str, str]) -> str | None:
    repository, sha, version = pin
    # The commit of each tag: the peeled line of an annotated tag, else the tag's own line.
    commits = {ref: refs.get(f"{ref}^{{}}", value) for ref, value in refs.items() if not ref.endswith("^{}")}
    # `# v7` may stand for any v7.x.y, since a major tag moves.
    tags = [ref for ref in commits if re.fullmatch(rf"refs/tags/{re.escape(version)}(\.\d+)*", ref)]
    if any(commits[ref] == sha for ref in tags):
        return None
    if sha in refs.values() and sha not in commits.values():
        return f"{repository}@{sha} is a tag object. Pin the commit: git ls-remote ... 'refs/tags/{version}^{{}}'"
    return f"{repository}@{sha} is not the commit of a {version} tag"


def main(argv: list[str], refs_of: Callable[[str], dict[str, str]] = ls_remote) -> int:
    files = [Path(name) for name in argv] or sorted(WORKFLOWS.glob("*.y*ml"))
    found = sorted(set().union(*(pins(path.read_text(encoding="utf-8")) for path in files)))
    if not found:
        print("error: no pinned action found", file=sys.stderr)
        return 1
    repositories = sorted({repository for repository, _, _ in found})
    with ThreadPoolExecutor(max_workers=8) as pool:
        refs = dict(zip(repositories, pool.map(refs_of, repositories), strict=True))
    bad = [text for pin in found if (text := problem(pin, refs[pin[0]]))]
    for text in bad:
        print(f"error: {text}", file=sys.stderr)
    if not bad:
        print(f"{len(found)} pinned actions are commits of the named version")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
