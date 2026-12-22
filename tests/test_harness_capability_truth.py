"""The harness capability matrix must match the implementations it advertises.

Every command row names a real implementation path, every capability is
implemented somewhere, no harness repeats a command name, hints only list
recorded sources, and every notification row points at a real adapter.
"""

import json
import re
from collections.abc import Mapping
from typing import cast

import pytest

from tests.scripts_support import REPO_ROOT, project_python

"""Public API of this test module (empty)."""
__all__ = ()

"""The machine-checked capability matrix."""
_MATRIX_PATH = REPO_ROOT / "src/nucleus_utils/configs/harness-capabilities.json"

"""The helper that checks argument hints against the matrix sources."""
_HINTCHECK = REPO_ROOT / "tests/fixtures/harness-capability-truth-hintcheck"

"""The prompt tree that must not implement a prompt-tools command."""
_PROMPTS = REPO_ROOT / "src/users/default/agents/prompts"

"""The prompt-tools command names forbidden in prompt files."""
_PROMPT_TOOLS = re.compile(r"copy-user-prompt|repeat-user-prompt")

"""The capabilities the matrix must advertise on at least one harness."""
_CAPABILITIES = ("continue", "copy-prompt", "repeat-prompt")

"""The notification events the contract accepts."""
_ALLOWED_EVENTS = frozenset({"needs-input", "approval", "done"})


def _load_matrix() -> Mapping[str, object]:
    """Return the parsed capability matrix."""
    value: object = json.loads(_MATRIX_PATH.read_text(encoding="utf-8"))
    assert isinstance(value, Mapping), f"{_MATRIX_PATH} is not a JSON object"
    return cast("Mapping[str, object]", value)


def _harnesses() -> Mapping[str, Mapping[str, object]]:
    """Return the matrix's harness map with its nested row types checked."""
    harnesses = _load_matrix().get("harnesses")
    assert isinstance(harnesses, Mapping), "matrix has no harnesses object"
    return cast("Mapping[str, Mapping[str, object]]", harnesses)


def _commands(harness: Mapping[str, object]) -> list[Mapping[str, object]]:
    """Return one harness row's command entries."""
    rows = harness.get("commands")
    assert isinstance(rows, list), "harness row has no commands array"
    return [cast("Mapping[str, object]", row) for row in rows]


def test_no_harness_uses_a_prompt_file_surface() -> None:
    """Rule 1: no command row may use a prompt-file surface."""
    legacy = [
        command
        for harness in _harnesses().values()
        for command in _commands(harness)
        if command.get("surface") == "prompt-file"
    ]
    assert legacy == [], f"{len(legacy)} entries use prompt-file"


@pytest.mark.parametrize("capability", _CAPABILITIES)
def test_every_capability_is_implemented(capability: str) -> None:
    """Rule 4: each advertised capability has at least one implementing command."""
    count = sum(
        1
        for harness in _harnesses().values()
        for command in _commands(harness)
        if command.get("capability") == capability
    )
    assert count > 0, f"capability {capability} advertised nowhere"


def test_no_harness_repeats_a_command_name() -> None:
    """Rule 5: command names are unique within each harness."""
    duplicates: list[str] = []
    for name, harness in _harnesses().items():
        seen: set[str] = set()
        for command in _commands(harness):
            command_name = command.get("name")
            assert isinstance(command_name, str), (
                f"{name}: command without a string name"
            )
            if command_name in seen:
                duplicates.append(f"{name}: {command_name}")
            seen.add(command_name)
    assert duplicates == [], str(duplicates)


def test_each_command_name_is_registered_on_its_path() -> None:
    """Rule 2: every command's implementation path names that command."""
    failures: list[str] = []
    for harness_name, harness in _harnesses().items():
        for command in _commands(harness):
            name = command.get("name")
            path = command.get("path")
            assert isinstance(name, str) and isinstance(path, str)
            try:
                text = (REPO_ROOT / path).read_text(encoding="utf-8")
            except OSError as error:
                failures.append(f"{harness_name} registers {name}: {path} ({error})")
                continue
            if name not in text:
                failures.append(
                    f"{harness_name} registers {name}: {path} does not name it"
                )
    assert failures == [], "\n".join(failures)


def test_argument_hints_list_only_supported_sources() -> None:
    """Rule 3: the hint checker accepts every registered argument hint."""
    completed = project_python((str(_HINTCHECK), str(_MATRIX_PATH), str(REPO_ROOT)))
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_no_prompt_file_implements_a_prompt_tools_command() -> None:
    """Rule 6: prompt files do not stand in for a prompt-tools command."""
    planted = sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in _PROMPTS.rglob("*")
        if path.is_file()
        and _PROMPT_TOOLS.search(path.read_text(encoding="utf-8", errors="replace"))
    )
    assert planted == [], str(planted)


def test_every_harness_has_truthful_notification_rows() -> None:
    """Rule 7: notification rows name allowed events and real adapters."""
    failures: list[str] = []
    harnesses = _harnesses()
    for harness_name, value in harnesses.items():
        rows = value.get("notifications")
        if not isinstance(rows, list):
            failures.append(f"{harness_name}: missing notification rows")
            continue
        for raw_row in rows:
            row = cast("Mapping[str, object]", raw_row)
            event = row.get("event")
            path = row.get("path")
            if event not in _ALLOWED_EVENTS:
                failures.append(
                    f"{harness_name}: notification event {event!r} is not in the contract"
                )
            if not isinstance(path, str) or not (REPO_ROOT / path).is_file():
                failures.append(
                    f"{harness_name}: notification adapter path is missing: {path!r}"
                )
                continue
            adapter = (REPO_ROOT / path).read_text(encoding="utf-8")
            if "send-notification" not in adapter and "continue-turn" not in adapter:
                failures.append(
                    f"{harness_name}: {path} does not invoke the notification contract"
                )
    codex_rows = harnesses.get("codex", {}).get("notifications", [])
    if not isinstance(codex_rows, list) or not any(
        isinstance(row, Mapping) and row.get("event") == "needs-input"
        for row in codex_rows
    ):
        failures.append("codex: no needs-input notification row")
    assert failures == [], "\n".join(failures)
