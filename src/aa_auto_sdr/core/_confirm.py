"""The one place that reads an answer from the person at the terminal."""

from __future__ import annotations

import enum
import getpass
import sys


class PromptEnd(enum.Enum):
    """Why a prompt gave no answer. A caller must handle it: the type check refuses to use it as text."""

    INTERRUPTED = "Ctrl+C"
    END_OF_INPUT = "Ctrl+D, or input that ended"


def ask(prompt: str, *, hidden: bool = False) -> str | PromptEnd:
    """Print `prompt` on stderr and read one answer, without the spaces around it.

    stdout stays free for the result of the command. With `hidden`, the answer
    is not shown while it is typed. Piped input has no terminal to hide it on,
    so it is read like any other answer."""
    try:
        if hidden and sys.stdin is not None and sys.stdin.isatty():
            return getpass.getpass(prompt).strip()  # noqa: TID251 — the one prompt helper
        print(prompt, end="", file=sys.stderr, flush=True)  # noqa: T201
        return input().strip()
    except KeyboardInterrupt:
        end = PromptEnd.INTERRUPTED
    except EOFError:
        end = PromptEnd.END_OF_INPUT
    print(file=sys.stderr, flush=True)  # noqa: T201 — ends the prompt line
    return end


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
