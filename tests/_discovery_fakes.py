"""Fake answers from Analytics discovery for tests that stub the SDK.

`AaClient.from_credentials` asks discovery through the SDK's connector with
`format="raw"` and reads the HTTP status itself. These helpers set that
connector on a stubbed `Login` object, so no test calls Adobe."""

from __future__ import annotations

from typing import Any

DISCOVERY_URL = "https://analytics.adobe.io/discovery/me"


class Answer:
    """A stand-in for a `requests.Response`: a status code and a JSON body.

    A body that is an exception is raised by `json()`, e.g., `ValueError` for
    a body that is not JSON."""

    def __init__(self, status: int, body: Any) -> None:
        self.status_code = status
        self._body = body

    def json(self) -> Any:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    @property
    def text(self) -> str:
        return "" if isinstance(self._body, Exception) else str(self._body)


def companies_body(companies: list[Any]) -> dict[str, Any]:
    """The body of a discovery answer that lists these companies."""
    return {"imsOrgs": [{"companies": companies}]}


def answer_discovery(login: Any, *answers: Any) -> Any:
    """Make discovery on the stubbed `login` give these answers in turn, then the last one again.

    An answer is one of these:
    - a list of companies, for HTTP 200 with that list,
    - a `(status, body)` tuple,
    - an exception, which the connection raises.

    The SDK's `getCompanyId` fails the test if the tool calls it. Returns the
    connector's `getData` mock, so a test can count the requests."""
    queue = list(answers)

    def get_data(endpoint: str, params: Any = None, *args: Any, **kwargs: Any) -> Any:
        assert endpoint == DISCOVERY_URL
        assert kwargs == {"headers": login.header, "format": "raw"}
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, list):
            return Answer(200, companies_body(answer))
        return Answer(*answer)

    login.getCompanyId.side_effect = AssertionError("the tool reads the status of discovery itself")
    login.connector.getData.side_effect = get_data
    return login.connector.getData


class _Session:
    """A stand-in for the SDK's `requests.Session`. It gives the answers in turn, then the last one again."""

    def __init__(self, answers: tuple[Any, ...]) -> None:
        self._queue = list(answers)
        self.calls = 0

    def get(self, endpoint: str, headers: Any = None, params: Any = None, data: Any = None) -> Answer:
        assert endpoint == DISCOVERY_URL, "only the company check may reach the stubbed session"
        self.calls += 1
        answer = self._queue.pop(0) if len(self._queue) > 1 else self._queue[0]
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, list):
            return Answer(200, companies_body(answer))
        return Answer(*answer)


def sdk_with_discovery(monkeypatch: Any, *answers: Any) -> tuple[Any, _Session]:
    """Replace the SDK in `aa_auto_sdr.api.client`, but keep the SDK's own code for the company check.

    `Login` is a real `aanalytics2.Login` object, built without its sign-in, so
    `getCompanyId` is the SDK's code. Its connector is a real `AdobeRequest`
    whose `getData` is the SDK's code too. Only the HTTP session is replaced,
    so no request leaves the process. A test can use this to check how the
    tool reads an answer both before and after a change to the company check.

    The answers are as in `answer_discovery`. Returns the stubbed SDK and the session."""
    from unittest.mock import MagicMock

    import aanalytics2  # type: ignore[import-untyped]
    from aanalytics2.connector import AdobeRequest  # type: ignore[import-untyped]

    from aa_auto_sdr.api import client as api_client

    session = _Session(answers)
    connector = object.__new__(AdobeRequest)
    connector.loggingEnabled = False
    connector.header = {"Authorization": "Bearer stub-token"}
    connector.session = session
    connector._checkingDate = lambda: None
    login = object.__new__(aanalytics2.Login)
    login.connector = connector
    login.header = connector.header

    sdk = MagicMock()
    sdk.Login.return_value = login
    monkeypatch.setattr(api_client, "aanalytics2", sdk)
    monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", lambda _s: None)
    return sdk, session
