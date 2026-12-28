"""Import every module of the installed package.

`-V` and `--help` import almost nothing, so they pass when a dependency is
missing or too new. The release checks run this script in a new environment
that holds the wheel and only what pip installs with it.

Exits 0 when every import works, 1 otherwise."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import traceback

import aa_auto_sdr


def main() -> int:
    names = [m.name for m in pkgutil.walk_packages(aa_auto_sdr.__path__, "aa_auto_sdr.")]
    failed = 0
    for name in names:
        if name.endswith(".__main__"):
            continue
        try:
            importlib.import_module(name)
        except Exception:
            failed += 1
            print(f"error: cannot import {name}\n{traceback.format_exc()}", file=sys.stderr)
    print(f"{len(names) - failed} of {len(names)} modules can be imported from {aa_auto_sdr.__path__[0]}")
    return 1 if failed or not names else 0


if __name__ == "__main__":
    sys.exit(main())
