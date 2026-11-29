"""Wrapper around aanalytics2.Analytics.

This is the **only** module (besides api/auth.py and api/fetch.py) that
imports aanalytics2. SDK isolation is enforced by a meta-test in v0.9.

API 2.0 only. No 1.4 fallback paths exist or will be added here.

Bootstrap order (validated by spike — see docs/superpowers/spikes/...):
  1. aanalytics2.configure(**creds)
  2. login = aanalytics2.Login()                  # read-only helper
  3. companies = _discover_companies(login)       # discovery, status read here
  4. handle = aanalytics2.Analytics(globalCompanyId)
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import aanalytics2  # type: ignore[import-untyped]

from aa_auto_sdr.api.auth import credentials_to_aanalytics2_config
from aa_auto_sdr.api.resilience import (
    DEFAULT_RETRY_POLICY,
    RetryPolicy,
    log_retry_attempt,
    with_retries,
)
from aa_auto_sdr.core.credentials import Credentials, mask_client_id, scrub
from aa_auto_sdr.core.exceptions import (
    AaAutoSdrError,
    ApiError,
    NoAccessTokenError,
    NoCompanyAccessError,
    ProductCheckFailedError,
    TransientApiError,
)

logger = logging.getLogger(__name__)

# The SDK indexes a str when the sign-in endpoint answers without an
# access grant, so this is the one TypeError shape that means it did.
_STRING_INDEXING_MESSAGE = "string indices must be integers"

# Text that is not the tool's own, e.g., the text of an SDK or network error,
# is cut to this many characters after secrets are removed.
FOREIGN_TEXT_LIMIT = 200

# The two listings the SDK pages in threads (`getReportSuites`,
# `getVirtualReportSuites`). Above one page of rows it fetches pages 1..n in a
# thread pool, keeps only the bodies that carry `content`, prints "Retrieved
# data are partial" to stdout, and returns what it got as if it were complete.
_PAGED_LISTING_PATHS = ("/collections/suites", "/reportsuites/virtualreportsuites")


# The discovery service that `Login.getCompanyId` calls.
DISCOVERY_URL = "https://analytics.adobe.io/discovery/me"

NO_COMPANY_MESSAGE = (
    "Sign-in worked, but this credential sees no Analytics company. In the Adobe Admin "
    "Console, add the credential's technical account to an Analytics product profile."
)


class _BusyAnswer(ProductCheckFailedError, TransientApiError):
    """HTTP 429 or a 5xx from discovery. `with_retries` retries it.

    `from_credentials` turns the last one into a plain `ProductCheckFailedError`,
    so the JSON error envelope shows a public class name. The DEBUG
    `retry_attempt` records name this class."""


def _discover_companies(login: Any) -> list[Any]:
    """Ask Analytics discovery for the companies, and read the HTTP status here.

    `Login.getCompanyId` returns None under a bare `except` for every answer
    it cannot index. So a 401, a 403, a 429 or a 5xx after the SDK's retries,
    another 4xx and a body that is not JSON all look like "no company". This
    call goes through the same SDK connector, with its token and its retries
    for 429 and 5xx, but asks for the raw answer, so the status is known.

    Raises `NoCompanyAccessError` for 401 and 403, and `ProductCheckFailedError`
    for any other answer that shows neither access nor missing access. A
    failed connection raises the `requests` error, as before."""
    answer = login.connector.getData(DISCOVERY_URL, headers=login.header, format="raw")
    status = answer.status_code
    if status in (401, 403):
        logger.error(
            "auth_failure reason=discovery_refused status=%s",
            status,
            extra={"error_class": "AuthError", "reason": "discovery_refused"},
        )
        raise NoCompanyAccessError(NO_COMPANY_MESSAGE)
    if status == 429 or status >= 500:
        raise _BusyAnswer(
            f"Adobe Analytics answered the company check with HTTP {status} after the retries. "
            "Wait a few minutes and try again."
        )
    if status != 200:
        raise ProductCheckFailedError(f"Adobe Analytics answered the company check with HTTP {status}.")
    unreadable = ProductCheckFailedError(
        "Adobe Analytics answered the company check with HTTP 200, but the tool could not read the answer."
    )
    try:
        body = answer.json()
    except ValueError as exc:
        raise unreadable from exc
    orgs = body.get("imsOrgs") if isinstance(body, dict) else None
    if not isinstance(orgs, list) or (orgs and not isinstance(orgs[0], dict)):
        raise unreadable
    companies = orgs[0].get("companies", []) if orgs else []
    if not isinstance(companies, list):
        raise unreadable
    if companies and not (isinstance(companies[0], dict) and companies[0].get("globalCompanyId")):
        raise unreadable
    return companies


def _page_number(params: Any) -> int:
    try:
        return int((params or {}).get("page", 0))
    except (AttributeError, TypeError, ValueError):
        return 0


class _ListingPageGuard:
    """Read-only wrapper around the SDK handle's connector.

    Everything is delegated to the real connector. The one addition: a GET to
    one of the two thread-paged listings, for page 1 or later, whose body is
    not a page of rows (a dict with a list under `content`) raises
    `TransientApiError`. The SDK's `executor.map` re-raises it in our call,
    before the SDK drops the page or prints anything, so the fetchers' retry
    layer retries the whole listing and, if the page keeps failing, the
    listing fails rather than coming back short.

    Page 0 is never checked: the SDK indexes its `content` itself, and the
    fetchers already classify that failure (including the VRS fast-fail).
    An empty later page (`content == []`) passes through, since Adobe may
    legitimately return one; the SDK still prints its partial-data warning
    for it, as before.
    """

    __slots__ = ("_inner",)

    def __init__(self, inner: Any) -> None:
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, name: str) -> Any:
        if name == "_inner":  # unset slot (copy/pickle): fail plainly, not by recursion
            raise AttributeError(name)
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._inner, name, value)

    def getData(self, endpoint: Any, params: Any = None, *args: Any, **kwargs: Any) -> Any:
        res = self._inner.getData(endpoint, params, *args, **kwargs)
        if isinstance(endpoint, str) and endpoint.endswith(_PAGED_LISTING_PATHS):
            page = _page_number(params)
            if page >= 1 and not (isinstance(res, dict) and isinstance(res.get("content"), list)):
                listing = endpoint.rsplit("/", 1)[-1]
                raise TransientApiError(f"listing page {page} of {listing} returned an error body instead of rows")
        return res


def install_listing_page_guard(handle: Any) -> None:
    """Wrap `handle.connector` in `_ListingPageGuard` once. Idempotent."""
    conn = getattr(handle, "connector", None)
    if conn is not None and not isinstance(conn, _ListingPageGuard):
        handle.connector = _ListingPageGuard(conn)


@contextmanager
def _normalized(step: str, *, creds: Credentials | None = None, token_exchange: bool = False) -> Iterator[None]:
    """Translate an SDK failure in one bootstrap step to our typed hierarchy.

    The same job `api/fetch.py::_retry_and_normalize` does for the fetchers.
    Every step of the bootstrap talks to Adobe, so each can fail with a
    `requests` error or an unexpected shape. None of those is an
    `AaAutoSdrError`, so without this the exception escaped every CLI
    handler and the run ended with a traceback and exit 1 rather than a typed
    exit code.

    `token_exchange=True` marks a step that exchanges the credentials for an
    OAuth token, where a `TypeError` has a known cause: when the token
    endpoint answers without an `access_token`, the SDK's
    `get_oauth_token_and_expiry_for_config` returns a JSON *string* instead
    of a dict, and `AdobeRequest.__init__` then indexes that string.
    Reporting it as a sign-in failure points the user at the credentials
    instead of showing them "string indices must be integers".

    Two steps exchange a token, so both are marked. `Login()` does the first.
    `Analytics()` does another, because `configure` leaves an empty token in
    the SDK's global config and `AdobeRequest` deepcopies that config rather
    than mutating it, so the handle's own request re-runs the POST.

    Our own typed errors pass through so the caller's exit code is right, and
    KeyboardInterrupt and SystemExit derive from BaseException, so a Ctrl-C
    during the bootstrap still shuts down cleanly.
    """

    def detail(exc: Exception) -> str:
        text = scrub(str(exc), creds) if creds is not None else str(exc)
        return text[:FOREIGN_TEXT_LIMIT]

    def failed(exc: Exception) -> ApiError:
        import requests

        error = ApiError(f"auth bootstrap failed at {step}: {type(exc).__name__}: {detail(exc)}")
        # Only a failed connection or a timeout means that no answer came. A
        # body that is not JSON, e.g., is a requests error too, but an answer came.
        error.no_answer = isinstance(exc, (requests.ConnectionError, requests.Timeout))
        error.in_sign_in = token_exchange
        return error

    try:
        yield
    except AaAutoSdrError:
        raise  # ApiError, AuthError, ConfigError — the caller dispatches on these
    except TypeError as exc:
        if not (token_exchange and _STRING_INDEXING_MESSAGE in str(exc)):
            # Any other TypeError is an unexpected shape, not a sign-in
            # problem. An SDK signature change raises one, and telling the
            # user to rotate working credentials would send them the wrong way.
            raise failed(exc) from exc
        logger.error(
            "auth_failure reason=no_access_token",
            extra={"error_class": "AuthError", "reason": "no_access_token"},
        )
        # The SDK's own text ("string indices must be integers") describes the
        # indexing, not the cause, so repeating it on stderr would only
        # mislead. It stays on the exception chain, and this record carries it.
        logger.debug(
            "auth_failure detail error_class=%s (%s)",
            type(exc).__name__,
            exc,
            extra={"error_class": type(exc).__name__, "reason": "no_access_token"},
        )
        raise NoAccessTokenError(
            "Sign-in failed: Adobe did not return an access token. Verify client_id, secret, "
            "and scopes in Adobe Developer Console. A rate limit or a transient Adobe IMS "
            "error can also cause it, in which case a re-run succeeds.",
        ) from exc
    except Exception as exc:
        raise failed(exc) from exc


@dataclass(slots=True)
class AaClient:
    """Authenticated handle to the AA 2.0 API."""

    handle: Any  # aanalytics2.Analytics
    company_id: str  # globalCompanyId actually used
    retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY  # v1.7.0 — shared retry budget

    @classmethod
    def from_credentials(
        cls,
        creds: Credentials,
        *,
        company_id: str | None = None,
        retry_policy: RetryPolicy | None = None,
    ) -> AaClient:
        """Build an authenticated client.

        If `company_id` is None and the user has access to multiple companies,
        the first is picked deterministically. Pass an explicit `company_id`
        to override (e.g. when the user has multiple AA orgs). Discovery runs
        in both cases, so the company check is the same.

        ``retry_policy`` controls retry-with-jitter for the discovery
        bootstrap call AND is stored on the returned client so downstream
        fetch helpers (api/fetch.py) share the same budget. When ``None``,
        ``DEFAULT_RETRY_POLICY`` is used (max_retries=3, base_delay=0.5s,
        max_delay=10s).

        The company list comes from ``_discover_companies``, which reads the
        HTTP status of discovery. Every command uses this one path:

        - HTTP 401 or 403, or an answer with no company, raises
          ``NoCompanyAccessError`` (exit 11).
        - HTTP 429 or a 5xx after the retries, another status, or an answer
          that cannot be read raises ``ProductCheckFailedError`` (an
          ``ApiError``, exit 12).
        - No answer raises ``ApiError`` (exit 12)."""
        creds.validate()
        config = credentials_to_aanalytics2_config(creds)
        with _normalized("configure", creds=creds):
            aanalytics2.configure(**config)
        masked_client_id = mask_client_id(creds.client_id)
        logger.debug(
            "aanalytics2 configured client_id_masked=%s",
            masked_client_id,
            extra={"client_id_masked": masked_client_id},
        )

        policy = retry_policy or DEFAULT_RETRY_POLICY
        # `Login()` is not just a constructor: it builds the SDK's
        # AdobeRequest, which exchanges the credentials for an OAuth token over
        # the network before returning. So it is the step most likely to fail
        # in the field, and both of its failure shapes used to escape raw.
        with _normalized("sign-in", creds=creds, token_exchange=True):
            login = aanalytics2.Login()

        # Discovery runs under the same retry pattern as the fetchers. A 429
        # or a 5xx raises `_BusyAnswer`, a `TransientApiError`, so
        # `with_retries` honors --max-retries. A failed connection raises the
        # `requests` error, which is retried too. 401, 403 and the other
        # answers are not retried. `log_retry_attempt` threads bootstrap
        # retries into the same `retry_attempt` DEBUG record stream as
        # fetcher retries so operators can grep them under `--log-format json`.
        # The step keeps the name "getCompanyId", so the message for no answer
        # ("auth bootstrap failed at getCompanyId: ...") stays as it was.
        with _normalized("getCompanyId", creds=creds):
            try:
                companies = with_retries(
                    lambda: _discover_companies(login),
                    policy=policy,
                    on_attempt=log_retry_attempt,
                )
            except ProductCheckFailedError as exc:
                logger.error(
                    "company_check_failed %s",
                    exc,
                    extra={"error_class": "ProductCheckFailedError", "reason": "company_check_failed"},
                )
                if isinstance(exc, _BusyAnswer):
                    # The retries are over. Callers see the public class only.
                    raise ProductCheckFailedError(str(exc)) from exc
                raise
        logger.debug(
            "discovery returned count=%s",
            len(companies),
            extra={"count": len(companies)},
        )
        if not companies:
            logger.error(
                "auth_failure reason=no_companies",
                extra={"error_class": "AuthError", "reason": "no_companies"},
            )
            raise NoCompanyAccessError(NO_COMPANY_MESSAGE)
        # `_discover_companies` refuses a first company with no
        # `globalCompanyId`, so the fallback always has one.
        chosen = company_id or companies[0]["globalCompanyId"]

        with _normalized("Analytics", creds=creds, token_exchange=True):
            handle = aanalytics2.Analytics(chosen)
        install_listing_page_guard(handle)
        logger.info(
            "auth bootstrap ok company_id=%s source=%s",
            chosen,
            "explicit" if company_id else "first_of_n",
            extra={
                "company_id": chosen,
                "company_id_source": "explicit" if company_id else "first_of_n",
            },
        )
        return cls(handle=handle, company_id=chosen, retry_policy=policy)
