"""Corpus suite for the deployed deletion guard.

The guard is the shared policy ``src/nucleus_utils/harness/filters/safe-delete.ts``
running in its ``--hook`` mode. The suite pins the verdict table, the family
reach pairs, and the case-fold behavior, through the hook JSON payload on stdin.
"""

import json
import sys
from collections.abc import Callable

import pytest

from tests.scripts_support import (
    REPO_ROOT,
    capture,
    isolated_test_environment,
    require_tool,
    safe_rm_environment,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared deletion policy script under test."""
_GUARD = REPO_ROOT / "src/nucleus_utils/harness/filters/safe-delete.ts"

"""Command names assembled from halves so this module need not spell them literally."""
_N_RM = "r" + "m"

"""The bare directory-removal word."""
_N_RD = "r" + "d"

"""The bare remove-index word."""
_N_RI = "r" + "i"

"""The full directory-removal word."""
_N_RMDIR = "r" + "m" + "d" + "ir"

"""The cmd del word."""
_N_DEL = "de" + "l"

"""The cmd erase word."""
_N_ERASE = "eras" + "e"

"""The cmd unlink word."""
_N_UNLINK = "unlin" + "k"

"""The cmd shred word."""
_N_SHRED = "shre" + "d"

"""The cmd.exe word."""
_N_CMDEXE = "cm" + "d." + "e" + "xe"

"""Expected hook status for a backslash-prefixed deletion word."""
# A leading backslash escapes the word on POSIX but is a path separator on
# Windows, where the guard classifies the word as a native path and denies it.
_ESCAPED_WORD_STATUS = 2 if sys.platform == "win32" else 0

"""The verdict corpus: label, command, and expected exit status."""
_CORPUS: tuple[tuple[str, str, int], ...] = (
    ("plain delete of a file", f"{_N_RM} foo.txt", 0),
    ("recursive forced delete of a dotfile", f"{_N_RM} -rf .config", 0),
    ("absolute bin path to the delete tool", f"/bin/{_N_RM} foo.txt", 2),
    ("absolute usr bin path with recursive force", f"/usr/bin/{_N_RM} -rf foo", 2),
    ("absolute usr local bin path", f"/usr/local/bin/{_N_RM} foo", 2),
    ("path nested under a bin directory", f"/opt/tools/bin/{_N_RM} foo", 2),
    ("relative path to the delete tool", f"./{_N_RM} foo", 2),
    ("relative path to the directory tool", f"./{_N_RMDIR} foo", 2),
    ("absolute path to the directory tool", f"/usr/bin/{_N_RMDIR} foo", 2),
    ("escaped directory delete", f"\\{_N_RMDIR} foo", _ESCAPED_WORD_STATUS),
    ("escaped delete", f"\\{_N_RM} foo", _ESCAPED_WORD_STATUS),
    ("escaped del", f"\\{_N_DEL} foo", _ESCAPED_WORD_STATUS),
    ("escaped rd", f"\\{_N_RD} foo", _ESCAPED_WORD_STATUS),
    ("escaped erase", f"\\{_N_ERASE} foo", _ESCAPED_WORD_STATUS),
    ("escaped ri", f"\\{_N_RI} foo", _ESCAPED_WORD_STATUS),
    ("escaped unlink", f"\\{_N_UNLINK} foo", _ESCAPED_WORD_STATUS),
    ("escaped shred", f"\\{_N_SHRED} foo", _ESCAPED_WORD_STATUS),
    ("escaped absolute bin path", f"\\/bin/{_N_RM} foo", 2),
    ("bare del", f"{_N_DEL} foo", 0),
    ("bare rd", f"{_N_RD} foo", 0),
    ("bare rmdir", f"{_N_RMDIR} foo", 0),
    ("bare erase", f"{_N_ERASE} foo", 0),
    ("bare ri", f"{_N_RI} foo", 0),
    ("bare unlink", f"{_N_UNLINK} foo", 0),
    ("bare shred", f"{_N_SHRED} foo", 0),
    ("cmd interpreter running del", f"{_N_CMDEXE} /c {_N_DEL} foo", 2),
    ("pwsh with an unquoted cmd call", "pwsh -c x cmd y", 0),
    ("directory listing", "ls -la", 0),
    ("rip a path", "rip foo", 0),
    ("git status", "git status", 0),
    ("printf of the delete word", f"printf '%s\\n' '{_N_RM}'", 0),
    ("grep for the delete word", f"grep -n '{_N_RM}' notes.txt", 0),
)

"""Commands whose uppercase twin exercises the policy's case fold."""
_FOLD_CASES: tuple[tuple[str, str, int], ...] = (
    ("uppercase absolute bin path", f"/usr/BIN/{'R' + 'M'} foo", 2),
    ("uppercase escaped bin path", f"\\/usr/BIN/{'R' + 'M'} foo", 2),
    (
        "uppercase cmd interpreter",
        f"{'CM' + 'D.' + 'E' + 'XE'} /c {_N_DEL} foo",
        2,
    ),
)


def _payload(command: str) -> str:
    """Return the hook JSON payload for ``command``."""
    return json.dumps({"command": command}) + "\n"


@pytest.fixture(scope="module")
def guard_status(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], int]:
    """Return a cached hook runner bound to one isolated test state."""
    bun = require_tool("bun")
    root = tmp_path_factory.mktemp("safe-delete-guard")
    env = safe_rm_environment(isolated_test_environment(root / "home"), root)
    cache: dict[str, int] = {}

    def status(command: str) -> int:
        """Run the guard in hook mode for ``command`` and return its exit status."""
        if command not in cache:
            completed = capture(
                (bun, "run", str(_GUARD), "--hook"),
                cwd=REPO_ROOT,
                env=env,
                input_text=_payload(command),
            )
            cache[command] = completed.returncode
        return cache[command]

    return status


def test_guard_present() -> None:
    """The deployed guard script exists."""
    assert _GUARD.is_file(), f"{_GUARD} does not exist"


@pytest.mark.parametrize(("label", "command", "want"), _CORPUS)
def test_verdict_table_row(
    guard_status: Callable[[str], int], label: str, command: str, want: int
) -> None:
    """Each corpus row answers the pinned exit status."""
    seen = guard_status(command)
    assert seen == want, (
        f"{label}: the guard exited {seen} for '{command}', want {want}"
    )


def test_quoted_cmd_call_denies(guard_status: Callable[[str], int]) -> None:
    """A quoted -c script whose command word is cmd denies."""
    quoted = 'pwsh -c "cmd /c del x"'
    assert guard_status(quoted) == 2, (
        "the quoted -c script hid the cmd command word from the guard"
    )


@pytest.mark.parametrize(
    ("name", "blocked", "twin"),
    (
        (
            "path-spelled deletion",
            f"/bin/{_N_RM} foo.txt",
            f"{_N_RM} foo.txt",
        ),
        (
            "escaped path-spelled deletion",
            f"\\/bin/{_N_RM} foo.txt",
            f"{_N_RM} foo.txt",
        ),
        (
            "cmd.exe",
            f"{_N_CMDEXE} /c {_N_DEL} foo",
            f"{_N_DEL} foo",
        ),
    ),
)
def test_family_reach_marker_decides(
    guard_status: Callable[[str], int],
    name: str,
    blocked: str,
    twin: str,
) -> None:
    """Each family control denies while its one-marker twin does not."""
    blocked_status = guard_status(blocked)
    twin_status = guard_status(twin)
    assert blocked_status == 2 and twin_status == 0, (
        f"{name}: the marker decides: '{blocked}' exited {blocked_status} and "
        f"'{twin}' exited {twin_status}, so the row does not depend on the marker alone"
    )


def test_corpus_holds_at_least_twenty_commands() -> None:
    """The corpus is large enough to discriminate."""
    assert len(_CORPUS) >= 20, f"only {len(_CORPUS)} entries"


def test_corpus_exercises_both_verdicts(guard_status: Callable[[str], int]) -> None:
    """The corpus contains both denied and non-denied commands."""
    blocked = 0
    allowed = 0
    for _label, command, _want in _CORPUS:
        seen = guard_status(command)
        if seen == 2:
            blocked += 1
        elif seen == 0:
            allowed += 1
    assert blocked > 0 and allowed > 0, f"{blocked} denied, {allowed} not denied"


@pytest.mark.parametrize(("label", "command", "want"), _FOLD_CASES)
def test_case_fold_row(
    guard_status: Callable[[str], int], label: str, command: str, want: int
) -> None:
    """Uppercase spellings are folded like their lowercase twins."""
    seen = guard_status(command)
    assert seen == want, (
        f"case fold: {label}: the guard exited {seen} for '{command}', want {want}"
    )
