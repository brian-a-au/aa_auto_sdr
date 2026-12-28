"""OAuth Server-to-Server credentials and resolution.

`lookup()` walks the sources in order and reports what it found. `resolve()`
is the same lookup for a normal run: it prints the notices and warnings, then
returns the credential or raises ConfigError.

Order (highest first): `--config <path>` or `--profile <name>`, the
`AA_PROFILE` variable, the environment variables, `.env` in the working
folder, `config.json` in the working folder. The four fields always come from
one source, and the first source that holds any of them must hold all four.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from aa_auto_sdr.core import notices
from aa_auto_sdr.core.exceptions import ConfigError

logger = logging.getLogger(__name__)

_REQUIRED_FIELDS = ("org_id", "client_id", "secret", "scopes")
# Keys a credential file may hold. `sandbox` is accepted and ignored.
_KNOWN_FILE_KEYS = (*_REQUIRED_FIELDS, "sandbox")

_ENV_NAMES = tuple(f.upper() for f in _REQUIRED_FIELDS)

MASK = "****"
_SCRUB_MIN_LENGTH = 8


def mask_client_id(client_id: str) -> str:
    """The one way this tool shows a client ID: first 4 characters, `****`, last 4.

    A client ID of 8 characters or fewer is shown as `****`."""
    if len(client_id) <= 8:
        return MASK
    return f"{client_id[:4]}{MASK}{client_id[-4:]}"


def mask_secret(secret: str) -> str:
    """`****` for a secret that is set, and an empty string for one that is not.

    The stars have a fixed length, so they do not show how long the secret is."""
    return MASK if secret else ""


@dataclass(frozen=True, slots=True)
class Credentials:
    """OAuth S2S credentials plus diagnostic source label."""

    org_id: str
    client_id: str
    secret: str
    scopes: str
    source: str  # 'profile:<name>' | 'env' | '.env' | 'config.json' | 'config:<path>'

    def validate(self) -> None:
        """Raise ConfigError if any required field is missing or whitespace-only."""
        missing = missing_fields(self)
        if missing:
            error = ConfigError(f"Missing required credential fields: {', '.join(missing)} (loaded from {self.source})")
            error.code = "partial_source"
            error.missing = tuple(missing)
            raise error

    def hide(self) -> None:
        """Keep the secret and the client ID out of every later log record and error message.

        Same length rule as `scrub`, for the same reason."""
        from aa_auto_sdr.core.logging import hide_values

        values = {self.secret: MASK, self.client_id: mask_client_id(self.client_id)}
        hide_values({value: shown for value, shown in values.items() if len(value) >= _SCRUB_MIN_LENGTH})

    def shown(self) -> ShownCredential:
        """The parts of this credential that a command may print."""
        return ShownCredential(
            source=self.source,
            org_id=self.org_id,
            client_id=mask_client_id(self.client_id),
            scopes=self.scopes,
        )


@dataclass(frozen=True, slots=True)
class ShownCredential:
    """A credential as a command prints it. It holds no secret and nothing made from it.

    `client_id` is masked. A command prints the fixed `MASK` on the secret line."""

    source: str
    org_id: str
    client_id: str
    scopes: str


def scrub(text: str, creds: Credentials) -> str:
    """`text` with every copy of the secret replaced by `****` and the client ID masked.

    For text that comes from Adobe or from the SDK and is shown to the person,
    e.g. an error message. The token patterns of the log filter are applied too.
    A value shorter than 8 characters is left alone, because it would also
    match parts of ordinary words. Adobe does not issue values that short."""
    from aa_auto_sdr.core.logging import redact_text

    if len(creds.secret) >= _SCRUB_MIN_LENGTH:
        for form in _written_forms(creds.secret):
            text = text.replace(form, MASK)
    if len(creds.client_id) >= _SCRUB_MIN_LENGTH:
        text = text.replace(creds.client_id, mask_client_id(creds.client_id))
    return redact_text(text)


def _written_forms(secret: str) -> list[str]:
    """The secret as it is, in a URL or form, in JSON, and in Python code. The longest is first."""
    forms = {secret, quote(secret), quote(secret, safe=""), json.dumps(secret)[1:-1], repr(secret)[1:-1]}
    return sorted(forms, key=len, reverse=True)


def missing_fields(c: Credentials) -> list[str]:
    """The credential fields that `c` lacks."""
    return [f for f in _REQUIRED_FIELDS if not getattr(c, f).strip()]


def _text(value: Any, name: str, source: str) -> str:
    # JSON null, or a bare `KEY` line in .env, is missing, not the text "None".
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        # str() would send Python's own spelling of it to Adobe, e.g. "['a']".
        raise _error(f"{source}: the value of {name} must be text, got {type(value).__name__}", "file_unreadable")
    text = str(value).strip()
    if any("\ud800" <= char <= "\udfff" for char in text):  # a JSON \ud800: it cannot be sent or saved
        raise _error(f"{source}: the value of {name} holds half a character", "file_unreadable")
    return text


def _scopes_text(value: Any, source: str) -> str:
    """The scopes as one comma-separated text. A JSON list is joined in the order given."""
    items = value if isinstance(value, list) else [value]
    return ",".join(text for item in items if (text := _text(item, "scopes", source)))


def from_fields(d: dict[str, Any], source: str) -> Credentials:
    """The credential that the four fields of a source give. A missing field is an empty text.

    Raises ConfigError when a field holds a value that is not text."""
    return Credentials(
        org_id=_text(d.get("org_id"), "org_id", source),
        client_id=_text(d.get("client_id"), "client_id", source),
        secret=_text(d.get("secret"), "secret", source),
        scopes=_scopes_text(d.get("scopes"), source),
        source=source,
    )


def _is_complete(c: Credentials) -> bool:
    return not missing_fields(c)


def _from_env() -> Credentials:
    return from_fields(
        {
            "org_id": os.environ.get("ORG_ID", ""),
            "client_id": os.environ.get("CLIENT_ID", ""),
            "secret": os.environ.get("SECRET", ""),
            "scopes": os.environ.get("SCOPES", ""),
        },
        source="env",
    )


def _from_dotenv(working_dir: Path) -> tuple[Credentials, list[str], list[str]] | None:
    """Read `.env` in the working folder as a source of its own.

    The file is not loaded into the environment, and parent folders are not
    searched. Returns None when there is no file. Raises ConfigError when the
    file cannot be read; `lookup()` turns that into a warning and goes on.

    Each value is read as written: `${NAME}` in a value is not filled in from
    a variable (rule L3.4 of the credentials standard). Only the upper-case
    names `ORG_ID`, `CLIENT_ID`, `SECRET` and `SCOPES` are read (rule L2.2).

    The second item is the credential names that the file writes in another
    case, e.g. `secret`. They are not read. The third item is the fields
    whose value holds `${`. Both are for warnings, and neither holds a value."""
    from dotenv import dotenv_values  # noqa: TID251 — reads without a load into the environment

    path = working_dir / ".env"
    if not os.path.exists(path):
        return None
    try:
        raw = dotenv_values(path, interpolate=False, encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f".env: could not read {path}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(f".env: {path} is not valid UTF-8: {exc}") from exc
    values = {name.lower(): raw.get(name) for name in _ENV_NAMES}
    other_case = [k for k in raw if k.upper() in _ENV_NAMES and k not in _ENV_NAMES]
    not_filled = [f for f in _REQUIRED_FIELDS if "${" in (values[f] or "")]
    return from_fields(values, source=".env"), other_case, not_filled


def _read_json_source(path: Path, label: str, source: str) -> tuple[Credentials, bool]:
    """Read one JSON credential file. Returns the credential and whether the file holds `sandbox`.

    Logs one debug line for each key the tool does not know."""
    from aa_auto_sdr.core.profiles import read_config_object

    data = read_config_object(path, label)
    for key in data:
        if key not in _KNOWN_FILE_KEYS:
            logger.debug("unknown_key key=%s path=%s (ignored)", key, path, extra={"path": str(path)})
    sandbox = data.get("sandbox")
    return from_fields(data, source=source), sandbox is not None and bool(str(sandbox).strip())


@dataclass(frozen=True, slots=True)
class Message:
    """One problem, notice or warning.

    `code` is always set, because the shared config check shape needs a text
    code in each entry. It is a code of the Adobe credentials standard, or for
    a warning or notice that the standard has no code for, a code of this
    tool that is not a name in the standard."""

    code: str
    message: str
    missing: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.missing:
            out["missing"] = list(self.missing)
        return out


SourceKind = Literal["flag_profile", "flag_config", "profile_variable", "environment", "dotenv", "default_config"]


@dataclass(slots=True)
class SourceReport:
    """What the lookup saw in one source. It never holds a value."""

    kind: SourceKind
    name: str
    path: str | None
    fields: list[str]
    missing: list[str]
    used: bool = False
    skipped: str | None = None  # 'partial' | 'lower_priority' | None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "name": self.name,
            "path": self.path,
            "used": self.used,
            "fields": list(self.fields),
            "skipped": self.skipped,
        }
        if self.skipped == "partial":
            out["missing"] = list(self.missing)
        return out


@dataclass(slots=True)
class Lookup:
    """The result of one credential lookup, for a run and for the config check."""

    creds: Credentials | None = None
    profile: str | None = None
    sources: list[SourceReport] = field(default_factory=list)
    problems: list[Message] = field(default_factory=list)
    notices: list[Message] = field(default_factory=list)
    warnings: list[Message] = field(default_factory=list)
    error: ConfigError | None = None

    @property
    def used(self) -> SourceReport | None:
        """The source the credential came from, or None."""
        return next((s for s in self.sources if s.used), None)

    def failure(self) -> ConfigError:
        """Why the lookup gave no credential."""
        return self.error or ConfigError("the credential lookup ended with no credential and no reason")

    def announce(self) -> None:
        """Print each warning and notice as one line on stderr, once per run."""
        for warning in self.warnings:
            notices.say("warning", warning.message)
        for notice in self.notices:
            notices.say("notice", notice.message, code=notice.code)


def error_line(error: ConfigError, *, default_code: str | None = "no_credential") -> str:
    """The stderr line for a credential error: `Error [code]: message`.

    This is the form of the credentials standard, so a tool that runs this
    one as a child process and hides its stderr can find the line and show
    it. An error of the lookup that has no code is `no_credential`, as in the
    config check. With `default_code=None`, an error with no code keeps the
    plain `error: message` form."""
    code = error.code or default_code
    return f"Error [{code}]: {error}" if code else f"error: {error}"


_config_path: Path | None = None
# True when this run gave `--config ""`. The empty value is ignored, as it
# always was, and each lookup adds a warning that says so.
_config_was_empty = False


def set_config_path(path: str | Path | None) -> None:
    """Set the `--config <path>` of this run. The CLI calls it once, before any lookup.

    Every lookup that is not given a `config` argument uses this path. An
    empty text means no path, and the lookup warns that it ignored it."""
    global _config_path, _config_was_empty  # noqa: PLW0603 - one run has one --config value
    _config_path = Path(os.path.expanduser(path)) if path else None
    _config_was_empty = path == ""


def _error(message: str, code: str, missing: list[str] | None = None) -> ConfigError:
    error = ConfigError(message)
    error.code = code
    error.missing = tuple(missing or ())
    return error


def _fail(out: Lookup, error: ConfigError) -> Lookup:
    out.error = error
    # An error without a code of the standard is reported as no_credential.
    out.problems.append(Message(error.code or "no_credential", str(error), error.missing))
    return out


def _holds_credential_field(report: SourceReport) -> bool:
    """True when the source holds one or more of the four fields. `sandbox` is not one of them."""
    return any(f != "sandbox" for f in report.fields)


def _present_fields(c: Credentials, *, sandbox: bool = False) -> list[str]:
    present = [f for f in _REQUIRED_FIELDS if getattr(c, f).strip()]
    return [*present, "sandbox"] if sandbox else present


def _check_file_mode(out: Lookup, path: Path) -> None:
    from aa_auto_sdr.core import profiles

    if profiles.readable_by_others(path):
        out.warnings.append(
            Message(
                "file_readable_by_others",
                f"{path} holds a credential and other users of this computer can read it. "
                f'To fix this, run: chmod 600 "{path}"',
            )
        )


def _report(
    out: Lookup, kind: SourceKind, name: str, path: Path | None, creds: Credentials, *, sandbox: bool = False
) -> SourceReport:
    report = SourceReport(
        kind=kind,
        name=name,
        path=None if path is None else str(path),
        fields=_present_fields(creds, sandbox=sandbox),
        missing=missing_fields(creds),
    )
    # A file that holds `sandbox` and none of the four fields is not a credential source.
    if _holds_credential_field(report):
        out.sources.append(report)
        if path is not None:
            _check_file_mode(out, path)
    return report


def _use(out: Lookup, report: SourceReport, creds: Credentials) -> None:
    report.used = True
    out.creds = creds
    logger.info("creds_resolved source=%s", creds.source, extra={"creds_source": creds.source})


_PARTIAL_NAMES: dict[SourceKind, str] = {
    "environment": "The environment variables",
    "dotenv": "The .env file",
    "default_config": "The config.json file",
}


def _fail_partial(out: Lookup, report: SourceReport) -> None:
    """Stop the lookup at a source that holds some of the four fields and not all of them.

    The four fields come from one source (rule L3.2), so the lookup does not
    go on to a lower source."""
    report.skipped = "partial"
    upper = report.kind in ("environment", "dotenv")
    names = ", ".join(f.upper() if upper else f for f in report.missing)
    _fail(
        out,
        _error(
            f"{_PARTIAL_NAMES[report.kind]} set some credential fields and not {names}. The four fields "
            "must come from one source. Set the missing fields in this source, or remove the fields that "
            "it sets.",
            "partial_source",
            list(report.missing),
        ),
    )


def _lookup_explicit_file(out: Lookup, kind: SourceKind, name: str, path: Path, label: str, source: str) -> None:
    """A profile or a --config file. It must hold all four fields, and there is no fall back."""
    try:
        creds, sandbox = _read_json_source(path, label, source)
    except ConfigError as exc:
        _fail(out, exc)
        return
    report = _report(out, kind, name, path, creds, sandbox=sandbox)
    try:
        creds.validate()
    except ConfigError as exc:
        report.skipped = "partial"
        _fail(out, exc)
        return
    _use(out, report, creds)


def _lookup_profile(out: Lookup, name: str, kind: SourceKind, profiles_base: Path | None) -> None:
    from aa_auto_sdr.core import profiles

    logger.debug("resolve attempt source=profile:%s", name)
    out.profile = name
    try:
        profiles.check_profile_name(name, base=profiles_base)
    except ConfigError as exc:
        _fail(out, exc)
        return
    path = profiles.profile_config_path(name, base=profiles_base)
    if not os.path.exists(path):
        _fail(out, _error(f"Profile '{name}' not found at {path}", "profile_not_found"))
        return
    _lookup_explicit_file(out, kind, f"profile {name}", path, f"Profile '{name}'", f"profile:{name}")


def _list_profile_variable(out: Lookup, name: str, profiles_base: Path | None) -> None:
    """For the config check: list the AA_PROFILE profile below a --profile or --config that won.

    The profile is not used, so a profile that is missing or damaged is left
    out, and nothing about it becomes a problem of this lookup."""
    scratch = Lookup()
    _lookup_profile(scratch, name, "profile_variable", profiles_base)
    for report in scratch.sources:
        report.used = False
        report.skipped = report.skipped or "lower_priority"
        out.sources.append(report)
    if scratch.sources:
        out.warnings.extend(scratch.warnings)


def _lookup_config_flag(out: Lookup, path: Path) -> None:
    logger.debug("resolve attempt source=config")
    if not os.path.isfile(path):
        _fail(out, _error(f"--config: no file at {path}", "file_unreadable"))
        return
    _lookup_explicit_file(out, "flag_config", "config file", path, "--config", f"config:{path}")


def _read_dotenv(out: Lookup, working_dir: Path, *, quiet: bool = False) -> tuple[SourceReport, Credentials] | None:
    """The .env report and credential, or None when there is no usable file.

    A file that cannot be read is skipped with a warning."""
    path = working_dir / ".env"
    try:
        read = _from_dotenv(working_dir)
    except ConfigError as exc:
        if not quiet:
            out.warnings.append(Message("dotenv_unreadable", f"{exc}. The file was skipped."))
        return None
    if read is None:
        return None
    creds, other_case, not_filled = read
    report = _report(out, "dotenv", ".env", path, creds)
    if other_case and not quiet:
        # The warning names the names as written. It never holds a value.
        names = ", ".join(other_case)
        is_are, it = ("is", "it") if len(other_case) == 1 else ("are", "them")
        out.warnings.append(
            Message(
                "dotenv_name_not_read",
                f"The .env file sets {names}, which {is_are} not upper case, so the tool does not read {it}. "
                "The tool reads only the names ORG_ID, CLIENT_ID, SECRET and SCOPES in .env. "
                "Write the names in upper case.",
            )
        )
    if not_filled and not quiet:
        # The warning names the fields only. A value can hold the secret.
        out.warnings.append(
            Message(
                "dotenv_value_read_as_written",
                f"The .env file sets {', '.join(f.upper() for f in not_filled)} with ${{NAME}} in the value. "
                "The tool reads the value as written and does not fill it in from a variable. "
                "Write the full value in the file.",
            )
        )
    return (report, creds)


def _read_default_config(out: Lookup, working_dir: Path, *, tolerant: bool) -> tuple[SourceReport, Credentials] | None:
    """The config.json report and credential, or None when there is no file.

    `tolerant` is for a file that is read only for comparison or for the
    config check: a damaged file is then left out instead of raising."""
    path = working_dir / "config.json"
    if not os.path.exists(path):
        return None
    try:
        creds, sandbox = _read_json_source(path, "config.json", "config.json")
    except ConfigError:
        if tolerant:
            return None
        raise
    return _report(out, "default_config", "config.json", path, creds, sandbox=sandbox), creds


def _same_credential(a: Credentials, b: Credentials) -> bool:
    return all(getattr(a, f) == getattr(b, f) for f in _REQUIRED_FIELDS)


def _lookup_ambient(out: Lookup, working_dir: Path, *, scan_all: bool, explicit_won: bool) -> None:
    """The environment variables, then .env, then config.json.

    The first source that holds any of the four fields wins, and it must hold
    all four. A source that holds only some of them stops the lookup with an
    error. With `scan_all` the sources below it are still listed.
    When `explicit_won` is true a profile or a --config file already gave the
    credential, and these sources are only listed for the config check."""
    found = explicit_won

    if not found:
        logger.debug("resolve attempt source=env")
    env_creds = _from_env()
    env_report = _report(out, "environment", "environment variables", None, env_creds)
    if found:
        env_report.skipped = "lower_priority"
    elif _is_complete(env_creds):
        _use(out, env_report, env_creds)
        found = True
    elif env_report.fields:
        # The lookup stops here. The config check still lists the sources below.
        _fail_partial(out, env_report)
        found = True
    if found and not scan_all:
        return

    if not found:
        logger.debug("resolve attempt source=.env")
    dotenv = _read_dotenv(out, working_dir, quiet=found)
    dotenv_winner: Credentials | None = None
    if dotenv is not None:
        report, creds = dotenv
        if found:
            report.skipped = "lower_priority"
        elif _is_complete(creds):
            _use(out, report, creds)
            found = True
            dotenv_winner = creds
        elif report.fields:
            _fail_partial(out, report)
            if not scan_all:
                return
            found = True

    # Reached when nothing won yet, when .env won (config.json is read to
    # compare the two), or for the config check.
    if not found:
        logger.debug("resolve attempt source=config.json")
    try:
        config = _read_default_config(out, working_dir, tolerant=found)
    except ConfigError as exc:
        _fail(out, exc)
        return
    if config is not None:
        report, creds = config
        if found:
            report.skipped = "lower_priority"
            if dotenv_winner is not None and _is_complete(creds) and not _same_credential(dotenv_winner, creds):
                out.notices.append(
                    Message(
                        "dotenv_and_config_differ",
                        f"The .env file and the config.json file in {working_dir} hold different "
                        "credentials. This run uses the .env file.",
                    )
                )
        elif _is_complete(creds):
            _use(out, report, creds)
            found = True
        elif _holds_credential_field(report):
            _fail_partial(out, report)
            return

    if not found:
        logger.error("creds_not_found", extra={"error_class": "ConfigError"})
        _fail(
            out,
            _error(
                "No credentials found. Set ORG_ID/CLIENT_ID/SECRET/SCOPES env vars, "
                "create a profile (--profile-add), or place a config.json in the working directory.",
                "no_credential",
            ),
        )


def lookup(
    *,
    profile: str | None = None,
    config: str | Path | None = None,
    profiles_base: Path | None = None,
    working_dir: Path | None = None,
    scan_all: bool = False,
) -> Lookup:
    """Find the credential and report every source that was looked at.

    Never raises ConfigError: a failed lookup has `creds` None and the error in
    `error`. `scan_all` also lists the sources below the winner, which a
    normal run does not read. It is for the config check."""
    working_dir = working_dir or Path.cwd()
    config_path = Path(os.path.expanduser(config)) if config else _config_path
    out = Lookup()
    logger.debug("resolve start chosen_profile_set=%s", bool(profile or os.environ.get("AA_PROFILE")))
    if _config_was_empty and config is None:
        out.warnings.append(
            Message(
                "empty_config_ignored",
                "--config was given an empty value, so it was ignored. The credential is looked up "
                "as if --config was not given.",
            )
        )

    if profile and config_path:
        out.profile = profile
        return _fail(
            out,
            _error(
                "--profile and --config cannot be used together. Give one of them.",
                "profile_and_config_both_given",
            ),
        )
    explicit = True
    if config_path:
        _lookup_config_flag(out, config_path)
    elif profile:
        _lookup_profile(out, profile, "flag_profile", profiles_base)
    elif os.environ.get("AA_PROFILE"):
        _lookup_profile(out, os.environ["AA_PROFILE"], "profile_variable", profiles_base)
    else:
        explicit = False
    if explicit and (out.error is not None or not scan_all):
        return out
    if (config_path or profile) and os.environ.get("AA_PROFILE"):
        _list_profile_variable(out, os.environ["AA_PROFILE"], profiles_base)
    _lookup_ambient(out, working_dir, scan_all=scan_all, explicit_won=explicit)
    return out


def resolve(
    *,
    profile: str | None = None,
    config: str | Path | None = None,
    profiles_base: Path | None = None,
    working_dir: Path | None = None,
) -> Credentials:
    """Resolve credentials by precedence: --config or profile > env > .env > config.json.

    Prints the notices and warnings of the lookup on stderr, once per run.
    `profiles_base` and `working_dir` are injection points for testability.
    """
    found = lookup(profile=profile, config=config, profiles_base=profiles_base, working_dir=working_dir)
    found.announce()
    if found.error is not None or found.creds is None:
        raise found.failure()
    found.creds.hide()
    return found.creds


@dataclass(frozen=True, slots=True)
class ResolutionEntry:
    """One step in the credential resolution chain — used by --config-status."""

    priority: int  # 1 (highest) → N (lowest)
    source: str  # human label
    matched: bool  # True if this source produced the resolved value
    missing: tuple[str, ...] = ()  # for a source that holds only some of the four fields, the fields it lacks


def validate_only(
    *,
    profile: str | None = None,
    config: str | Path | None = None,
    working_dir: Path | None = None,
) -> Credentials:
    """Resolve credentials and validate shape WITHOUT calling Adobe.

    Raises ConfigError for missing fields or malformed `org_id`."""
    creds = resolve(profile=profile, config=config, working_dir=working_dir)  # raises ConfigError on missing fields
    if not creds.org_id.endswith("@AdobeOrg"):
        raise ConfigError(
            f"org_id '{creds.org_id}' does not match Adobe shape (expected `<id>@AdobeOrg`)",
        )
    return creds


def chain_of(found: Lookup, *, profile: str | None = None, config: str | Path | None = None) -> list[ResolutionEntry]:
    """The four chain entries of a lookup made with `scan_all=True`."""
    by_kind = {s.kind: s for s in found.sources}

    def entry(priority: int, label: str, *kinds: SourceKind) -> ResolutionEntry:
        report = next((by_kind[k] for k in kinds if k in by_kind), None)
        return ResolutionEntry(
            priority=priority,
            source=label,
            matched=bool(report and report.used),
            missing=tuple(report.missing) if report is not None and report.skipped == "partial" else (),
        )

    config_path = Path(os.path.expanduser(config)) if config else _config_path
    if config_path and not profile:
        first = f"--config={config_path}"
    elif found.profile:
        first = f"--profile={found.profile}"
    else:
        first = "--profile (not set)"
    return [
        entry(1, first, "flag_config", "flag_profile", "profile_variable"),
        entry(2, "env vars", "environment"),
        entry(3, ".env (cwd)", "dotenv"),
        entry(4, "config.json (cwd)", "default_config"),
    ]


def resolution_chain(
    *,
    profile: str | None = None,
    config: str | Path | None = None,
    profiles_base: Path | None = None,
    working_dir: Path | None = None,
) -> list[ResolutionEntry]:
    """Walk every credential source in priority order; report which matched.

    Order (highest precedence first, mirroring `resolve()`):
      1. --config=<path> or --profile=<name> (or the AA_PROFILE variable)
      2. env vars           (ORG_ID + CLIENT_ID + SECRET + SCOPES all present)
      3. .env (cwd)         (when .env exists in cwd AND fills the four vars)
      4. config.json (cwd)  (when ./config.json exists and fills the four fields)

    The first source that holds any of the four fields wins, and it must
    hold all four. A source that holds only some stops the lookup, and its
    entry has the missing fields. Later entries are reported with
    `matched=False`. A profile or a
    --config file halts the lookup, so no later source matches even when the
    profile itself cannot resolve."""
    found = lookup(profile=profile, config=config, profiles_base=profiles_base, working_dir=working_dir, scan_all=True)
    return chain_of(found, profile=profile, config=config)
