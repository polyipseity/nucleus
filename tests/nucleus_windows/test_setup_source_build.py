"""Pin the source-built Windows package convergence port."""

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import setup_source_build

"""Public API of this test module (empty)."""
__all__ = ()

"""The registry path the module resolves, below the repository root."""
"""The package registry, which lives with the host it describes."""
_REGISTRY = Path("src") / "hosts" / "Windows" / "source-builds.json"

"""The revision the tests pin, which the marker file holds."""
_REV = "1b3d0a670e730b338de6b716e2a60cf86351e44b"

"""The source URL the tests pin."""
_SOURCE = "https://code.blicky.net/yorhel/ncdu.git"

"""The version line a usable ncdu binary prints."""
_VERSION_LINE = "ncdu 1.21\n"

"""The session ``PATH`` the tests start from, so an append is visible."""
_PATH = "/usr/bin"


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the user profile at ``tmp_path/home`` and start from an empty ``PATH``."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", _PATH)
    return home


def _package(**overrides: object) -> dict[str, object]:
    """Return the ncdu package entry, with ``overrides`` applied."""
    entry: dict[str, object] = {
        "binaryName": "ncdu.exe",
        "binarySubDir": "zig-out/bin",
        "buildSystem": "zig",
        "checkVersionArgs": ["--version"],
        "checkVersionPattern": "^ncdu (?<version>\\d+\\.\\d+(\\.\\d+)?)",
        "dependencies": ["zig"],
        "description": "NCurses Disk Usage analyzer.",
        "displayName": "NCDU",
        "id": "ncdu",
        "installDir": "ncdu",
    }
    entry.update(overrides)
    return entry


def _repo(
    tmp_path: Path,
    *,
    packages: Sequence[Mapping[str, object]] | None = None,
    pins: Mapping[str, object] | None = None,
    registry: bool = True,
    lockfile: bool = True,
) -> Path:
    """Write a repository root holding the registry and the lockfile."""
    root = tmp_path / "repo"
    if registry:
        path = root / _REGISTRY
        path.parent.mkdir(parents=True)
        entries = [_package()] if packages is None else list(packages)
        path.write_text(json.dumps({"packages": entries}), encoding="utf-8")
    if lockfile:
        path = root / "src" / "lockfiles" / "lockfile.json"
        path.parent.mkdir(parents=True)
        entries = {"ncdu": {"rev": _REV, "source": _SOURCE}}
        path.write_text(
            json.dumps({"source-builds": entries if pins is None else dict(pins)}),
            encoding="utf-8",
        )
    return root


def _fake_children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    failures: Mapping[str, int] | None = None,
    version_line: str = _VERSION_LINE,
    builds: bool = True,
    probe_error: bool = False,
) -> list[tuple[str, ...]]:
    """Answer every child, failing the commands named in ``failures``."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the command, create what a successful step creates, and answer."""
        command = tuple(argv)
        calls.append(command)
        if command[0] not in ("git", "zig"):
            if probe_error:
                raise OSError("cannot execute")
            return _completed(0, version_line)
        action = " ".join(command)
        returncode = (failures or {}).get(action, 0)
        if returncode != 0:
            return _completed(returncode)
        cwd = Path(str(options.get("cwd") or ""))
        if command[1] == "clone":
            Path(command[-1]).mkdir(parents=True, exist_ok=True)
        if action == "zig build" and builds:
            built = cwd / "zig-out" / "bin" / "ncdu.exe"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_bytes(b"built")
        return _completed(returncode)

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_source_build.shutil, "which", lambda _name: "/zig")
    return calls


def test_a_missing_registry_reports_it_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No registry is reported on stderr, and nothing is spawned or pruned."""
    home = _home(tmp_path, monkeypatch)
    (home / "source-builds" / "stale").mkdir(parents=True)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path, registry=False))
    assert capsys.readouterr().err == (
        "Invoke-SourceBuild: error: registry not found at "
        f"'{tmp_path / 'repo' / _REGISTRY}'\n"
    )
    assert (home / "source-builds" / "stale").is_dir()


def test_a_package_absent_from_the_registry_is_pruned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An install directory the registry does not name is removed and reported."""
    home = _home(tmp_path, monkeypatch)
    install_root = home / "source-builds"
    stale = install_root / "oldpkg"
    stale.mkdir(parents=True)
    (stale / "old.exe").write_bytes(b"old")
    (install_root / ".cache").mkdir()
    _fake_children(monkeypatch)
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path, packages=[]))
    assert not stale.exists()
    assert (install_root / ".cache").is_dir()
    assert capsys.readouterr().out == (
        f"Invoke-SourceBuild: pruning absent package 'oldpkg' at '{stale}'\n"
    )


def test_an_unpinned_package_is_skipped_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry package the lockfile does not pin is not built."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    repo = _repo(tmp_path, pins={"other": {"rev": _REV, "source": _SOURCE}})
    setup_source_build.setup_source_build(repo_root=repo)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Invoke-SourceBuild: warning: no lockfile pin for 'ncdu'; skipping build "
        "(add to lockfile.json source-builds)\n"
    )


def test_a_missing_build_dependency_is_skipped_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dependency that does not resolve stops the package before the clone."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_source_build.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Invoke-SourceBuild: warning: missing build dependency 'zig' for 'ncdu'; "
        "skipping. Ensure zig is installed via Scoop before calling "
        "Invoke-SourceBuild.\n"
    )


def test_a_package_already_at_its_pin_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The marker and a matching version line mean nothing is rebuilt."""
    home = _home(tmp_path, monkeypatch)
    install_dir = home / "source-builds" / "ncdu"
    install_dir.mkdir(parents=True)
    (install_dir / ".sourcebuild-rev").write_text(f"{_REV}\n", encoding="utf-8")
    (install_dir / "ncdu.exe").write_bytes(b"installed")
    calls = _fake_children(monkeypatch)
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert [call[0] for call in calls] == [str(install_dir / "ncdu.exe")]
    assert capsys.readouterr().out.endswith(
        f"Invoke-SourceBuild: 'ncdu' v{_REV} already installed at '{install_dir}'\n"
    )


def test_an_uppercased_marker_still_matches_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The marker compares without case, as the original's ``-eq`` compared it."""
    home = _home(tmp_path, monkeypatch)
    install_dir = home / "source-builds" / "ncdu"
    install_dir.mkdir(parents=True)
    (install_dir / ".sourcebuild-rev").write_text(f"{_REV.upper()}\n", encoding="utf-8")
    (install_dir / "ncdu.exe").write_bytes(b"installed")
    calls = _fake_children(monkeypatch)
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert calls == [(str(install_dir / "ncdu.exe"), "--version")]
    assert "already installed at " in capsys.readouterr().out


def test_an_off_pin_marker_rebuilds_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A marker at another revision is stale, so the cache is fetched and rebuilt."""
    home = _home(tmp_path, monkeypatch)
    install_dir = home / "source-builds" / "ncdu"
    install_dir.mkdir(parents=True)
    (install_dir / ".sourcebuild-rev").write_text("0ld\n", encoding="utf-8")
    (install_dir / "ncdu.exe").write_bytes(b"stale")
    calls = _fake_children(monkeypatch)
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert [call[:2] for call in calls] == [
        ("git", "clone"),
        ("git", "fetch"),
        ("git", "checkout"),
        ("zig", "build"),
    ]
    assert (install_dir / "ncdu.exe").read_bytes() == b"built"
    assert (install_dir / ".sourcebuild-rev").read_text(
        encoding="utf-8"
    ).strip() == _REV
    assert capsys.readouterr().out == (
        "Invoke-SourceBuild: cloning ncdu from https://code.blicky.net/yorhel/"
        "ncdu.git\n"
        f"Invoke-SourceBuild: building ncdu v{_REV} with zig\n"
        f"Invoke-SourceBuild: installed ncdu v{_REV} to '{install_dir}'\n"
    )


def test_a_cached_clone_is_not_cloned_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing cache directory goes straight to the fetch and checkout."""
    home = _home(tmp_path, monkeypatch)
    (home / "source-builds" / ".cache" / "ncdu").mkdir(parents=True)
    calls = _fake_children(monkeypatch)
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert [call[:2] for call in calls] == [
        ("git", "fetch"),
        ("git", "checkout"),
        ("zig", "build"),
    ]
    assert calls[1][2] == _REV


def test_a_locked_version_names_the_installed_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin carrying a version reports it instead of the revision."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch)
    pin = {"rev": _REV, "source": _SOURCE, "version": "1.21"}
    repo = _repo(tmp_path, pins={"ncdu": pin})
    setup_source_build.setup_source_build(repo_root=repo)
    assert "Invoke-SourceBuild: building ncdu v1.21 with zig\n" in (
        capsys.readouterr().out
    )


def test_a_failed_clone_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A clone that exits non-zero is reported, and no build follows."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(
        monkeypatch,
        failures={
            f"git clone {_SOURCE} {tmp_path / 'home' / 'source-builds' / '.cache' / 'ncdu'}": 1
        },
    )
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert len(calls) == 1
    assert capsys.readouterr().err == (
        "Invoke-SourceBuild: error: git clone failed for 'ncdu'\n"
    )


def test_a_failed_checkout_reports_the_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout that exits non-zero names the revision it wanted."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, failures={f"git checkout {_REV}": 1})
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        f"Invoke-SourceBuild: error: git checkout {_REV} failed for 'ncdu'\n"
    )


def test_an_unsupported_build_system_reports_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A build system outside the declared one is reported after the checkout."""
    home = _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch)
    repo = _repo(tmp_path, packages=[_package(buildSystem="cargo")])
    setup_source_build.setup_source_build(repo_root=repo)
    assert capsys.readouterr().err == (
        "Invoke-SourceBuild: error: unsupported build system 'cargo' for 'ncdu'\n"
    )
    assert not (home / "source-builds" / "ncdu").exists()


def test_a_failed_build_reports_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A build that exits non-zero is reported, and nothing is installed."""
    home = _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, failures={"zig build": 1})
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "Invoke-SourceBuild: error: zig build failed for 'ncdu'\n"
    )
    assert not (home / "source-builds" / "ncdu").exists()


def test_a_missing_built_binary_reports_its_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A build that produced no binary names the path it expected."""
    home = _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, builds=False)
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    built = home / "source-builds" / ".cache" / "ncdu" / "zig-out" / "bin" / "ncdu.exe"
    assert capsys.readouterr().err == (
        f"Invoke-SourceBuild: error: built binary not found at '{built}' for 'ncdu'\n"
    )


def test_a_dotnet_named_group_is_read_as_a_version_pattern(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registry's ``(?<version>...)`` group is the original's, not a parse error."""
    home = _home(tmp_path, monkeypatch)
    install_dir = home / "source-builds" / "ncdu"
    install_dir.mkdir(parents=True)
    (install_dir / ".sourcebuild-rev").write_text(_REV, encoding="utf-8")
    (install_dir / "ncdu.exe").write_bytes(b"installed")
    _fake_children(monkeypatch, version_line="ncdu 1.21.3\n")
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert not (home / "source-builds" / ".cache").exists()


def test_a_version_line_that_does_not_match_rebuilds_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A binary whose output matches no version pattern is replaced."""
    home = _home(tmp_path, monkeypatch)
    install_dir = home / "source-builds" / "ncdu"
    install_dir.mkdir(parents=True)
    (install_dir / ".sourcebuild-rev").write_text(_REV, encoding="utf-8")
    (install_dir / "ncdu.exe").write_bytes(b"installed")
    _fake_children(monkeypatch, version_line="garbage\n")
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert (install_dir / "ncdu.exe").read_bytes() == b"built"


def test_an_unspawnable_binary_rebuilds_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe that cannot start the binary is the original's caught failure."""
    home = _home(tmp_path, monkeypatch)
    install_dir = home / "source-builds" / "ncdu"
    install_dir.mkdir(parents=True)
    (install_dir / ".sourcebuild-rev").write_text(_REV, encoding="utf-8")
    (install_dir / "ncdu.exe").write_bytes(b"broken")
    _fake_children(monkeypatch, probe_error=True)
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path))
    assert (install_dir / "ncdu.exe").read_bytes() == b"built"


def test_the_install_root_joins_the_session_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every installed package directory is appended once, the cache never."""
    home = _home(tmp_path, monkeypatch)
    install_root = home / "source-builds"
    (install_root / "ncdu").mkdir(parents=True)
    (install_root / "other").mkdir()
    (install_root / ".cache").mkdir()
    _fake_children(monkeypatch)
    repo = _repo(
        tmp_path,
        packages=[_package(), _package(id="other", installDir="other")],
        pins={"stale": {"rev": _REV, "source": _SOURCE}},
    )
    setup_source_build.setup_source_build(repo_root=repo)
    entries = (install_root / "ncdu"), (install_root / "other")
    assert os.environ["PATH"] == _PATH + "".join(f";{entry}" for entry in entries)


def test_an_absent_lockfile_answers_no_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a lockfile every package is skipped as unpinned."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_source_build.setup_source_build(repo_root=_repo(tmp_path, lockfile=False))
    assert capsys.readouterr().err == (
        "Invoke-SourceBuild: warning: no lockfile pin for 'ncdu'; skipping build "
        "(add to lockfile.json source-builds)\n"
    )
