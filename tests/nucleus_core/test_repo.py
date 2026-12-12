"""Which checkout a command operates on, and the record a read-only snapshot must not override.

A deployed command ships a store snapshot of ``src``, so the only checkout a
fresh runner can reach is the one the module's own ancestors climb to. That walk
has no record to lean on in CI, which is where an off-by-one in it went unnoticed
until the apply tests ran there.
"""

from pathlib import Path

import pytest

from nucleus.core import repo

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(name="unrecorded")
def fixture_unrecorded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Hide both the caller's override and the system record, then return a checkout."""
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(tmp_path / "absent-repo-root"))
    checkout = tmp_path / "checkout"
    (checkout / "src").mkdir(parents=True)
    (checkout / "src" / "flake.nix").write_text("{}", encoding="utf-8")
    return checkout


def test_the_package_ancestors_reach_a_source_checkout(
    unrecorded: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editable checkout resolves with neither an override nor a record.

    The module sits at ``src/nucleus/core/repo.py``, so the walk climbs three
    parents. Two stop at ``src``, which is no checkout, and the resolver then
    refuses to run anywhere.
    """
    monkeypatch.setattr(
        repo, "__file__", str(unrecorded / "src" / "nucleus" / "core" / "repo.py")
    )
    assert repo.repository_root() == unrecorded
