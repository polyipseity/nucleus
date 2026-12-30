"""Behaviour of ``sync-rv``: the root it hands the live sync, and its one failure."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import rv_packages
from nucleus.core.cli import Parsed
from nucleus_packages import console, rv
from nucleus_packages.spec import COMMAND_SPEC

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


def _parsed(root: Path) -> Parsed:
    """Parse ``sync-rv <root>`` through the declarative spec the CLI dispatches."""
    return core_cli.parse_invocation(
        COMMAND_SPEC, Invocation("packages", ("sync-rv", str(root)), frozenset(), {})
    )


def test_the_verb_syncs_the_declared_root_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The step's only argument reaches the live sync, which it always enables."""
    recorded: list[tuple[Path, bool]] = []

    def fake(repo_root: Path, *, enabled: bool, **_options: object) -> None:
        """Record the declared root and the enabled flag the verb resolved."""
        recorded.append((repo_root, enabled))

    monkeypatch.setattr(rv_packages, "rv_packages_live", fake)
    assert rv.run(_parsed(tmp_path)) == 0
    assert recorded == [(tmp_path, True)]
    assert capsys.readouterr() == ("", "")


def test_the_verb_marks_the_owner_failure_as_already_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The owner wrote the line, so the console failure must not write it again."""
    cause = f"rv sync exited 3 under {tmp_path}"

    def failing(_repo_root: Path, *, enabled: bool, **_options: object) -> None:
        """Fail the way the core step does, after writing its own error line."""
        raise rv_packages.RvPackagesError(cause)

    monkeypatch.setattr(rv_packages, "rv_packages_live", failing)
    with pytest.raises(console.PackagesError) as caught:
        rv.run(_parsed(tmp_path))
    assert caught.value.reported
    assert caught.value.code == 1
    assert str(caught.value) == cause
    assert capsys.readouterr() == ("", "")
