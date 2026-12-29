"""`git show <ref>:<path>` wrapper for snapshot resolution.

Subprocess only — we don't want a libgit2 dependency for a single shell-out."""

from __future__ import annotations

import logging
import os
import stat
import subprocess
import threading as _threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aa_auto_sdr.core.exceptions import SnapshotResolveError

# Serializes write operations against the snapshot repo to prevent parallel
# workers (under --batch --workers > 1) from racing on .git/index.lock.
# Spec §3.8: "Workers run sequentially with respect to git operations."
_GIT_LOCK = _threading.Lock()

logger = logging.getLogger(__name__)


def git_show(*, ref: str, path: str, repo_root: Path) -> str:
    """Read `<path>` at git `<ref>` from `repo_root`. Returns file content as string.

    Raises SnapshotResolveError on any non-zero exit (unknown ref, missing path,
    not a git repo). The CLI command will format the message for the user.

    A ref or path starting with '-' is rejected before git runs, so it can never
    be parsed as a git option."""
    for label, value in (("ref", ref), ("path", path)):
        if value.startswith("-"):
            raise SnapshotResolveError(f"git {label} {value!r} must not start with '-'")
    started = time.monotonic()
    try:
        result = subprocess.run(
            ["git", "show", f"{ref}:{path}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as exc:  # git not installed
        raise SnapshotResolveError(f"git binary not found: {exc}") from exc
    except OSError as exc:
        raise SnapshotResolveError(f"git could not be started: {exc}") from exc

    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace").strip() or "(no stderr)"
        raise SnapshotResolveError(f"git show {ref}:{path} failed: {stderr}")
    # Bytes, decoded as UTF-8 like the path reader: text=True would use the
    # locale encoding (cp1252 on Windows) and misread snapshot names.
    try:
        content = result.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SnapshotResolveError(f"git show {ref}:{path}: content is not valid UTF-8: {exc}") from exc
    duration_ms = int((time.monotonic() - started) * 1000)
    logger.debug(
        "git show duration_ms=%s",
        duration_ms,
        extra={"duration_ms": duration_ms},
    )
    return content


# --- v1.15.0: write operations ----------------------------------------------


@dataclass(frozen=True, slots=True)
class GitOpResult:
    """Outcome of a git operation. Used by the pipeline orchestrators."""

    ok: bool
    committed: bool = False
    pushed: bool = False
    commit_sha: str | None = None
    error_kind: str | None = None  # "GitInitError" | "GitCommitError" | "GitPushError" | None
    error_message: str | None = None


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    timeout_s: int = 30,
    check: bool = False,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `git <args>` in `cwd` and return the CompletedProcess.

    Centralizes subprocess invocation so timeouts and capture defaults are
    consistent across write operations. Caller decides whether returncode != 0
    means failure or just "nothing to do" (e.g. `git diff --cached --quiet`).

    Output is decoded as UTF-8, which is what git prints paths in: text=True
    alone would use the locale encoding (cp1252 on Windows) and misread a
    non-ASCII repo path, so the root probe would never match.
    """
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        timeout=timeout_s,
        env=env,
    )


_SNAPSHOT_README = """\
# aa_auto_sdr snapshot store

This directory is a git-versioned audit trail of Adobe Analytics SDR
snapshots, managed by `aa_auto_sdr --git-commit`.

**Do not edit files in this directory manually.** Snapshot files are
written by the tool and committed automatically. Each commit corresponds
to a single SDR build run for one report suite.

To push history to a remote, run `git remote add origin <url>` inside
this directory and re-invoke `aa_auto_sdr --git-commit --git-push`.
"""


def _english() -> dict[str, str]:
    """The environment for a call whose message the tool reads."""
    return {**os.environ, "LC_ALL": "C"}


def is_git_repository(path: Path) -> bool:
    """True iff `path` is the ROOT of a git working tree (not just inside one).

    Uses `git rev-parse --show-toplevel` and compares to the resolved input
    path. Returning True only for the repo root prevents lazy auto-init from
    committing snapshot files into a parent repository when --snapshot-dir
    points to a subdirectory of an unrelated checkout.
    """
    try:
        return _probe_git_repository(path)
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        return False


def _probe_git_repository(path: Path) -> bool:
    """Strict root probe: only a confirmed non-repository permits initialization."""
    try:
        path_mode = path.stat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(path_mode):
        return False
    result = _run_git(["rev-parse", "--show-toplevel"], cwd=path, timeout_s=5, env=_english())
    if result.returncode != 0:
        metadata = path / ".git"
        try:
            metadata.lstat()
        except FileNotFoundError:
            has_metadata = False
        else:
            has_metadata = True
        if "not a git repository" in result.stderr.lower() and not has_metadata:
            return False
        raise RuntimeError(
            f"git repository probe failed: {result.stderr.strip() or result.stdout.strip() or result.returncode}"
        )
    if not result.stdout.strip():
        raise RuntimeError("git repository probe returned an empty root")
    toplevel = Path(result.stdout.strip()).resolve()
    return toplevel == path.resolve()


def git_init_snapshot_repo(snapshot_dir: Path, *, _already_checked: bool = False) -> GitOpResult:
    """Initialize `snapshot_dir` as a git repo and create the initial commit.

    Idempotent: if `snapshot_dir` is already a git repo, returns ok=True
    without re-initializing.

    `_already_checked` is an internal-only optimization for callers (namely
    `git_commit_snapshot`) that have just run `_probe_git_repository(snapshot_dir)`
    themselves and know it returned False — it skips the redundant repeat
    probe. Public/default behavior (`_already_checked=False`) is unchanged:
    this function always verifies for itself unless told not to.

    Side effects on a fresh repo:
    - `git init --initial-branch=main`
    - `git config --local commit.gpgsign false` (avoid unattended GPG prompts)
    - Writes `README.md` identifying the directory as an aa_auto_sdr snapshot store.
    - Creates the initial commit with that README. When the directory already has
      a `README.md`, that file stays as it is and the initial commit is empty.
    """
    try:
        if not _already_checked and _probe_git_repository(snapshot_dir):
            return GitOpResult(ok=True)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        init = _run_git(["init", "--initial-branch=main"], cwd=snapshot_dir)
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        return GitOpResult(ok=False, error_kind="GitInitError", error_message=f"git init/probe failed: {exc}")
    if init.returncode != 0:
        return GitOpResult(
            ok=False,
            error_kind="GitInitError",
            error_message=init.stderr.strip() or init.stdout.strip(),
        )

    try:
        cfg = _run_git(["config", "--local", "commit.gpgsign", "false"], cwd=snapshot_dir)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return GitOpResult(ok=False, error_kind="GitInitError", error_message=f"git config failed: {exc}")
    if cfg.returncode != 0:
        return GitOpResult(
            ok=False,
            error_kind="GitInitError",
            error_message=f"git config commit.gpgsign failed: {cfg.stderr.strip()}",
        )

    readme_path = snapshot_dir / "README.md"
    content = ["--only", "--", "README.md"]
    try:
        if os.path.lexists(readme_path):
            content = ["--allow-empty"]
            add = None
        else:
            readme_path.write_text(_SNAPSHOT_README, encoding="utf-8")
            add = _run_git(["add", "--", "README.md"], cwd=snapshot_dir)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return GitOpResult(ok=False, error_kind="GitInitError", error_message=f"initial README/add failed: {exc}")
    if add is not None and add.returncode != 0:
        return GitOpResult(
            ok=False,
            error_kind="GitInitError",
            error_message=add.stderr.strip(),
        )

    try:
        commit = _run_git(
            ["commit", "-m", "Initial commit: aa_auto_sdr snapshot store", *content],
            cwd=snapshot_dir,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return GitOpResult(ok=False, error_kind="GitInitError", error_message=f"initial commit failed: {exc}")
    if commit.returncode != 0:
        return GitOpResult(
            ok=False,
            error_kind="GitInitError",
            error_message=commit.stderr.strip() or commit.stdout.strip(),
        )

    try:
        sha = _run_git(["rev-parse", "HEAD"], cwd=snapshot_dir)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return GitOpResult(
            ok=False, committed=True, error_kind="GitInitError", error_message=f"initial SHA lookup failed: {exc}"
        )
    if sha.returncode != 0 or not sha.stdout.strip():
        return GitOpResult(
            ok=False,
            committed=True,
            error_kind="GitInitError",
            error_message=f"initial SHA lookup failed: {sha.stderr.strip() or sha.stdout.strip()}",
        )
    commit_sha = sha.stdout.strip()
    logger.info(
        "git_init_repo path=%s initial_commit=%s",
        snapshot_dir,
        commit_sha,
        extra={"path": str(snapshot_dir), "initial_commit": commit_sha},
    )
    return GitOpResult(
        ok=True,
        committed=True,
        commit_sha=commit_sha,
    )


_COMPONENT_TYPES_ORDER = (
    "dimensions",
    "metrics",
    "segments",
    "calculated_metrics",
    "virtual_report_suites",
    "classifications",
)


def generate_commit_message(
    *,
    rsid: str,
    captured_at: str,
    change_summary: Mapping[str, Any] | None,
    watch_cycle: int | None = None,
) -> str:
    """Build the default commit message for a snapshot commit.

    Subject: ``SDR snapshot: <rsid> @ <captured_at>`` truncated to <=72 chars.
    Body: per-component-type counts when `change_summary` is provided, else
    ``Initial snapshot``.
    Footer: ``(watch cycle <n>)`` when `watch_cycle` is provided.
    """
    subject = f"SDR snapshot: {rsid} @ {captured_at}"
    if len(subject) > 72:
        subject = subject[:71] + "…"

    if change_summary is None:
        body = "Initial snapshot"
    else:
        by_type = change_summary.get("by_type", {}) or {}
        lines: list[str] = []
        for ct in _COMPONENT_TYPES_ORDER:
            counts = by_type.get(ct)
            if not counts:
                continue
            if counts.get("suppression_reason"):
                lines.append(f"{ct + ':':<11} not comparable ({counts['suppression_reason']})")
                continue
            a = counts.get("added", 0)
            r = counts.get("removed", 0)
            m = counts.get("modified", 0)
            lines.append(f"{ct + ':':<11} +{a} -{r} ~{m}")
        settings = change_summary.get("settings_changes")
        if settings:
            lines.append(f"{'settings:':<12}{settings} changed")
        body = "\n".join(lines) if lines else "Snapshot updated (no per-type counts available)"

    parts = [subject, "", body]
    if watch_cycle is not None:
        parts.extend(["", f"(watch cycle {watch_cycle})"])
    return "\n".join(parts) + "\n"


def _origin_without_upstream(cwd: Path, *, timeout_s: int) -> bool:
    """True when a remote named `origin` exists and git says that the current branch follows no remote branch.

    Any other failure of the second call leaves that open, so the branch is not given a new upstream."""
    if _run_git(["remote", "get-url", "origin"], cwd=cwd, timeout_s=timeout_s).returncode != 0:
        return False
    upstream = ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"]
    result = _run_git(upstream, cwd=cwd, timeout_s=timeout_s, env=_english())
    return result.returncode != 0 and "no upstream configured" in result.stderr


def git_commit_snapshot(
    snapshot_dir: Path,
    *,
    rsid: str,
    message: str | None,
    push: bool,
    timeout_s: int = 30,
    push_timeout_s: int = 60,  # push is typically slower than local ops
) -> GitOpResult:
    """Stage `<snapshot_dir>/<rsid>/*`, commit, optionally push.

    Auto-inits the snapshot dir as a git repo on first invocation. Skips
    the commit (returns ``ok=True, committed=False``) when there's no
    staged diff. Returns ``error_kind="GitCommitError"`` or
    ``error_kind="GitPushError"`` on failure.

    If `message` is None, generates a default via `generate_commit_message`
    using the RSID and current UTC timestamp. The full per-cycle message
    (with change counts + watch_cycle footer) is built by the caller and
    passed in; this fallback exists for one-shot invocations where the
    caller may not have a change summary handy.

    ``timeout_s`` applies to local git operations (add / commit / rev-parse);
    ``push_timeout_s`` applies to the push subprocess, which may be slower
    over a remote connection (default 60 s vs. 30 s for local ops).

    Thread-safe: all git subprocess calls are serialized via ``_GIT_LOCK``
    so parallel ``--batch --workers > 1`` runs do not race on
    ``.git/index.lock`` (spec §3.8).
    """
    with _GIT_LOCK:
        started = time.monotonic()
        try:
            repo_exists = _probe_git_repository(snapshot_dir)
        except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
            return GitOpResult(ok=False, error_kind="GitInitError", error_message=f"git repository probe failed: {exc}")
        if not repo_exists:
            init = git_init_snapshot_repo(snapshot_dir, _already_checked=True)
            if not init.ok:
                duration_ms = int((time.monotonic() - started) * 1000)
                logger.info(
                    "git_op_failed rsid=%s op=%s error_class=%s duration_ms=%d",
                    rsid,
                    "init",
                    init.error_kind,
                    duration_ms,
                    extra={
                        "rsid": rsid,
                        "op": "init",
                        "error_class": init.error_kind,
                        "duration_ms": duration_ms,
                    },
                )
                return GitOpResult(ok=False, error_kind=init.error_kind, error_message=init.error_message)

        # Nothing to commit if the per-RSID subdir doesn't exist yet — bail
        # before `git add` so we don't surface 'pathspec did not match any files'
        # (modern git's exit-code 128) as a spurious failure.
        rsid_dir = snapshot_dir / rsid
        try:
            if not os.path.exists(rsid_dir):
                tracked = _run_git(["ls-files", "--", f"{rsid}/"], cwd=snapshot_dir, timeout_s=timeout_s)
                if tracked.returncode != 0:
                    return GitOpResult(
                        ok=False,
                        error_kind="GitCommitError",
                        error_message=f"git ls-files failed: {tracked.stderr.strip()}",
                    )
                if not tracked.stdout.strip():
                    return GitOpResult(ok=True, committed=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return GitOpResult(ok=False, error_kind="GitCommitError", error_message=f"git suite lookup failed: {exc}")

        # Stage everything under <rsid>/ (matches cja's pathspec scoping).
        pathspec = f"{rsid}/"
        try:
            add = _run_git(["add", "-A", "--", pathspec], cwd=snapshot_dir, timeout_s=timeout_s)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return GitOpResult(ok=False, error_kind="GitCommitError", error_message=f"git add {pathspec} failed: {exc}")
        if add.returncode != 0:
            duration_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "git_op_failed rsid=%s op=%s error_class=%s duration_ms=%d",
                rsid,
                "commit",
                "GitCommitError",
                duration_ms,
                extra={
                    "rsid": rsid,
                    "op": "commit",
                    "error_class": "GitCommitError",
                    "duration_ms": duration_ms,
                },
            )
            return GitOpResult(
                ok=False,
                error_kind="GitCommitError",
                error_message=f"git add {pathspec} failed: {add.stderr.strip()}",
            )

        # Anything to commit?
        try:
            diff = _run_git(["diff", "--cached", "--quiet", "--", pathspec], cwd=snapshot_dir, timeout_s=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return GitOpResult(
                ok=False, error_kind="GitCommitError", error_message=f"git diff {pathspec} failed: {exc}"
            )
        if diff.returncode == 0:
            # No staged changes; not an error.
            return GitOpResult(ok=True, committed=False)
        if diff.returncode != 1:
            return GitOpResult(
                ok=False,
                error_kind="GitCommitError",
                error_message=f"git diff {pathspec} failed: {diff.stderr.strip() or diff.stdout.strip() or diff.returncode}",
            )

        # Build the message if the caller didn't supply one.
        if message is None:
            from datetime import UTC, datetime

            message = generate_commit_message(
                rsid=rsid,
                captured_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                change_summary=None,
            )

        try:
            commit = _run_git(
                ["commit", "--only", "-m", message, "--", pathspec],
                cwd=snapshot_dir,
                timeout_s=timeout_s,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return GitOpResult(
                ok=False, error_kind="GitCommitError", error_message=f"git commit {pathspec} failed: {exc}"
            )
        if commit.returncode != 0:
            duration_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "git_op_failed rsid=%s op=%s error_class=%s duration_ms=%d",
                rsid,
                "commit",
                "GitCommitError",
                duration_ms,
                extra={
                    "rsid": rsid,
                    "op": "commit",
                    "error_class": "GitCommitError",
                    "duration_ms": duration_ms,
                },
            )
            return GitOpResult(
                ok=False,
                error_kind="GitCommitError",
                error_message=commit.stderr.strip() or commit.stdout.strip(),
            )

        try:
            rev = _run_git(["rev-parse", "HEAD"], cwd=snapshot_dir, timeout_s=5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return GitOpResult(
                ok=False,
                committed=True,
                error_kind="GitCommitError",
                error_message=f"git commit SHA lookup failed: {exc}",
            )
        if rev.returncode != 0 or not rev.stdout.strip():
            return GitOpResult(
                ok=False,
                committed=True,
                error_kind="GitCommitError",
                error_message=f"git commit SHA lookup failed: {rev.stderr.strip() or rev.stdout.strip()}",
            )
        commit_sha = rev.stdout.strip()

        if not push:
            duration_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "git_commit_complete rsid=%s commit_sha=%s pushed=%s duration_ms=%d",
                rsid,
                commit_sha,
                False,
                duration_ms,
                extra={
                    "rsid": rsid,
                    "commit_sha": commit_sha,
                    "pushed": False,
                    "duration_ms": duration_ms,
                },
            )
            return GitOpResult(
                ok=True,
                committed=True,
                pushed=False,
                commit_sha=commit_sha,
            )

        try:
            push_result = _run_git(["push"], cwd=snapshot_dir, timeout_s=push_timeout_s)
            if push_result.returncode != 0 and _origin_without_upstream(snapshot_dir, timeout_s=timeout_s):
                # A repo set up with `git remote add origin <url>` only. The
                # first push has to name the branch, and -u records it.
                push_result = _run_git(["push", "-u", "origin", "HEAD"], cwd=snapshot_dir, timeout_s=push_timeout_s)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return GitOpResult(
                ok=False,
                committed=True,
                commit_sha=commit_sha,
                error_kind="GitPushError",
                error_message=f"git push failed: {exc}",
            )
        if push_result.returncode != 0:
            duration_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "git_op_failed rsid=%s op=%s error_class=%s duration_ms=%d",
                rsid,
                "push",
                "GitPushError",
                duration_ms,
                extra={
                    "rsid": rsid,
                    "op": "push",
                    "error_class": "GitPushError",
                    "duration_ms": duration_ms,
                },
            )
            return GitOpResult(
                ok=False,
                committed=True,
                pushed=False,
                commit_sha=commit_sha,
                error_kind="GitPushError",
                error_message=push_result.stderr.strip() or push_result.stdout.strip(),
            )

        duration_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            "git_commit_complete rsid=%s commit_sha=%s pushed=%s duration_ms=%d",
            rsid,
            commit_sha,
            True,
            duration_ms,
            extra={
                "rsid": rsid,
                "commit_sha": commit_sha,
                "pushed": True,
                "duration_ms": duration_ms,
            },
        )
        return GitOpResult(
            ok=True,
            committed=True,
            pushed=True,
            commit_sha=commit_sha,
        )
