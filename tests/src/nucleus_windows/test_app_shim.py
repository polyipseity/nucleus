"""Tests for the single ``nucleus`` command shim convergence.

Every filesystem effect is a real temporary directory, and the harness
interpreter is injected, so no test reads the host's own profile.
"""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus_windows import app_shim, service_entries

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()

"""The interpreter a Python shim is built around, larger than the host's own."""
_PYTHON = "C:\\Users\\admin\\AppData\\Local\\nucleus\\envs\\harness-python\\Scripts\\python.exe"


def _interpreter(_environ: Mapping[str, str]) -> str:
    """Answer the harness interpreter without reading the host's profile."""
    return _PYTHON


def _repo(
    root: Path,
    *,
    commands: tuple[str, ...] = ("nucleus",),
    package: bool = True,
) -> Path:
    """Write a checkout declaring ``commands``, and return its root.

    The Python package ``src/nucleus/__init__.py`` exists unless ``package`` is
    false, so a test can exercise a checkout without the single implementation.
    """
    manifest = root / "src" / "nucleus_check" / "completions" / "nucleus-apps.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps(
            {
                "$schema": "./nucleus-apps.schema.json",
                "commands": list(commands),
            }
        ),
        encoding="utf-8",
    )
    if package:
        package_dir = root / "src" / "nucleus"
        package_dir.mkdir(parents=True, exist_ok=True)
        (package_dir / "__init__.py").write_text("", encoding="utf-8")
    return root


def _shim(shim_dir: Path, name: str = "nucleus") -> Path:
    """Return one shim path in ``shim_dir``."""
    return shim_dir / f"{name}.cmd"


def _expected_body() -> str:
    """Return the exact CRLF text the single shim carries."""
    return (
        "@echo off\r\n"
        f'"{_PYTHON}" -c "import sys; sys.path.insert(0, sys.argv[1]); '
        "from nucleus import Invocation; "
        "from nucleus.store import main; "
        "raise SystemExit(main(Invocation('nucleus', tuple(sys.argv[2:]), "
        'frozenset(), {})))" '
        '"%NUCLEUS_REPO_ROOT%\\src" %*\r\n'
    )


def test_the_disable_path_removes_the_owned_nucleus_shim(tmp_path: Path) -> None:
    """A disabled step deletes ``nucleus.cmd`` and answers which went."""
    repo = _repo(tmp_path / "repo")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    _shim(shim_dir).write_text("stale", encoding="utf-8")
    changed = app_shim.converge(
        shim_dir, repo, enabled=False, environ={}, python_exe=_interpreter
    )
    assert changed == (_shim(shim_dir),)
    assert sorted(path.name for path in shim_dir.iterdir()) == []


def test_the_disable_path_leaves_foreign_files_and_old_shims(tmp_path: Path) -> None:
    """Only the owned ``nucleus.cmd`` goes, and a disabled step never sweeps."""
    repo = _repo(tmp_path / "repo")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    _shim(shim_dir).write_text("stale", encoding="utf-8")
    foreign = shim_dir / "rip.cmd"
    foreign.write_text("stale", encoding="utf-8")
    old = _shim(shim_dir, "nucleus-gc")
    old.write_text("stale", encoding="utf-8")
    app_shim.converge(
        shim_dir, repo, enabled=False, environ={}, python_exe=_interpreter
    )
    assert foreign.is_file()
    assert old.is_file()
    assert not _shim(shim_dir).exists()


def test_the_enabled_path_writes_the_exact_python_dispatch_body(
    tmp_path: Path,
) -> None:
    """The one shim dispatches through the harness interpreter and the store."""
    repo = _repo(tmp_path / "repo")
    shim_dir = tmp_path / "bin"
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed == (_shim(shim_dir),)
    assert _shim(shim_dir).read_text(newline="") == _expected_body()


def test_a_checkout_without_the_nucleus_package_gets_no_shim(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ownership needs ``src/nucleus/__init__.py`` and skips silently without it."""
    repo = _repo(tmp_path / "repo", package=False)
    shim_dir = tmp_path / "bin"
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed == ()
    assert not _shim(shim_dir).exists()
    assert capsys.readouterr().err == ""


def test_a_manifest_without_the_nucleus_name_gets_no_shim(tmp_path: Path) -> None:
    """The manifest must declare the single app binary for it to be owned."""
    repo = _repo(tmp_path / "repo", commands=("gc", "logs"))
    shim_dir = tmp_path / "bin"
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed == ()
    assert not _shim(shim_dir).exists()


def test_an_unchanged_shim_is_not_rewritten(tmp_path: Path) -> None:
    """A shim whose text already matches is left alone, as the content compare did."""
    repo = _repo(tmp_path / "repo")
    shim_dir = tmp_path / "bin"
    app_shim.converge(shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter)

    def refuse(_path: Path, _text: str) -> None:
        """Fail the write an unchanged shim must never reach."""
        pytest.fail("an unchanged shim is not rewritten")

    changed = app_shim.converge(
        shim_dir,
        repo,
        enabled=True,
        environ={},
        python_exe=_interpreter,
        write_text=refuse,
    )
    assert changed == ()


def test_a_changed_shim_is_rewritten(tmp_path: Path) -> None:
    """A shim holding other text is replaced and answered as changed."""
    repo = _repo(tmp_path / "repo")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    _shim(shim_dir).write_text("old", encoding="utf-8")
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed == (_shim(shim_dir),)
    assert _shim(shim_dir).read_text(newline="") == _expected_body()


def test_the_stale_sweep_removes_old_per_command_shims(tmp_path: Path) -> None:
    """An old ``nucleus-*.cmd`` shim is removed while the kept shim stays."""
    repo = _repo(tmp_path / "repo")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    old = _shim(shim_dir, "nucleus-gc")
    old.write_text("old", encoding="utf-8")
    upper = _shim(shim_dir, "NUCLEUS-OLD")
    upper.write_text("old", encoding="utf-8")
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed[0] == _shim(shim_dir)
    assert set(changed[1:]) == {old, upper}
    assert not old.exists()
    assert not upper.exists()
    assert _shim(shim_dir).is_file()


def test_unrelated_cmd_files_survive_the_stale_sweep(tmp_path: Path) -> None:
    """A foreign ``.cmd`` and a non-shim name are left untouched."""
    repo = _repo(tmp_path / "repo")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    unrelated = shim_dir / "rip.cmd"
    unrelated.write_text("old", encoding="utf-8")
    not_a_shim = shim_dir / "nucleus-gc.cmd.bak"
    not_a_shim.write_text("old", encoding="utf-8")
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed == (_shim(shim_dir),)
    assert unrelated.is_file()
    assert not_a_shim.is_file()


def test_a_missing_manifest_is_reported_as_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent manifest is named on stderr rather than read as no commands."""
    shim_dir = tmp_path / "bin"
    app_shim.converge(
        shim_dir,
        tmp_path / "absent",
        enabled=True,
        environ={},
        python_exe=_interpreter,
    )
    manifest = (
        tmp_path
        / "absent"
        / "src"
        / "nucleus_check"
        / "completions"
        / "nucleus-apps.json"
    )
    assert capsys.readouterr().err == (
        f"nucleus-apps: warning: manifest not found: {manifest}\n"
    )


def test_a_malformed_manifest_is_reported_as_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A manifest without a command list is a warning, not an empty table."""
    repo = tmp_path / "repo"
    manifest = repo / "src" / "nucleus_check" / "completions" / "nucleus-apps.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"commands": "nucleus"}), encoding="utf-8")
    app_shim.converge(
        tmp_path / "bin", repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert capsys.readouterr().err == (
        f"nucleus-apps: warning: failed: manifest declares no commands list: {manifest}\n"
    )


def test_the_entry_point_converges_the_managed_bin_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry point reads ``--repo-root`` and the PowerShell boolean."""
    recorded: list[tuple[Path, Path, bool]] = []
    profile = tmp_path / "profile"
    monkeypatch.setenv("HOME", str(profile))
    monkeypatch.setattr(
        app_shim,
        "converge",
        lambda shim_dir, repo_root, *, enabled, environ: recorded.append(
            (shim_dir, repo_root, enabled)
        ),
    )
    status = service_entries.app_shim_main(
        ("--repo-root", str(tmp_path), "--enabled", "false")
    )
    assert status == 0
    # WHY the Windows-shaped expectation: the managed bin directory is assembled
    # by the managed-path helper, whose separators stay literal on a POSIX host.
    assert recorded == [(Path(f"{profile}\\.local\\bin"), tmp_path, False)]


def test_the_entry_point_reports_an_undefined_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A direct invocation with no profile variables is one error, not a traceback."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        app_shim, "converge", lambda *a, **k: pytest.fail("converged without a profile")
    )
    status = service_entries.app_shim_main(
        ("--repo-root", str(tmp_path), "--enabled", "true")
    )
    assert status == 1
    err = capsys.readouterr().err
    assert "system/services: error:" in err
    assert "Traceback" not in err


def test_the_entry_point_rejects_an_unknown_argument() -> None:
    """The shared parser refuses a token no apply passes."""
    assert service_entries.app_shim_main(("--repo-root", ".", "--bogus", "x")) == 2


def test_the_entry_point_reports_a_missing_repository_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A root that is not a directory is reported rather than half-used."""
    absent = tmp_path / "absent"
    status = service_entries.app_shim_main(
        ("--repo-root", str(absent), "--enabled", "true")
    )
    assert status == 2
    assert capsys.readouterr().err == (
        f"system/services: error: nucleus-app-shim: RepoRoot does not exist: {absent}\n"
    )
