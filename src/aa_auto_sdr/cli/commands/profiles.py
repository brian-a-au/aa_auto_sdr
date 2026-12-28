"""--profile-list / --profile-test / --profile-show / --profile-import handlers."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path

from aa_auto_sdr.api.resilience import RetryPolicy
from aa_auto_sdr.api.sign_in import NOT_RUN, StepResult, request_token
from aa_auto_sdr.core import credentials, notices, profiles
from aa_auto_sdr.core.exceptions import (
    ApiError,
    AuthError,
    ConfigError,
    NoAccessTokenError,
    NoCompanyAccessError,
    ProductCheckFailedError,
)
from aa_auto_sdr.core.exit_codes import ExitCode
from aa_auto_sdr.core.json_io import read_json
from aa_auto_sdr.core.version import __version__
from aa_auto_sdr.snapshot.store import list_snapshots

logger = logging.getLogger(__name__)


def list_run(
    *,
    format_name: str | None = None,
    base: Path | None = None,
) -> int:
    """List profile names. Format: table (default) or json."""
    started_ms = time.monotonic()
    logger.info("command_start command=profile_list", extra={"command": "profile_list"})
    exit_code = ExitCode.GENERIC.value
    try:
        names = profiles.list_profiles(base=base)
        fmt = format_name or "table"
        if fmt == "json":
            print(json.dumps(names, sort_keys=True, indent=2))
        elif fmt == "table":
            if not names:
                print("(no profiles)")
            else:
                print("PROFILE")
                for n in names:
                    print(f"  {n}")
        else:
            print(
                f"error: --profile-list format must be json|table (got '{fmt}')",
                flush=True,
                file=sys.stderr,
            )
            exit_code = ExitCode.OUTPUT.value
            return exit_code
        exit_code = ExitCode.OK.value
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=profile_list exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "profile_list",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


LIVE_TEST_SCHEMA = "adobe-credentials/v1/live-test"


SIGN_IN_AGAIN_FAILED = "The tool could not sign in again for the company check."


def _company_check(
    creds: credentials.Credentials, retry_policy: RetryPolicy | None
) -> tuple[StepResult, str | None, int, str]:
    """The second result of the live test: the call to Analytics discovery for the company.

    The company check reads the HTTP status of discovery. 401 and 403 are
    `no_product_access`, and so is an answer with no company. A lasting 429
    or 5xx, another status and an answer that cannot be read are
    `product_check_failed`. No answer is `unreachable`.

    The SDK asks Adobe's sign-in service for a token again during this step.
    When that fails, the result is `unreachable` if no answer came, and
    `product_check_failed` otherwise, with a message that says the tool could
    not sign in again. Any other failure with an answer, or with no known
    cause, is `product_check_failed` too.

    Returns the result, the company ID, the exit code and the label of the
    old `FAIL [...]` line."""

    def shown(exc: Exception) -> str:
        # The SDK can repeat the request in its error, so the message goes to
        # stdout with the secret removed and the client ID masked. The text
        # from the SDK in it is already cut to 200 characters.
        return credentials.scrub(str(exc), creds)

    def again(exc: Exception) -> str:
        return f"{SIGN_IN_AGAIN_FAILED} {shown(exc)}"

    try:
        from aa_auto_sdr.api.client import AaClient

        client = AaClient.from_credentials(creds, retry_policy=retry_policy)
    except NoCompanyAccessError as exc:
        return StepResult(False, "no_product_access", shown(exc)), None, ExitCode.AUTH.value, "auth"
    except NoAccessTokenError as exc:
        # Adobe answered the second sign-in, but with no token.
        return StepResult(False, "product_check_failed", again(exc)), None, ExitCode.API.value, "api"
    except AuthError as exc:
        return StepResult(False, "unreachable", shown(exc)), None, ExitCode.AUTH.value, "auth"
    except ProductCheckFailedError as exc:
        # Analytics answered, but the answer shows neither access nor missing access.
        return StepResult(False, "product_check_failed", shown(exc)), None, ExitCode.API.value, "api"
    except ApiError as exc:
        message = again(exc) if exc.in_sign_in else shown(exc)
        # `unreachable` only when no answer came, e.g., the connection failed
        # after the bootstrap's retries.
        code = "unreachable" if exc.no_answer else "product_check_failed"
        return StepResult(False, code, message), None, ExitCode.API.value, "api"
    return StepResult(True), client.company_id, ExitCode.OK.value, ""


def _step_line(label: str, step: StepResult) -> str:
    if step.ok is None:
        return f"{label}: not run"
    if step.ok:
        return f"{label}: ok"
    return f"{label}: FAIL [{step.code}] {step.message}"


def test_run(
    name: str,
    *,
    base: Path | None = None,  # noqa: PT028 — not a pytest test, naming collision is unavoidable
    retry_policy: RetryPolicy | None = None,  # noqa: PT028
    format_name: str | None = None,  # noqa: PT028
) -> int:
    """Test a profile against Adobe and report two results.

    The first result is sign-in: one token request to Adobe's sign-in service.
    The second is the company check: an OAuth + discovery round trip
    through the SDK, which reads the HTTP status of discovery. It runs only when sign-in worked. The report is this
    command's result, so it goes to stdout. `format_name="json"` prints it as
    JSON in the shape every Adobe tool shares."""
    started_ms = time.monotonic()
    logger.info("command_start command=profile_test", extra={"command": "profile_test"})
    exit_code = ExitCode.GENERIC.value
    try:
        as_json = format_name == "json"
        sign_in_result, company, company_id = NOT_RUN, NOT_RUN, None
        label, failure, problem_code = "", "", ""
        try:
            # The lookup reads an empty name as "no profile" and would go on to
            # the other sources, so the name is checked here first.
            profiles.check_profile_name(name, base=base)
            creds = credentials.resolve(profile=name, profiles_base=base)
        except ConfigError as exc:
            exit_code, label, failure = ExitCode.CONFIG.value, "config", str(exc)
            problem_code = exc.code or "no_credential"
        else:
            sign_in_result = request_token(creds)
            if sign_in_result.ok:
                company, company_id, exit_code, label = _company_check(creds, retry_policy)
                failure = company.message or ""
            else:
                # No answer at all is a network problem, like the same failure in the company check.
                exit_code = ExitCode.API.value if sign_in_result.no_answer else ExitCode.AUTH.value
                label = "api" if sign_in_result.no_answer else "auth"
                failure = sign_in_result.message or ""
        passed = exit_code == ExitCode.OK.value
        if as_json:
            payload = {
                "schema": LIVE_TEST_SCHEMA,
                "tool": "aa_auto_sdr",
                "tool_version": __version__,
                "product": "aa",
                "ok": passed,
                "source": {"kind": "flag_profile", "name": f"profile {name}"},
                "profile": name,
                "sign_in": sign_in_result.as_dict(),
                "product_access": company.as_dict(),
                "company_id": company_id,
            }
            if label == "config":
                payload["problems"] = [{"code": problem_code, "message": failure}]
            print(json.dumps(payload, indent=2), flush=True)
            return exit_code
        if label != "config":
            print(_step_line("sign-in", sign_in_result))
            print(_step_line("company check", company))
        if passed:
            print(f"PASS: profile '{name}' authenticated; company_id={company_id}")
        else:
            print(f"FAIL [{label}]: {failure}", flush=True)
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=profile_test exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "profile_test",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


def _shown_profile(creds: credentials.Credentials) -> tuple[str, str, str, str]:
    """The four lines of --profile-show: org_id, client ID, mask, scopes. None holds the secret.

    The client ID is masked. The mask is the fixed `****` when a secret is set, and empty when not."""
    return (
        creds.org_id,
        credentials.mask_client_id(creds.client_id) if bool(creds.client_id) else "",
        credentials.mask_secret(creds.secret),
        creds.scopes,
    )


def show_run(name: str, *, base: Path | None = None) -> int:
    """Print profile fields with masked client_id and no secret."""
    started_ms = time.monotonic()
    logger.info("command_start command=profile_show", extra={"command": "profile_show"})
    exit_code = ExitCode.GENERIC.value
    try:
        try:
            # The same reading as the credential lookup, so the lines show what a run would use.
            creds = credentials.from_fields(profiles.read_profile(name, base=base), f"profile:{name}")
        except ConfigError as exc:
            print(credentials.error_line(exc, default_code=None), flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code
        snap_dir = profiles.snapshot_dir(name, base=base)
        snap_count = len(list_snapshots(snap_dir))
        org_id, masked_client_id, mask, scopes = _shown_profile(creds)
        path = profiles.profile_config_path(name, base=base)
        if profiles.readable_by_others(path):
            notices.say(
                "warning",
                f"{path} holds a credential and other users of this computer can read it. "
                f'To fix this, run: chmod 600 "{path}"',
            )
        print(f"profile:    {name}")
        print(f"org_id:     {org_id}")
        print(f"client_id:  {masked_client_id}")
        print(f"secret:     {mask}")
        print(f"scopes:     {scopes}")
        print(f"snapshots:  {snap_count}")
        exit_code = ExitCode.OK.value
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=profile_show exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "profile_show",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )


def import_run(
    name: str,
    file_path: str,
    *,
    base: Path | None = None,
    overwrite: bool = False,
) -> int:
    """Read a JSON file and write it as a profile. Validates required fields.

    By default, errors if the profile already exists at `~/.aa/orgs/<name>/`.
    Pass `overwrite=True` (CLI: `--profile-overwrite`) to replace an existing
    profile. v1.1 silently overwrote; v1.2 makes the replacement explicit."""
    started_ms = time.monotonic()
    logger.info("command_start command=profile_import", extra={"command": "profile_import"})
    exit_code = ExitCode.GENERIC.value
    try:
        try:
            profiles.check_profile_name(name, base=base)
        except ConfigError as exc:
            print(credentials.error_line(exc, default_code=None), flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code
        src = Path(os.path.expanduser(file_path))
        if not os.path.exists(src):
            print(f"error: file not found: {src}", flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code
        try:
            data = read_json(src)
        except (ValueError, OSError) as exc:  # ValueError covers JSONDecodeError and UnicodeDecodeError
            print(f"error: could not read {src}: {exc}", flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code
        if not isinstance(data, dict):
            print(f"error: {src} must hold a JSON object, got {type(data).__name__}", flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code
        # A profile that no run could use is not written.
        try:
            missing = credentials.missing_fields(credentials.from_fields(data, str(src)))
        except ConfigError as exc:
            print(credentials.error_line(exc, default_code=None), flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code
        if missing:
            print(f"error: {src}: missing required fields: {sorted(missing)}", flush=True, file=sys.stderr)
            exit_code = ExitCode.CONFIG.value
            return exit_code

        target_dir = (base or profiles.default_base()) / "orgs" / name
        # A snapshot run with no --profile creates orgs/default/snapshots/
        # alone; that folder is not a profile. So a directory with no
        # config.json entry (lexists: a dangling link still counts) is free.
        # A file at the target is still refused. The name check above has
        # already refused names that resolve outside one folder under orgs/.
        snapshot_only_dir = os.path.isdir(target_dir) and not os.path.lexists(target_dir / "config.json")
        if os.path.lexists(target_dir) and not snapshot_only_dir and not overwrite:
            print(
                f"error: profile '{name}' already exists at {target_dir}. Pass --profile-overwrite to replace.",
                flush=True,
                file=sys.stderr,
            )
            exit_code = ExitCode.CONFIG.value
            return exit_code

        try:
            path = profiles.write_profile(name, data, base=base)
        except OSError as exc:
            print(f"error: could not write profile '{name}': {exc}", flush=True, file=sys.stderr)
            exit_code = ExitCode.OUTPUT.value
            return exit_code
        print(f"profile imported: {path}")
        exit_code = ExitCode.OK.value
        return exit_code
    finally:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "command_complete command=profile_import exit_code=%s duration_ms=%s",
            exit_code,
            duration_ms,
            extra={
                "command": "profile_import",
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )
