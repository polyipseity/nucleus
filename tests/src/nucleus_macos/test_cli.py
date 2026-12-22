"""Behaviour of the ``nucleus_macos`` step dispatcher."""

import importlib
from collections.abc import Sequence
from types import ModuleType

import pytest

from nucleus_macos import _support, cli

"""Public API of this test module (empty)."""
__all__ = ()


def test_no_step_module_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """An empty command line reports the hidden-route error and exits 2."""
    assert cli.main(()) == 2
    assert (
        capsys.readouterr().err
        == "nucleus apply internal macos: error: no step module given\n"
    )


def test_step_module_receives_the_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The module named by the first token runs with the remaining arguments."""
    seen: list[tuple[str, ...]] = []
    module = ModuleType("nucleus_macos_fake")

    def run(argv: Sequence[str]) -> int:
        """Record the step's arguments and return success."""
        seen.append(tuple(argv))
        return 0

    vars(module)["run"] = run

    def import_module(name: str) -> ModuleType:
        """Return the fake step module for the requested package path."""
        assert name == "nucleus_macos.install_rosetta"
        return module

    monkeypatch.setattr(importlib, "import_module", import_module)
    assert cli.main(("install_rosetta", "--check")) == 0
    assert seen == [("--check",)]


def test_step_failure_becomes_status_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An ``ActivationError`` from the step becomes status 1 through ``entry``."""
    module = ModuleType("nucleus_macos_fake")

    def run(_argv: Sequence[str]) -> int:
        """Raise the step failure ``_support.entry`` converts."""
        raise _support.ActivationError("boom")

    vars(module)["run"] = run

    def import_module(name: str) -> ModuleType:
        """Return the fake failing step module."""
        assert name == "nucleus_macos.install_rosetta"
        return module

    monkeypatch.setattr(importlib, "import_module", import_module)
    assert cli.main(("install_rosetta",)) == 1
