"""Pytest fixtures and auto-marker classification."""

import inspect
import logging
import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
_STATE = pytest.StashKey[tuple[dict[str, str], str]]()


def _process_state() -> tuple[dict[str, str], str]:
    # pytest itself writes the name of the running test.
    return {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}, os.getcwd()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> Iterator[None]:
    item.stash[_STATE] = _process_state()
    yield


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item) -> Iterator[None]:
    """Fail a test that leaves another environment or working folder behind.

    The next test in the process would run with it, and pass or fail with the
    order of the tests. This runs after ``monkeypatch`` has undone its changes."""
    yield
    before, after = item.stash[_STATE], _process_state()
    if before != after:
        os.environ.clear()
        os.environ.update(before[0])
        os.chdir(before[1])
        changed = sorted({name for name, _ in before[0].items() ^ after[0].items()})
        pytest.fail(f"the test left changes behind: {changed or 'working folder'}. Use monkeypatch.setenv or chdir.")


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """Undo root-logger changes a test makes, such as ``setup_logging()``.

    ``setup_logging()`` attaches a ``StreamHandler`` bound to ``sys.stderr``,
    which inside a test is that test's capture stream. Left in place, the next
    test on the same process logs through a handler whose stream pytest has
    closed, and the resulting ``--- Logging error ---`` lands in that test's
    stderr. Under pytest-xdist this depends on which tests share a worker.
    pytest's own capture handlers are left for pytest to manage.
    """
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    for handler in root.handlers[:]:
        if handler not in handlers and not type(handler).__module__.startswith("_pytest"):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


@pytest.fixture(autouse=True)
def _clear_notion_data_source_cache() -> None:
    """Reset the module-level Notion data-source cache before every test.

    Prevents the cache in :mod:`aa_auto_sdr.output.notion_database` from
    leaking state between tests that reuse the same database id (e.g. ``"db1"``
    or ``"db-repair"``).
    """
    try:
        from aa_auto_sdr.output.notion_database import clear_data_source_cache

        clear_data_source_cache()
    except ImportError:
        pass  # module not yet imported — nothing to clear


_CREDENTIAL_VARIABLES = ("ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "AA_PROFILE", "NOTION_TOKEN")
# Every other variable that src/ reads. tests/meta/test_test_rules.py compares both lists with the code.
_SETTING_VARIABLES = (
    "GITHUB_STEP_SUMMARY",
    "LOG_LEVEL",
    "NO_COLOR",
    "NOTION_PARENT_PAGE_ID",
    "NOTION_REGISTRY_COMPANY",
    "NOTION_REGISTRY_DATABASE_ID",
)

# Git reads no file outside of HOME. The checkout may belong to another user in CI, and git refuses that by default.
_GIT_SETTINGS = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "safe.directory",
    "GIT_CONFIG_VALUE_0": "*",
}


@pytest.fixture(autouse=True)
def _hide_developer_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """Keep the developer's own credentials out of every test.

    Every variable that the tool reads is cleared, and HOME points at an empty
    temporary folder, so no test reads a real profile under ``~/.aa`` or the
    developer's git settings, e.g. a signing key or a hook folder. The
    ``--config`` path and the printed-once notices are reset too, because
    tests share one process. A test that needs a source sets it itself.
    """
    from aa_auto_sdr.core import credentials, notices

    for name in (*_CREDENTIAL_VARIABLES, *_SETTING_VARIABLES):
        monkeypatch.delenv(name, raising=False)
    for name in [n for n in os.environ if n.startswith("GIT_") or n == "XDG_CONFIG_HOME"]:
        monkeypatch.delenv(name)
    for name, value in _GIT_SETTINGS.items():
        monkeypatch.setenv(name, value)
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path_factory.mktemp("work"))
    credentials.set_config_path(None)
    notices.reset()
    yield
    credentials.set_config_path(None)
    notices.reset()


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse outbound connections so no test reaches Adobe or Notion.

    A developer checkout can hold real credentials (``config.json``,
    ``~/.aa/orgs/``); a test that resolves them by accident must fail here
    instead of calling the live API. Loopback and Unix sockets stay allowed.
    """
    import socket

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _check(sock: socket.socket, address: object) -> None:
        if sock.family == getattr(socket, "AF_UNIX", None):
            return
        host = address[0] if isinstance(address, tuple) else address
        if host not in _LOOPBACK_HOSTS:
            raise RuntimeError(f"network access is disabled in tests (tried {address!r})")

    def guarded_connect(sock: socket.socket, address: object) -> None:
        _check(sock, address)
        return real_connect(sock, address)

    def guarded_connect_ex(sock: socket.socket, address: object) -> int:
        _check(sock, address)
        return real_connect_ex(sock, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)


# A child process has no socket guard. A proxy that nothing listens on stops its web requests.
# Lower case, since that wins over upper case.
_NO_WEB = dict.fromkeys(("http_proxy", "https_proxy", "all_proxy"), "http://127.0.0.1:9") | {"no_proxy": ""}


def child_process_leaks(command: object, env: Mapping[str, str], cwd: Path) -> list[str]:
    """What a Python child process of a test could see of the developer: credentials, home, checkout."""
    parts = [str(part) for part in command] if isinstance(command, list | tuple) else str(command).split()
    is_tool = bool(parts) and Path(parts[0]).stem.replace("-", "_") == "aa_auto_sdr"
    if not (is_tool or (parts and parts[0] == sys.executable)):
        return []  # git and other programs do not read Adobe credentials
    # Both names on every system, so that a test which forgets the one of Windows fails here too.
    homes = {Path(env.get(name, str(REAL_HOME))).resolve() for name in ("HOME", "USERPROFILE")}
    leaks = [f"env has {name}" for name in _CREDENTIAL_VARIABLES if name in env and env[name] == REAL_ENV.get(name)]
    if REAL_HOME in homes:
        leaks.append("HOME is the real home")
    # A script may run in the checkout. The tool may not: it reads config.json and .env there.
    if (is_tool or "aa_auto_sdr" in parts) and cwd.resolve().is_relative_to(REPO):
        leaks.append(f"cwd is in the checkout: {cwd}")
    return leaks


REAL_ENV = dict(os.environ)
REAL_HOME = Path.home().resolve()


@pytest.fixture(autouse=True)
def _isolate_child_processes(_hide_developer_credentials: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse to start a Python child process that could reach the developer's own data.

    A child inherits the environment and the working folder that the fixtures
    above set. A test that passes its own ``env=`` or ``cwd=`` can undo that."""
    real_init = subprocess.Popen.__init__
    signature = inspect.signature(real_init)

    def guarded(self: subprocess.Popen, *args: object, **kwargs: object) -> None:
        given = signature.bind(self, *args, **kwargs).arguments
        env = dict(os.environ if given.get("env") is None else given["env"])
        if leaks := child_process_leaks(given["args"], env, Path(given.get("cwd") or Path.cwd())):
            raise RuntimeError(f"start the tool with a temporary HOME and cwd, without credentials: {leaks}")
        given["env"] = env | _NO_WEB
        given.pop("self")
        real_init(self, **given)

    monkeypatch.setattr(subprocess.Popen, "__init__", guarded)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--reverse-order", action="store_true", help="run the tests in reverse order")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Auto-apply `unit` marker to anything not otherwise marked."""
    other_markers = {"integration", "smoke", "e2e"}
    for item in items:
        if not any(m.name in other_markers for m in item.iter_markers()):
            item.add_marker(pytest.mark.unit)
    if config.getoption("--reverse-order"):
        items.reverse()
