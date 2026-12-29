"""The one place that reads an answer from the person at the terminal."""

from __future__ import annotations

import enum
import getpass
import sys


class PromptEnd(enum.Enum):
    """Why a prompt gave no answer. A caller must handle it: the type check refuses to use it as text."""

    INTERRUPTED = "Ctrl+C"
    END_OF_INPUT = "Ctrl+D, or input that ended"


def ask(prompt: str) -> str | PromptEnd:
    """Print `prompt` on stderr and read one answer, without the spaces around it.

    stdout stays free for the result of the command."""
    try:
        print(prompt, end="", file=sys.stderr, flush=True)  # noqa: T201
        return input().strip()
    except (KeyboardInterrupt, EOFError) as exc:
        return _ended(exc)


def ask_hidden(prompt: str) -> str | PromptEnd:
    """`ask` for a secret: the answer is not shown while it is typed.

    Piped input has no terminal to hide it on, so it is read like any other answer."""
    if sys.stdin is None or not sys.stdin.isatty():
        return ask(prompt)
    try:
        return getpass.getpass(prompt).strip()  # noqa: TID251 — the one prompt helper
    except (KeyboardInterrupt, EOFError) as exc:
        return _ended(exc)


def _ended(exc: BaseException) -> PromptEnd:
    print(file=sys.stderr, flush=True)  # noqa: T201 — ends the prompt line
    return PromptEnd.INTERRUPTED if isinstance(exc, KeyboardInterrupt) else PromptEnd.END_OF_INPUT


def confirm(message: str, *, assume_yes: bool = False) -> bool:
    """Ask the user to confirm. Returns True iff user types 'y'/'yes'.

    If `assume_yes` is True, returns True without prompting.
    If stdin is non-interactive (piped, CI), returns False without prompting
    (refuse to proceed when no human can answer). Ctrl+D means no. Ctrl+C ends
    the run, as it does everywhere else, so it raises KeyboardInterrupt."""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    answer = ask(f"{message} [y/N] ")
    if answer is PromptEnd.INTERRUPTED:
        raise KeyboardInterrupt
    return not isinstance(answer, PromptEnd) and answer.lower() in ("y", "yes")
