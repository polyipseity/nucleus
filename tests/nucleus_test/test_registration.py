"""Tests for the machine age key path and the prerequisites a test step declares."""

from pathlib import Path

import pytest

from nucleus.core.platform_ import Host, current_host
from nucleus.core.steps import skip_state
from nucleus_test import registration
from nucleus_test.checks import registered
from nucleus_test.registration import machine_key_path, prerequisite_unmet

"""Public API of this test module (empty)."""
__all__ = ()

"""The platform token, so a Windows run can skip the override it ignores."""
_WINDOWS = current_host() is Host.WINDOWS


@pytest.mark.skipif(_WINDOWS, reason="the override is ignored on Windows")
def test_machine_key_path_honours_the_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The CI override wins over the managed SYSTEM path."""
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(tmp_path / "key.txt"))

    assert machine_key_path() == tmp_path / "key.txt"


@pytest.mark.skipif(_WINDOWS, reason="the override is ignored on Windows")
def test_machine_key_path_ignores_an_empty_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty override is not a path, so the managed location is used."""
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", "")

    assert machine_key_path().name == "machine.txt"
    assert machine_key_path().is_absolute()


@pytest.mark.skipif(_WINDOWS, reason="the override is ignored on Windows")
def test_a_present_key_satisfies_the_prerequisite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A key the caller supplied is the only thing the prerequisite asks about."""
    key = tmp_path / "machine.txt"
    key.write_text("AGE-SECRET-KEY-1\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(key))

    assert prerequisite_unmet("sops-machine-key") is False


@pytest.mark.skipif(_WINDOWS, reason="the override is ignored on Windows")
def test_a_missing_key_leaves_the_prerequisite_unmet(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A path that names no file is not a key."""
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(tmp_path / "absent.txt"))

    assert prerequisite_unmet("sops-machine-key") is True


def test_the_nix_prerequisite_is_unmet_only_on_a_windows_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``prerequisite_unmet`` answers for the host, not for whatever is on PATH."""
    monkeypatch.setattr(registration, "current_host", lambda: Host.WINDOWS)
    assert prerequisite_unmet("nix") is True

    monkeypatch.setattr(registration, "current_host", lambda: Host.MACOS)
    assert prerequisite_unmet("nix") is False


def test_only_the_nix_dependent_steps_skip_on_a_host_without_nix() -> None:
    """Windows still runs the PowerShell lint and the script suites."""

    def windows(token: str) -> bool:
        """Answer the prerequisite for a host without Nix."""
        return token == "nix"

    assert {
        step.id: skip_state(step, scoped=False, unmet=windows) for step in registered()
    } == {
        "nix-tests": "not applicable (requires: nix)",
        "powershell-lint-test": None,
        "pytest": None,
        "system-config-eval": "not applicable (requires: nix)",
        "script-and-framework-tests": None,
    }
