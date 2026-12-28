"""Notion client import guard + credential resolution.

Isolated in its own module so tests can patch a single function
(``_require_notion_client``) regardless of whether ``notion-client`` is
installed in the test environment.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any


def _dotenv_settings() -> dict[str, str]:
    """The values in `.env` in the working folder.

    The file is read as a source of its own, as the Adobe credential lookup
    reads it. Parent folders are not searched, the file is not loaded into
    the environment, and each value is read as written, with no `${NAME}`
    filled in. A file that cannot be read, or that is not UTF-8, is skipped
    with one warning, which is printed once per run."""
    import dotenv

    from aa_auto_sdr.core import notices

    path = os.path.join(os.getcwd(), ".env")
    if not os.path.isfile(path):
        return {}
    try:
        raw = dotenv.dotenv_values(path, interpolate=False, encoding="utf-8-sig")  # noqa: TID251 — loads nothing
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror or str(exc) if isinstance(exc, OSError) else "the file is not valid UTF-8"
        notices.say(
            "warning", f".env: could not read the file for the Notion variables: {reason}. The file was skipped."
        )
        return {}
    return {name: value for name, value in raw.items() if value is not None}


def _setting(name: str) -> str | None:
    """A Notion setting: the environment variable, else the value in `.env`. Empty counts as not set."""
    return os.environ.get(name) or _dotenv_settings().get(name) or None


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
    """Exceptions a failed Notion request raises: every error of the client and
    of httpx, an error of the system, and a reply that is not JSON, e.g. the
    login page of a proxy.

    Call only after ``_require_notion_client`` succeeded; the imports are
    deferred so the optional extra stays off the import path."""
    import httpx
    from notion_client.errors import NotionClientErrorBase

    return (NotionClientErrorBase, httpx.HTTPError, OSError, json.JSONDecodeError)


def resolve_notion_token() -> str:
    """Return ``NOTION_TOKEN``, or exit 1 if missing.

    Resolution order: environment variable, then ``.env`` in the working
    folder, then a hard failure.

    Use this for commands that need a Notion token but do NOT create pages
    (e.g. ``--notion-repair-database``, ``--notion-prune-orphans``), which
    do not need ``NOTION_PARENT_PAGE_ID``.
    """
    token = _setting("NOTION_TOKEN")
    if not token:
        print(
            "Error: NOTION_TOKEN is not set. Set it as an environment variable or add it to a .env file.",
            file=sys.stderr,
        )
        sys.exit(1)

    return token


def resolve_notion_credentials() -> tuple[str, str]:
    """Return ``(NOTION_TOKEN, NOTION_PARENT_PAGE_ID)``, or exit 1 if missing.

    Resolution order: environment variable, then ``.env`` in the working
    folder, then a hard failure.
    """
    token = resolve_notion_token()

    parent_page_id = _setting("NOTION_PARENT_PAGE_ID")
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
    3. ``NOTION_REGISTRY_DATABASE_ID`` env var, then ``.env`` in the working folder.
    4. ``None`` — caller skips database upsert (v1.18.0 behavior).
    """
    if disabled:
        return None
    if cli_override:
        return cli_override
    return _setting("NOTION_REGISTRY_DATABASE_ID")


def resolve_notion_company(cli_override: str | None, aa_company_id: str | None) -> str:
    """Return the Company value for the registry row.

    Precedence: ``--notion-company`` flag, then ``NOTION_REGISTRY_COMPANY``
    env (or .env), then the Adobe global company id (generate path only),
    else empty string.
    """
    if cli_override:
        return cli_override
    env = _setting("NOTION_REGISTRY_COMPANY")
    if env:
        return env
    return aa_company_id or ""
