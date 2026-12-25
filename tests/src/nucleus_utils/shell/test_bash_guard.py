"""The bash version guard library and the entrypoint wiring it protects.

The guard forces failed scripts to name both the required version and the
provisioned-bash remedy, while every standalone bash entry point carries a
floor of 5.1 and ``scripts/bootstrap.sh`` stays within bash 3.2.
"""

import os
import re
import sys
from pathlib import Path

import pytest

from tests.scripts_support import REPO_ROOT, capture

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared bash guard library under test."""
_GUARD_LIB = REPO_ROOT / "src/nucleus_utils/shell/bash-guard.sh"

"""The bash 3.2 interpreter the compatibility checks target."""
_SYSTEM_BASH = Path("/bin/bash")

"""The bootstrap script with the narrow bash 3.2 exception."""
_BOOTSTRAP = REPO_ROOT / "scripts/bootstrap.sh"

"""Android guest payloads that run under the guest's system shell, never host bash."""
_GUEST_SHELL_PREFIX = "src/nucleus_vm/Android/payloads/"

"""Bash 4+/5+ constructs the bootstrap path must avoid."""
_MODERN_BASH_TOKENS = re.compile(r"declare -A|declare -g|mapfile|readarray|coproc|\|&")

"""A numeric guard floor declaration or call, with its two version components."""
_GUARD_FLOOR = re.compile(r"bash_guard_require\s+([0-9]+)\s+([0-9]+)")


def _shell_files() -> tuple[Path, ...]:
    """Return every regular ``.sh`` file under the guarded script roots, sorted."""
    files: list[Path] = []
    for root in (REPO_ROOT / "scripts", REPO_ROOT / "src"):
        for path in root.rglob("*.sh"):
            if path.is_file():
                files.append(path)
    return tuple(sorted(files))


def test_bash_guard_library_exists() -> None:
    """The shared guard library sits at its documented path."""
    assert _GUARD_LIB.is_file(), f"missing {_GUARD_LIB}"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the bash guard protects POSIX bash entry points",
)
def test_bash_guard_parses_under_current_bash() -> None:
    """The guard library parses with the host's current bash."""
    bash = capture(("bash", "-n", str(_GUARD_LIB)))
    assert bash.returncode == 0, f"bash -n exit {bash.returncode}"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the bash guard protects POSIX bash entry points",
)
def test_bash_guard_parses_under_system_bash_32() -> None:
    """The guard library also parses with the system bash 3.2."""
    assert _SYSTEM_BASH.is_file() and os.access(_SYSTEM_BASH, os.X_OK), (
        f"{_SYSTEM_BASH} not available"
    )
    parsed = capture((str(_SYSTEM_BASH), "-n", str(_GUARD_LIB)))
    assert parsed.returncode == 0, (
        f"bash -n exit {parsed.returncode}: {parsed.stdout}{parsed.stderr}"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the bash guard protects POSIX bash entry points",
)
def test_bash_guard_require_fails_with_message() -> None:
    """An unmet requirement names the version, actual bash, and the remedy."""
    completed = capture(
        (
            "bash",
            "-c",
            '. "$1"; bash_guard_require 99 0 check',
            "_",
            str(_GUARD_LIB),
        )
    )
    output = completed.stdout + completed.stderr
    bash_version = capture(("bash", "-c", 'printf "%s" "$BASH_VERSION"')).stdout
    assert completed.returncode != 0, "expected non-zero exit"
    assert "99.0" in output, output
    assert f"but this shell is {bash_version}." in output, output
    assert 'PATH="' in output and "/run/current-system/sw/bin/bash " in output, output


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the bash guard protects POSIX bash entry points",
)
def test_bash_guard_require_passes_when_met() -> None:
    """A requirement met by the running bash exits zero."""
    completed = capture(
        (
            "bash",
            "-c",
            '. "$1"; bash_guard_require 3 2 check',
            "_",
            str(_GUARD_LIB),
        )
    )
    assert completed.returncode == 0, f"exit {completed.returncode}"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the bash guard protects POSIX bash entry points",
)
def test_bash_guard_require_names_actual_script_outside_scripts(
    tmp_path: Path,
) -> None:
    """A script outside ``scripts/`` is named by its actual path in the remedy."""
    script = tmp_path / "outside-scripts-guarded.sh"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "# shellcheck source=/dev/null\n"
        f'. "{_GUARD_LIB}"\n'
        "bash_guard_require 9 9 custom-outside\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    completed = capture(("bash", str(script)))
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, "expected non-zero exit"
    assert str(script) in output and "./scripts/" not in output, (
        f"rc={completed.returncode} output=[{output}]"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the bash guard protects POSIX bash entry points",
)
def test_bootstrap_help_works_under_system_bash_32() -> None:
    """``scripts/bootstrap.sh --help`` works under bash 3.2."""
    assert _SYSTEM_BASH.is_file() and os.access(_SYSTEM_BASH, os.X_OK), (
        f"{_SYSTEM_BASH} not available"
    )
    completed = capture(
        (str(_SYSTEM_BASH), "scripts/bootstrap.sh", "--help"), cwd=REPO_ROOT
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0 and "usage" in output.lower(), (
        f"rc={completed.returncode} output=[{output}]"
    )


def test_bootstrap_avoids_modern_bash_constructs() -> None:
    """The bash 3.2 bootstrap path contains none of the obvious newer constructs."""
    text = _BOOTSTRAP.read_text(encoding="utf-8")
    found = sorted(set(_MODERN_BASH_TOKENS.findall(text)))
    assert found == [], f"found 4+/5+ construct tokens: {found}"


def test_bash_guard_floor_policy() -> None:
    """Bootstrap declares 3 2; every other numeric guard floor is at least 5.1."""
    violations: list[str] = []
    for path in _shell_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if "bash_guard_require" not in line:
                continue
            match = _GUARD_FLOOR.search(line)
            if match is None:
                continue
            major, minor = int(match.group(1)), int(match.group(2))
            if rel == "scripts/bootstrap.sh":
                if (major, minor) != (3, 2):
                    violations.append(
                        f"{rel}:{number}: bootstrap-path exception must declare "
                        f"3 2 (got {major} {minor})"
                    )
            elif major < 5 or (major == 5 and minor < 1):
                violations.append(
                    f"{rel}:{number}: must declare at least 5 1 (got {major} {minor})"
                )
    assert violations == [], "\n".join(violations)


def test_every_standalone_script_has_a_bash_guard() -> None:
    """Every standalone bash script has a guard or a structural exemption."""
    unguarded: list[str] = []
    for path in _shell_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel in {
            "src/nucleus_utils/shell/bash-guard.sh",
            "src/nucleus_utils/shell/bootstrap-output.sh",
            "src/nucleus_utils/shell/safe-delete-shim.sh",
        }:
            continue
        if rel.startswith(_GUEST_SHELL_PREFIX):
            # WHY: guest-system shell payloads are not host bash entry points.
            continue
        if "bash_guard_require" not in path.read_text(encoding="utf-8"):
            unguarded.append(rel)
    assert unguarded == [], f"unguarded scripts: {unguarded}"
