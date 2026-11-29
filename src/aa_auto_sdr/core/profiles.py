"""Profile CRUD under <base>/orgs/<name>/config.json."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
from pathlib import Path
from typing import Any

from aa_auto_sdr.core import notices
from aa_auto_sdr.core.credentials import STRICT_LOOKUP_RELEASE
from aa_auto_sdr.core.exceptions import ConfigError
from aa_auto_sdr.core.json_io import write_json

logger = logging.getLogger(__name__)


def default_base() -> Path:
    """Default profile root: ~/.aa/"""
    return Path(os.environ.get("HOME", "~")).expanduser() / ".aa"


_NAME_MAX = 64
_NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_NAME_RULE = (
    "letters, digits, dots, underscores and hyphens, starting with a letter or a digit, "
    f"{_NAME_MAX} characters or fewer"
)

# The release that refuses to read a profile whose name breaks the name rule.
# It is the release that makes the credential lookup strict. This release
# reads such a profile with a warning and refuses to write into its folder.
# known-differences.json names the same release for rule L1.4.
STRICT_PROFILE_NAME_RELEASE = STRICT_LOOKUP_RELEASE


def _name_problem(name: str) -> str | None:
    """The reason a name breaks the profile name rule, or None when it keeps it."""
    if name == "":
        return "the name is empty"
    if name in (".", ".."):
        return "the name cannot be '.' or '..'"
    if "/" in name or "\\" in name:
        return "the name cannot contain '/' or '\\'"
    if len(name) > _NAME_MAX:
        return f"the name is longer than {_NAME_MAX} characters"
    if not name[0].isascii() or not name[0].isalnum():
        return "the name must start with a letter or a digit"
    if not _NAME_PATTERN.match(name):
        return "the name can hold letters, digits, dots, underscores and hyphens only"
    return None


def _name_error(message: str) -> ConfigError:
    error = ConfigError(message)
    error.code = "invalid_profile_name"
    return error


def validate_profile_name(name: str) -> None:
    """Refuse a name that breaks the profile name rule.

    A name holds letters, digits, dots, underscores and hyphens only. It
    starts with a letter or a digit, and it is 64 characters or fewer.
    Raises ConfigError (exit 10, code `invalid_profile_name`) with the reason."""
    reason = _name_problem(name)
    if reason is not None:
        raise _name_error(f"invalid profile name '{name}': {reason}")


def _is_one_folder_under_orgs(name: str, base: Path | None) -> bool:
    """True when `name` is one plain folder name, so it cannot leave orgs/."""
    if name in ("", ".", "..") or "/" in name or "\\" in name or "\x00" in name:
        return False
    orgs = (base or default_base()) / "orgs"
    built = orgs / name
    return built.parent == orgs and built.name == name


def _old_folder(name: str, base: Path | None) -> bool:
    """True for a profile folder that exists under a plain name that breaks the rule."""
    return (
        _name_problem(name) is not None
        and _is_one_folder_under_orgs(name, base)
        and os.path.isdir(_profile_dir(name, base))
    )


def check_profile_name(name: str, *, base: Path | None = None, write: bool = False) -> None:
    """Check a profile name before any path is built from it.

    Every command that reads or writes a profile, or its snapshot folder,
    calls this. A name that breaks the name rule raises ConfigError. One
    exception keeps profiles readable that were created before the rule: a
    name that is one plain folder name and already has a folder under orgs/
    is accepted for reading, with one warning. Pass `write=True` when the
    command writes into the profile folder. Such a folder is then refused,
    and the error gives the command that renames it. A name with a path
    separator, or `.` or `..`, is always refused, so it never reaches a path."""
    if write:
        reason = _name_problem(name)
        if reason is not None and _old_folder(name, base):
            raise _name_error(
                f"invalid profile name '{name}': {reason}. The tool does not write into a profile folder "
                f"with this name. It still reads the profile until release {STRICT_PROFILE_NAME_RELEASE}. "
                + _how_to_rename(name, base)
            )
    warning = profile_name_warning(name, base=base)
    if warning:
        notices.say("warning", warning)


def profile_name_warning(name: str, *, base: Path | None = None) -> str | None:
    """The check of `check_profile_name` for reading, with the warning returned and not printed.

    The credential lookup uses it, so that the warning is also in the lookup
    result and in the config check JSON. Returns None for a name that keeps
    the rule."""
    if _name_problem(name) is None:
        return None
    if not _old_folder(name, base):
        validate_profile_name(name)  # raises
    return (
        f"profile name '{name}' breaks the profile name rule ({_NAME_RULE}). This release still reads "
        "the profile, but it does not write into the profile folder. "
        f"Release {STRICT_PROFILE_NAME_RELEASE} will refuse to read it too. " + _how_to_rename(name, base)
    )


def suggest_profile_name(name: str, *, base: Path | None = None) -> str:
    """A name that keeps the rule, made from `name`, with no folder under orgs/ yet.

    Each run of characters that a name cannot hold becomes one hyphen. The
    characters before the first letter or digit are dropped, and the name is
    cut to 64 characters. When a folder of that name exists, `-2`, `-3` and so
    on is added."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", name)
    stem = re.sub(r"^[^A-Za-z0-9]+", "", stem)
    stem = re.sub(r"-+\Z", "", stem[:_NAME_MAX]) or "profile"
    orgs = (base or default_base()) / "orgs"
    candidate, number = stem, 1
    while os.path.lexists(orgs / candidate):
        number += 1
        suffix = f"-{number}"
        candidate = stem[: _NAME_MAX - len(suffix)] + suffix
    return candidate


def _windows_shell() -> bool:
    return os.name == "nt"


def _how_to_rename(name: str, base: Path | None) -> str:
    """The sentences that tell how to rename an old profile folder, with the command."""
    orgs = (base or default_base()) / "orgs"
    new = suggest_profile_name(name, base=base)
    old_path, new_path = str(orgs / name), str(orgs / new)
    if _windows_shell():

        def quote(text: str) -> str:
            return "'" + text.replace("'", "''") + "'"

        command = f"Move-Item -LiteralPath {quote(old_path)} -Destination {quote(new_path)}"
    else:
        # Double quotes read best. A path with a character that the shell
        # reads inside double quotes gets shell quoting, and so do both paths.
        if any(char in old_path + new_path for char in '"$`\\!'):
            command = f"mv {shlex.quote(old_path)} {shlex.quote(new_path)}"
        else:
            command = f'mv "{old_path}" "{new_path}"'
    return (
        "Renaming the folder keeps the credential and the snapshots, and you then use the profile name "
        f"'{new}'. To rename it, run: {command}"
    )


def _profile_dir(name: str, base: Path | None) -> Path:
    return (base or default_base()) / "orgs" / name


def snapshot_dir(name: str, *, base: Path | None = None, write: bool = False) -> Path:
    """The snapshot folder of a profile: `<base>/orgs/<name>/snapshots`.

    Checks the name first, so a name cannot point outside the profiles folder.
    Pass `write=True` when the caller writes into the folder. Raises
    ConfigError (exit 10) for an invalid name."""
    check_profile_name(name, base=base, write=write)
    return _profile_dir(name, base) / "snapshots"


def profile_config_path(name: str, *, base: Path | None = None) -> Path:
    """The path of a profile's config.json. Call `check_profile_name` first."""
    return _profile_dir(name, base) / "config.json"


def read_profile(name: str, *, base: Path | None = None) -> dict[str, Any]:
    """Read a profile's config.json. Raises ConfigError if the name is invalid or the profile is missing."""
    check_profile_name(name, base=base)
    path = _profile_dir(name, base) / "config.json"
    if not os.path.exists(path):
        error = ConfigError(f"Profile '{name}' not found at {path}")
        error.code = "profile_not_found"
        raise error
    data = read_config_object(path, f"Profile '{name}'")
    logger.debug("profile read")
    return data


def read_config_object(path: Path, label: str) -> dict[str, Any]:
    """Read a JSON credentials file that must hold one object.

    A file that cannot be opened, is not UTF-8 JSON, or holds something other
    than an object raises ConfigError (exit 10) naming `label` and the path.
    Its code is `file_unreadable`, the error code of the Adobe credentials
    standard for a file that the lookup cannot use."""
    try:
        # utf-8-sig: Windows PowerShell 5 writes UTF-8 with a byte-order mark.
        with path.open(encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise unreadable_file_error(f"{label}: could not read {path}: {exc.strerror or exc}") from exc
    except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError
        raise unreadable_file_error(f"{label}: {path} is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise unreadable_file_error(f"{label}: {path} must hold a JSON object, got {type(data).__name__}")
    return data


def unreadable_file_error(message: str) -> ConfigError:
    """A ConfigError with the code `file_unreadable`."""
    error = ConfigError(message)
    error.code = "file_unreadable"
    return error


def write_profile(name: str, data: dict[str, Any], *, base: Path | None = None) -> Path:
    """Write a profile's config.json (overwrites). Returns the file path.

    New folders are created with mode 0700 and the file is written with mode 0600."""
    check_profile_name(name, base=base, write=True)
    path = _profile_dir(name, base) / "config.json"
    _make_private_dirs(path.parent)
    write_json(path, data)
    logger.debug("profile written")
    return path


def _make_private_dirs(folder: Path) -> None:
    """Create `folder` and its missing parents with mode 0700.

    A folder that already exists keeps its mode. Windows ignores the mode."""
    missing: list[Path] = []
    current = folder
    while not os.path.isdir(current) and current != current.parent:
        missing.append(current)
        current = current.parent
    for new_folder in reversed(missing):
        try:
            os.mkdir(new_folder, 0o700)
        except FileExistsError:  # another process created it first
            continue


def readable_by_others(path: Path) -> bool:
    """True when the group or other users can read the file. Always False on Windows.

    The check follows a symlink, so the mode is the mode of the target."""
    if os.name == "nt":
        return False
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return bool(mode & 0o044)


def list_profiles(*, base: Path | None = None) -> list[str]:
    """List profile names in sorted order."""
    root = (base or default_base()) / "orgs"
    if not os.path.exists(root):
        logger.debug("list_profiles count=0", extra={"count": 0})
        return []
    out = sorted(p.name for p in root.iterdir() if os.path.isdir(p))
    logger.debug("list_profiles count=%s", len(out), extra={"count": len(out)})
    return out
