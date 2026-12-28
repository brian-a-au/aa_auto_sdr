"""The harness covers every action, and each of its command lines works."""

from __future__ import annotations

import pytest

from tests.contracts._harness import _PSEUDO_ACTIONS, ACTIONS, Workspace, parser_actions


def test_every_parser_action_has_a_command_line() -> None:
    assert set(ACTIONS) - _PSEUDO_ACTIONS == parser_actions()


# The Notion modes need a Notion stub.
_OFFLINE = [name for name, action in ACTIONS.items() if not action.notion]


@pytest.mark.parametrize("name", _OFFLINE)
def test_action_succeeds_in_the_workspace(ws: Workspace, name: str) -> None:
    stdin = {"interactive": "1\n", "profile_add": "o@AdobeOrg\nclient\nsecret\nscope\n"}.get(name, "")
    result = ws.action(name, stdin=stdin)
    assert result.escaped is None, result
    assert result.code == 0, result
