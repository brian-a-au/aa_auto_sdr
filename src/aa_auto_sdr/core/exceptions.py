"""Typed exception hierarchy. See design spec §6.

`exit_code` is the process exit code of a run that ends with the error. A
subclass has the code of its parent unless it sets its own."""

from typing import ClassVar

from aa_auto_sdr.core.exit_codes import ExitCode


class AaAutoSdrError(Exception):
    """Base class for all aa_auto_sdr errors."""

    exit_code: ClassVar[ExitCode] = ExitCode.GENERIC

    def __str__(self) -> str:
        # Scrub secrets at the source, so every stderr line, error envelope
        # and run-summary `error` field that renders this message is safe.
        from aa_auto_sdr.core.logging import redact_text

        return redact_text(super().__str__())


class ConfigError(AaAutoSdrError):
    """Bad config or missing credentials.

    `code` is an error code of the Adobe credentials standard when the lookup
    can name one, e.g. `profile_not_found`. `missing` lists the credential
    fields a partial source lacks."""

    exit_code = ExitCode.CONFIG
    code: str | None = None
    missing: tuple[str, ...] = ()


class AuthError(AaAutoSdrError):
    """OAuth Server-to-Server failure."""

    exit_code = ExitCode.AUTH


class NoCompanyAccessError(AuthError):
    """Sign-in worked and the credential sees no Analytics company."""


class NoAccessTokenError(AuthError):
    """The SDK's token request got an answer, but the answer held no access token."""


class ApiError(AaAutoSdrError):
    """Network or API-level error.

    `no_answer` is true when no answer came, e.g., the connection failed or
    timed out. `in_sign_in` is true when the error came from a step of the
    bootstrap in which the SDK asks Adobe for a token."""

    exit_code = ExitCode.API
    no_answer: bool = False
    in_sign_in: bool = False


class ProductCheckFailedError(ApiError):
    """Analytics answered the company check, but the answer shows neither access nor missing access.

    This is HTTP 429 or a 5xx after the retries, a 4xx other than 401 and 403,
    or HTTP 200 with an answer that the tool cannot read."""


class UnsupportedByApi20(ApiError):
    """Raised when a feature is only available in the legacy 1.4 API.

    The 1.4 API is explicitly out of scope; surface this rather than degrading.
    """


class TransientApiError(ApiError):
    """Retryable transient API failure surfaced through the AA SDK boundary.

    `aanalytics2` sets `urllib3.Retry(raise_on_status=False)` which
    swallows non-2xx responses into stub dicts. Downstream SDK code then
    indexes into those stubs and raises `KeyError`/`ValueError`. The
    `_retry_and_normalize` helper in `api/fetch.py` catches that pattern
    and re-raises as `TransientApiError` so `is_retryable` (in
    `api/resilience.py`) can dispatch on a typed signal rather than
    guessing about exception classes that the SDK never actually emits.
    """


class VrsEndpointShapeError(ApiError):
    """Adobe Analytics VRS-list endpoint returned a malformed/empty envelope.

    Permanent failure mode (for the duration of the run) where the SDK
    indexes `vrsid['content']` on a response that lacks that key. This was
    observed in the field on tenants with zero VRS. Distinct from
    `TransientApiError` so the resilience layer's retry policy skips it.
    """


class ReportSuiteNotFoundError(AaAutoSdrError):
    """The requested RSID does not exist in this org."""

    exit_code = ExitCode.NOT_FOUND


class AmbiguousMatchError(AaAutoSdrError):
    """Raised when a name token resolves to multiple report suites in
    non-interactive mode. `candidates` is a list of (rsid, name) tuples.

    Maps to ExitCode.NOT_FOUND for CLI exit-code parity with the
    existing ReportSuiteNotFoundError; the distinct class lets the CLI
    render candidate lists differently (one match required).
    """

    exit_code = ExitCode.NOT_FOUND

    def __init__(self, message: str, candidates: list[tuple[str, str]]) -> None:
        super().__init__(message)
        self.candidates = candidates


class SnapshotError(AaAutoSdrError):
    """Base for snapshot-related errors."""

    exit_code = ExitCode.SNAPSHOT


class SnapshotResolveError(SnapshotError):
    """A snapshot identifier (path, RSID@ts, git ref) could not be resolved."""


class SnapshotSchemaError(SnapshotError):
    """A snapshot file's schema is unknown or unsupported."""


class SnapshotCorruptError(SnapshotSchemaError):
    """A supported snapshot envelope contains malformed data."""


class OutputError(AaAutoSdrError):
    """An output writer failed (I/O, formatting, etc.)."""

    exit_code = ExitCode.OUTPUT


class SdrPayloadError(AaAutoSdrError):
    """A saved SDR JSON payload (the `--format json` shape) is malformed or
    is not a shape `--render-from` recognizes."""
