"""Notion client import guard + credential resolution.

Isolated in its own module so tests can patch a single function
(``_require_notion_client``) regardless of whether ``notion-client`` is
installed in the test environment.
"""

from __future__ import annotations

import os
import sys
from typing import Any


def _maybe_load_dotenv() -> None:
    """Load a ``.env`` file. ``python-dotenv`` is a required dependency.

    A file that cannot be read, or that is not UTF-8, is skipped with one
    warning, as the credential lookup does."""
    from dotenv import load_dotenv

    from aa_auto_sdr.core import notices

    try:
        load_dotenv()
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror or str(exc) if isinstance(exc, OSError) else "the file is not valid UTF-8"
        notices.say(
            "warning", f".env: could not read the file for the Notion variables: {reason}. The file was skipped."
        )


def _require_notion_client() -> Any:
    """Return the ``notion_client.Client`` class or exit 1 with install instructions."""
    try:
        from notion_client import Client

        return Client
    except ImportError:
        print(
            "Error: Notion output requires the notion extra.\nInstall it with: uv pip install 'aa-auto-sdr[notion]'",
            file=sys.stderr,
        )
        sys.exit(1)


def notion_request_errors() -> tuple[type[BaseException], ...]:
    """Exceptions a failed Notion request raises: HTTP error responses
    (``APIResponseError`` included), timeouts, and transport failures.

    Call only after ``_require_notion_client`` succeeded; the imports are
    deferred so the optional extra stays off the import path."""
    import httpx
    from notion_client.errors import HTTPResponseError, RequestTimeoutError

    return (HTTPResponseError, RequestTimeoutError, httpx.TransportError)


def resolve_notion_token() -> str:
    """Return ``NOTION_TOKEN``, or exit 1 if missing.

    Resolution order: environment variable → ``.env`` file → hard failure.

    Use this for commands that need a Notion token but do NOT create pages
    (e.g. ``--notion-repair-database``, ``--notion-prune-orphans``), which
    do not need ``NOTION_PARENT_PAGE_ID``.
    """
    _maybe_load_dotenv()

    token = os.environ.get("NOTION_TOKEN")
    if not token:
        print(
            "Error: NOTION_TOKEN is not set. Set it as an environment variable or add it to a .env file.",
            file=sys.stderr,
        )
        sys.exit(1)

    return token


def resolve_notion_credentials() -> tuple[str, str]:
    """Return ``(NOTION_TOKEN, NOTION_PARENT_PAGE_ID)``, or exit 1 if missing.

    Resolution order: environment variable → ``.env`` file → hard failure.
    """
    token = resolve_notion_token()

    parent_page_id = os.environ.get("NOTION_PARENT_PAGE_ID")
    if not parent_page_id:
        print(
            "Error: NOTION_PARENT_PAGE_ID is not set. Set it as an environment variable or add it to a .env file.",
            file=sys.stderr,
        )
        sys.exit(1)

    return token, parent_page_id


def resolve_notion_database_id(
    *,
    cli_override: str | None,
    disabled: bool,
) -> str | None:
    """Return the configured Notion registry database ID or ``None``.

    Resolution order:

    1. ``disabled=True`` short-circuits to ``None`` regardless of env / flag.
    2. ``cli_override`` (from ``--notion-registry-database``) wins over env.
    3. ``NOTION_REGISTRY_DATABASE_ID`` env var (or ``.env`` file).
    4. ``None`` — caller skips database upsert (v1.18.0 behavior).
    """
    if disabled:
        return None
    if cli_override:
        return cli_override
    _maybe_load_dotenv()
    return os.environ.get("NOTION_REGISTRY_DATABASE_ID") or None


def resolve_notion_company(cli_override: str | None, aa_company_id: str | None) -> str:
    """Return the Company value for the registry row.

    Precedence: ``--notion-company`` flag, then ``NOTION_REGISTRY_COMPANY``
    env (or .env), then the Adobe global company id (generate path only),
    else empty string.
    """
    if cli_override:
        return cli_override
    _maybe_load_dotenv()
    env = os.environ.get("NOTION_REGISTRY_COMPANY")
    if env:
        return env
    return aa_company_id or ""
