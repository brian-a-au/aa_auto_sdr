"""One-line notices and warnings on stderr, each printed once per run.

A notice or a warning is one line on stderr. It never goes to stdout, and it
never changes the exit code, so machine output on stdout stays clean. The same
line is printed once per run, however many times the lookup runs (watch
mode and batch runs look the credential up more than once).
"""

from __future__ import annotations

import sys

_printed: set[str] = set()


def say(kind: str, message: str, *, code: str | None = None) -> None:
    """Print `<kind>: <message>` on stderr, unless this run already printed it.

    With a code, the line is `Notice [code]: message`, the form of the
    credentials standard. A tool that runs this one as a child process can
    find such a line in its stderr and show it."""
    line = f"{kind.capitalize()} [{code}]: {message}" if code else f"{kind}: {message}"
    if line in _printed:
        return
    _printed.add(line)
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def reset() -> None:
    """Forget what was printed. Each CLI run starts with this, and so does each test."""
    _printed.clear()
