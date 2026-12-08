"""The ``rip`` shims and the manifest the deletion filter reads."""

import json
from collections.abc import Mapping
from typing import cast

import pytest

from nucleus.core.jsonio import JSON
from nucleus_windows import safe_delete_shims

"""Public API of this module."""
__all__: tuple[str, ...] = ()


class _Fakes:
    """Every effect the convergence needs, over a real temporary tree."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.copied: list[tuple[str, str]] = []
        self.autorun: list[str] = []
        self.bashrc: list[str] = []
        self.removed: list[str] = []

    def effects(self) -> safe_delete_shims._Effects:
        """Return the effects bound to these fakes."""
        return safe_delete_shims._Effects(
            copy=self.copy,
            digest=lambda path: "deadbeef",
            note_autorun=self.note_autorun,
            note_bashrc=self.note_bashrc,
            remove=self.remove,
        )

    def copy(self, source, target) -> None:
        """Record the copy and make a real file so the manifest can name it."""
        self.copied.append((str(source), str(target)))
        target.write_bytes(b"rip")

    def note_autorun(self, doskey) -> None:
        """Record the AutoRun registration."""
        self.autorun.append(str(doskey))

    def note_bashrc(self, bashrc) -> None:
        """Record the Git Bash snippet."""
        self.bashrc.append(str(bashrc))

    def remove(self, path) -> None:
        """Record the removal and perform it when the path is there."""
        self.removed.append(str(path))
        if path.is_file() or path.is_symlink():
            path.unlink()


def _ready(tmp_path):
    """Return a repo root carrying the Clink filter and a scoop shim carrying rip."""
    repo = tmp_path / "repo"
    filter_dir = repo / "src" / "platforms" / "Windows" / "modules" / "user" / "clink"
    filter_dir.mkdir(parents=True)
    (filter_dir / "safedel.lua").write_text("-- filter\n")
    shims = tmp_path / "scoop" / "shims"
    shims.mkdir(parents=True)
    (shims / "rip.exe").write_bytes(b"rip")
    return repo, shims


def test_the_manifest_covers_both_directories_ordered(tmp_path):
    """Every shim name appears once per directory, sorted by name then path."""
    rip = tmp_path / "rip.exe"
    rip.write_bytes(b"rip")
    document = safe_delete_shims.manifest(
        rip, tmp_path / "bin", tmp_path / ".local" / "bin", digest="abc"
    )
    names = [
        str(cast("Mapping[str, JSON]", entry)["name"])
        for entry in cast("list[JSON]", document["shims"])
    ]
    assert len(names) == 12
    assert names == sorted(names)
    assert document["version"] == 1
    assert document["ripHash"] == "abc"


def test_a_missing_rip_refuses_to_write_a_manifest(tmp_path):
    """A manifest without the hash of its binary proves nothing."""
    with pytest.raises(safe_delete_shims.SafeDeleteError, match="refusing to write"):
        safe_delete_shims.manifest(
            tmp_path / "absent.exe", tmp_path / "bin", tmp_path / "shim", digest="abc"
        )


def test_a_missing_rip_removes_the_stale_manifest(tmp_path):
    """A stale manifest is removed with the binary that backed it."""
    repo, shims = _ready(tmp_path)
    (shims / "rip.exe").unlink()
    user_root = tmp_path / "user"
    record = safe_delete_shims.manifest_path(user_root)
    record.parent.mkdir(parents=True)
    record.write_text("{}")
    fakes = _Fakes()
    safe_delete_shims.converge(
        repo,
        user_root,
        tmp_path / "profile",
        enabled=True,
        environ={"LOCALAPPDATA": str(tmp_path / "lad"), "USERPROFILE": str(tmp_path)},
        effects=fakes.effects(),
    )
    assert str(record) in fakes.removed
    assert fakes.copied == []


def test_enabled_copies_every_shim_twice_and_writes_the_manifest(tmp_path):
    """Both the USER root bin and the PATH shim directory get every name."""
    repo, _ = _ready(tmp_path)
    user_root = tmp_path / "user"
    fakes = _Fakes()
    safe_delete_shims.converge(
        repo,
        user_root,
        tmp_path / "profile",
        enabled=True,
        environ={"LOCALAPPDATA": str(tmp_path / "lad"), "USERPROFILE": str(tmp_path)},
        effects=fakes.effects(),
    )
    assert len(fakes.copied) == 13  # the twelve shims and the Clink filter
    assert (user_root / "state" / "rip" / "graveyard").is_dir()
    document = json.loads(safe_delete_shims.manifest_path(user_root).read_text())
    assert len(document["shims"]) == 12


def test_disable_removes_the_shims_and_the_manifest(tmp_path):
    """The disable path takes the copies, the filter, and the manifest away."""
    repo, _ = _ready(tmp_path)
    user_root = tmp_path / "user"
    profile = tmp_path / "profile"
    lad = tmp_path / "lad"
    fakes = _Fakes()
    safe_delete_shims.converge(
        repo,
        user_root,
        profile,
        enabled=True,
        environ={"LOCALAPPDATA": str(lad), "USERPROFILE": str(tmp_path)},
        effects=fakes.effects(),
    )
    fakes = _Fakes()
    safe_delete_shims.converge(
        repo,
        user_root,
        profile,
        enabled=False,
        environ={"LOCALAPPDATA": str(lad), "USERPROFILE": str(tmp_path)},
        effects=fakes.effects(),
    )
    assert any(str(user_root / "bin" / "rm.exe") == path for path in fakes.removed)
    assert str(safe_delete_shims.manifest_path(user_root)) in fakes.removed
    assert fakes.copied == []


def test_disable_never_writes_the_shell_hooks(tmp_path):
    """The disable path leaves the shell hooks and the Graveyard alone."""
    repo, _ = _ready(tmp_path)
    fakes = _Fakes()
    safe_delete_shims.converge(
        repo,
        tmp_path / "user",
        tmp_path / "profile",
        enabled=False,
        environ={"LOCALAPPDATA": str(tmp_path / "lad"), "USERPROFILE": str(tmp_path)},
        effects=fakes.effects(),
    )
    assert fakes.autorun == []
    assert fakes.bashrc == []


def test_a_missing_local_app_data_is_an_error(tmp_path):
    """A shim directory that cannot be located is reported, never invented."""
    repo, _ = _ready(tmp_path)
    with pytest.raises(
        safe_delete_shims.SafeDeleteError, match="LOCALAPPDATA is not set"
    ):
        safe_delete_shims.converge(
            repo,
            tmp_path / "user",
            tmp_path / "profile",
            enabled=True,
            environ={"USERPROFILE": str(tmp_path)},
            effects=_Fakes().effects(),
        )


def test_the_doskey_aliases_cover_the_deletion_union():
    """The doskey file maps every name in the union at ``rip.exe``."""
    for command in safe_delete_shims.SHIM_NAMES:
        assert f"doskey {command[:-4]}=rip.exe" in safe_delete_shims._DOSKEY
