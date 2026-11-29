"""Client wrapper isolates the aanalytics2 SDK."""

from unittest.mock import MagicMock, patch

import pytest

from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.resilience import DEFAULT_RETRY_POLICY, RetryPolicy
from aa_auto_sdr.core.credentials import Credentials
from tests._discovery_fakes import answer_discovery


def _creds() -> Credentials:
    return Credentials(
        org_id="O",
        client_id="C",
        secret="S",
        scopes="X",
        source="env",
    )


@patch("aa_auto_sdr.api.client.aanalytics2")
def test_client_resolves_company_id_then_constructs_analytics(aa_module: MagicMock) -> None:
    """Real flow: configure → Login() → discovery → Analytics(globalCompanyId)."""
    login_obj = MagicMock()
    answer_discovery(
        login_obj,
        [
            {"globalCompanyId": "abc123", "companyName": "Acme"},
        ],
    )
    aa_module.Login.return_value = login_obj
    aa_module.Analytics.return_value = MagicMock()

    AaClient.from_credentials(_creds())

    aa_module.configure.assert_called_once()
    aa_module.Login.assert_called_once()
    login_obj.connector.getData.assert_called_once()
    aa_module.Analytics.assert_called_once_with("abc123")


@patch("aa_auto_sdr.api.client.aanalytics2")
def test_client_exposes_underlying_handle(aa_module: MagicMock) -> None:
    handle = MagicMock()
    answer_discovery(aa_module.Login.return_value, [{"globalCompanyId": "abc123"}])
    aa_module.Analytics.return_value = handle
    client = AaClient.from_credentials(_creds())
    assert client.handle is handle


@patch("aa_auto_sdr.api.client.aanalytics2")
def test_client_records_company_id(aa_module: MagicMock) -> None:
    answer_discovery(aa_module.Login.return_value, [{"globalCompanyId": "abc123"}])
    aa_module.Analytics.return_value = MagicMock()
    client = AaClient.from_credentials(_creds())
    assert client.company_id == "abc123"


@patch("aa_auto_sdr.api.client.aanalytics2")
def test_client_uses_explicit_company_id_when_provided(aa_module: MagicMock) -> None:
    """If creds carry SPIKE_COMPANY_ID-style override, use it instead of [0]."""
    answer_discovery(
        aa_module.Login.return_value,
        [
            {"globalCompanyId": "first"},
            {"globalCompanyId": "second"},
        ],
    )
    aa_module.Analytics.return_value = MagicMock()
    client = AaClient.from_credentials(_creds(), company_id="second")
    assert client.company_id == "second"
    aa_module.Analytics.assert_called_once_with("second")


@patch("aa_auto_sdr.api.client.aanalytics2")
def test_client_raises_when_no_companies_visible(aa_module: MagicMock) -> None:
    from aa_auto_sdr.core.exceptions import AuthError

    answer_discovery(aa_module.Login.return_value, [])
    with pytest.raises(AuthError):
        AaClient.from_credentials(_creds())


def _build_creds() -> Credentials:
    """Minimal Credentials instance whose .validate() passes."""
    return Credentials(
        org_id="org@AdobeOrg",
        client_id="abcdef0123",
        secret="s3cret",
        scopes="openid,AdobeID,additional_info.projectedProductContext",
        source="env",
    )


class TestRetryPolicyThreading:
    def test_default_policy_when_unset(self) -> None:
        creds = _build_creds()
        with (
            patch("aa_auto_sdr.api.client.aanalytics2.configure"),
            patch("aa_auto_sdr.api.client.aanalytics2.Login") as login_cls,
            patch("aa_auto_sdr.api.client.aanalytics2.Analytics") as analytics_cls,
        ):
            answer_discovery(login_cls.return_value, [{"globalCompanyId": "co"}])
            analytics_cls.return_value = MagicMock()
            client = AaClient.from_credentials(creds)
        assert client.retry_policy == DEFAULT_RETRY_POLICY

    def test_custom_policy_propagates(self) -> None:
        creds = _build_creds()
        policy = RetryPolicy(max_retries=6, base_delay=1.0, max_delay=30.0)
        with (
            patch("aa_auto_sdr.api.client.aanalytics2.configure"),
            patch("aa_auto_sdr.api.client.aanalytics2.Login") as login_cls,
            patch("aa_auto_sdr.api.client.aanalytics2.Analytics") as analytics_cls,
        ):
            answer_discovery(login_cls.return_value, [{"globalCompanyId": "co"}])
            analytics_cls.return_value = MagicMock()
            client = AaClient.from_credentials(creds, retry_policy=policy)
        assert client.retry_policy == policy

    def test_discovery_is_retried_on_a_busy_answer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Discovery retries a 429 or a 5xx under the retry policy."""
        monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", lambda _s: None)
        creds = _build_creds()
        with (
            patch("aa_auto_sdr.api.client.aanalytics2.configure"),
            patch("aa_auto_sdr.api.client.aanalytics2.Login") as login_cls,
            patch("aa_auto_sdr.api.client.aanalytics2.Analytics") as analytics_cls,
        ):
            # Discovery answers 429, then 503, then lists the company.
            get_data = answer_discovery(login_cls.return_value, (429, {}), (503, {}), [{"globalCompanyId": "co"}])
            analytics_cls.return_value = MagicMock()
            client = AaClient.from_credentials(creds)
        assert client.company_id == "co"
        assert get_data.call_count == 3

    def test_discovery_is_retried_on_a_failed_connection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A failed connection is retried, and the full budget is used.

        With default `max_retries=3`, total attempts cap at 4 (1 initial
        + 3 retries). 3 failures then success exercises the full retry budget.
        """
        import requests

        monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", lambda _s: None)
        creds = _build_creds()
        down = requests.ConnectionError("connection reset")
        with (
            patch("aa_auto_sdr.api.client.aanalytics2.configure"),
            patch("aa_auto_sdr.api.client.aanalytics2.Login") as login_cls,
            patch("aa_auto_sdr.api.client.aanalytics2.Analytics") as analytics_cls,
        ):
            get_data = answer_discovery(login_cls.return_value, down, down, down, [{"globalCompanyId": "co"}])
            analytics_cls.return_value = MagicMock()
            client = AaClient.from_credentials(creds)
        assert client.company_id == "co"
        assert get_data.call_count == 4

    def test_discovery_emits_retry_attempt_debug_records(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Bootstrap retries emit `retry_attempt` DEBUG records via `log_retry_attempt`,
        so operators can grep them under `--log-format json` alongside fetcher retries.

        Originally an observability gap (bootstrap retries were silent because
        `on_attempt` defaulted to None); pinned by this test.
        """
        import logging as _logging

        monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", lambda _s: None)
        creds = _build_creds()
        with (
            caplog.at_level(_logging.DEBUG, logger="aa_auto_sdr.api.resilience"),
            patch("aa_auto_sdr.api.client.aanalytics2.configure"),
            patch("aa_auto_sdr.api.client.aanalytics2.Login") as login_cls,
            patch("aa_auto_sdr.api.client.aanalytics2.Analytics") as analytics_cls,
        ):
            answer_discovery(login_cls.return_value, (503, {}), (503, {}), [{"globalCompanyId": "co"}])
            analytics_cls.return_value = MagicMock()
            AaClient.from_credentials(creds)
        retry_records = [r for r in caplog.records if "retry_attempt" in r.message]
        # Two retries fired (initial + 2 retries = 3 attempts), so two DEBUG records.
        assert len(retry_records) == 2
        assert all(r.levelname == "DEBUG" for r in retry_records)
        assert all(getattr(r, "error_class", None) == "_BusyAnswer" for r in retry_records)
