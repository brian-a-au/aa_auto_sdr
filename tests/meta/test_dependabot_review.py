"""Check that the Dependabot review script is the shared copy of the standard.

The script is copied unchanged from bau-claude-skills by standards/sync_dependabot.py.
Its tests live there. Here we only check that nobody edited the copy.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

SCRIPTS = Path(__file__).parents[2] / "scripts"


def test_review_script_matches_the_standard() -> None:
    source = json.loads((SCRIPTS / "dependabot_review.SOURCE.json").read_text(encoding="utf-8"))
    actual = hashlib.sha256((SCRIPTS / "dependabot_review.py").read_bytes()).hexdigest()
    assert source["file"] == "dependabot_review.py"
    assert actual == source["sha256"], (
        "scripts/dependabot_review.py differs from the shared script; run sync_dependabot.py"
    )
