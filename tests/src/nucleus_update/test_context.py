"""The update command's USER root resolves through the shared core roots."""

from pathlib import Path

import pytest

from nucleus.core import roots
from nucleus.core.platform_ import current_host
from nucleus_update import console, context
from tests.src.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def test_user_root_honours_the_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``NUCLEUS_USER_ROOT`` is the root the activation handed this process."""
    override = tmp_path / "override"
    monkeypatch.setenv(roots.USER_ROOT_ENV, str(override))
    assert context.user_root() == override


def test_user_root_agrees_with_core_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The update command returns whatever the shared resolver returns."""
    shared = tmp_path / "shared"
    monkeypatch.setattr(roots, "user_root", lambda _host: shared)
    assert context.user_root() == roots.user_root(current_host())


def test_nixpkgs_pin_evaluates_the_checkout_flake(
    repo: Path, runner: Runner, commands: set[str]
) -> None:
    """An unset pin resolves the checkout flake's nixpkgs installable explicitly."""
    installable = f"{repo / 'src'}#flakeInputs.nixpkgs.outPath"
    runner.answer(
        "nix",
        "eval",
        "--raw",
        "--impure",
        installable,
        stdout="/nix/store/evaluated-nixpkgs\n",
    )
    assert context.nixpkgs_pin(repo) == "/nix/store/evaluated-nixpkgs"
    assert runner.calls == [("nix", "eval", "--raw", "--impure", installable)]


def test_nixpkgs_pin_raises_without_nix(
    repo: Path, runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing nix binary fails the pin resolution instead of returning a placeholder."""
    monkeypatch.setattr(context.shutil, "which", lambda name: None)
    with pytest.raises(console.UpdateError, match="cannot resolve the flake-locked"):
        context.nixpkgs_pin(repo)
    assert runner.calls == []


def test_nixpkgs_pin_reports_a_failed_eval(
    repo: Path, runner: Runner, commands: set[str]
) -> None:
    """A non-zero eval raises with the installable and the stderr detail."""
    installable = f"{repo / 'src'}#flakeInputs.nixpkgs.outPath"
    runner.answer(
        "nix",
        "eval",
        "--raw",
        "--impure",
        installable,
        stderr="error: path does not contain a flake\n",
        returncode=1,
    )
    with pytest.raises(console.UpdateError) as raised:
        context.nixpkgs_pin(repo)
    message = str(raised.value)
    assert "cannot resolve the flake-locked nixpkgs path" in message
    assert installable in message
    assert "path does not contain a flake" in message


def test_nixpkgs_pin_rejects_empty_output(
    repo: Path, runner: Runner, commands: set[str]
) -> None:
    """An empty eval answer raises instead of yielding an empty nixpkgs path."""
    installable = f"{repo / 'src'}#flakeInputs.nixpkgs.outPath"
    runner.answer("nix", "eval", "--raw", "--impure", installable, stdout="\n")
    with pytest.raises(console.UpdateError) as raised:
        context.nixpkgs_pin(repo)
    message = str(raised.value)
    assert "cannot resolve the flake-locked nixpkgs path" in message
    assert installable in message
    assert "empty output" in message


def test_nixpkgs_pin_documents_the_override_and_failure_cases() -> None:
    """The pin resolver documents its environment override and concrete failures."""
    docstring = context.nixpkgs_pin.__doc__ or ""
    assert "NUCLEUS_FLAKE_INPUTS_NIXPKGS" in docstring
    assert "UpdateError" in docstring
    assert "missing" in docstring.lower()
    assert "eval" in docstring.lower()
    assert "empty output" in docstring.lower()
