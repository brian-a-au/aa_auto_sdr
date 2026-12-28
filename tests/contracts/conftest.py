from collections.abc import Generator

import pytest

from tests.contracts._harness import ws  # noqa: F401  (fixture)


def _plain(text: str) -> str:
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport() -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Contract tests print half characters (`\\ud800`). pytest-xdist cannot send one, and the worker would crash."""
    report = yield
    report.sections = [(name, _plain(text)) for name, text in report.sections]
    if report.longrepr is not None and _plain(str(report.longrepr)) != str(report.longrepr):
        report.longrepr = _plain(str(report.longrepr))
    return report
