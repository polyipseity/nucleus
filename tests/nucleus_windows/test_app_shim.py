"""Tests for the ``nucleus-*`` command shim convergence.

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


def _entry(spec: str) -> tuple[str, str]:
    """Return the kind and command name one fixture entry names.

    A bare name carries no implementation, so its kind is the empty string.
    """
    kind, separator, name = spec.partition(":")
    return (kind, name) if separator else ("", kind)


def _repo(root: Path, *commands: str) -> Path:
    """Write a checkout declaring ``commands``, and return its root.

    Each entry names the implementation to write: ``script:<name>`` writes the
    PowerShell twin, ``python:<name>`` writes the Python package, and a bare name
    writes nothing, which is the command no shim should own.
    """
    manifest = root / "src" / "modules" / "completions" / "nucleus-apps.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps(
            {
                "$schema": "./nucleus-apps.schema.json",
                "commands": [_entry(spec)[1] for spec in commands],
            }
        ),
        encoding="utf-8",
    )
    for spec in commands:
        kind, command = _entry(spec)
        if kind == "script":
            twin = root / "scripts" / f"{command}.ps1"
            twin.parent.mkdir(parents=True, exist_ok=True)
            twin.write_text("", encoding="utf-8")
        elif kind == "python":
            package = root / "src" / f"nucleus_{command.replace('-', '_')}"
            package.mkdir(parents=True, exist_ok=True)
            (package / "__init__.py").write_text("", encoding="utf-8")
    return root


def _shim(shim_dir: Path, name: str) -> Path:
    """Return the shim path one command owns."""
    return shim_dir / f"nucleus-{name}.cmd"


def test_the_disable_path_removes_the_shims_it_owns(tmp_path: Path) -> None:
    """A disabled step deletes the owned shims and answers which went."""
    repo = _repo(tmp_path / "repo", "script:gc", "python:logs")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    for name in ("gc", "logs"):
        _shim(shim_dir, name).write_text("stale", encoding="utf-8")
    changed = app_shim.converge(
        shim_dir, repo, enabled=False, environ={}, python_exe=_interpreter
    )
    assert changed == (_shim(shim_dir, "gc"), _shim(shim_dir, "logs"))
    assert sorted(path.name for path in shim_dir.iterdir()) == []


def test_the_disable_path_leaves_a_shim_it_does_not_own(tmp_path: Path) -> None:
    """Only the owned prefix goes, so an unrelated command in the dir survives."""
    repo = _repo(tmp_path / "repo", "script:gc")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    _shim(shim_dir, "gc").write_text("stale", encoding="utf-8")
    foreign = shim_dir / "rip.cmd"
    foreign.write_text("stale", encoding="utf-8")
    app_shim.converge(
        shim_dir, repo, enabled=False, environ={}, python_exe=_interpreter
    )
    assert foreign.is_file()


def test_a_script_command_dispatches_through_pwsh(tmp_path: Path) -> None:
    """A command with a PowerShell twin keeps running that twin."""
    repo = _repo(tmp_path / "repo", "script:gc")
    shim_dir = tmp_path / "bin"
    app_shim.converge(shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter)
    assert _shim(shim_dir, "gc").read_text(newline="") == (
        "@echo off\r\n"
        'pwsh -NoProfile -File "%NUCLEUS_REPO_ROOT%\\scripts\\gc.ps1" %*\r\n'
    )


def test_a_python_command_dispatches_through_the_harness_interpreter(
    tmp_path: Path,
) -> None:
    """A ported command's Python package is the only implementation to detect."""
    repo = _repo(tmp_path / "repo", "python:camilladsp-heartbeat")
    shim_dir = tmp_path / "bin"
    app_shim.converge(shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter)
    assert _shim(shim_dir, "camilladsp-heartbeat").read_text(newline="") == (
        "@echo off\r\n"
        f'"{_PYTHON}" -c "import sys; sys.path.insert(0, sys.argv[1]); '
        "from nucleus import Invocation; "
        "from nucleus_camilladsp_heartbeat import main; "
        "raise SystemExit(main(Invocation('camilladsp-heartbeat', "
        'tuple(sys.argv[2:]), frozenset(), {})))" '
        '"%NUCLEUS_REPO_ROOT%\\src" %*\r\n'
    )


def test_the_script_twin_wins_over_a_python_package(tmp_path: Path) -> None:
    """A command with both implementations shims its twin, as the original did."""
    repo = _repo(tmp_path / "repo", "script:logs")
    package = repo / "src" / "nucleus_logs"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    shim_dir = tmp_path / "bin"
    app_shim.converge(shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter)
    assert "pwsh -NoProfile" in _shim(shim_dir, "logs").read_text(newline="")


def test_a_command_with_no_implementation_gets_no_shim(tmp_path: Path) -> None:
    """Ownership is file presence, so an unimplemented name is skipped."""
    repo = _repo(tmp_path / "repo", "script:gc", "missing")
    shim_dir = tmp_path / "bin"
    app_shim.converge(shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter)
    assert sorted(path.name for path in shim_dir.iterdir()) == ["nucleus-gc.cmd"]


def test_an_unchanged_shim_is_not_rewritten(tmp_path: Path) -> None:
    """A shim whose text already matches is left alone, as the content compare did."""
    repo = _repo(tmp_path / "repo", "script:gc")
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
    repo = _repo(tmp_path / "repo", "script:gc")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    _shim(shim_dir, "gc").write_text("old", encoding="utf-8")
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed == (_shim(shim_dir, "gc"),)
    assert '"%NUCLEUS_REPO_ROOT%\\scripts\\gc.ps1"' in _shim(shim_dir, "gc").read_text(
        newline=""
    )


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
        tmp_path / "absent" / "src" / "modules" / "completions" / "nucleus-apps.json"
    )
    assert capsys.readouterr().err == (
        f"nucleus-apps: warning: manifest not found: {manifest}\n"
    )


def test_a_malformed_manifest_is_reported_as_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A manifest without a command list is a warning, not an empty table."""
    repo = tmp_path / "repo"
    manifest = repo / "src" / "modules" / "completions" / "nucleus-apps.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"commands": "gc"}), encoding="utf-8")
    app_shim.converge(
        tmp_path / "bin", repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert capsys.readouterr().err == (
        f"nucleus-apps: warning: failed: manifest declares no commands list: {manifest}\n"
    )


def test_the_stale_sweep_removes_a_shim_of_a_dropped_command(tmp_path: Path) -> None:
    """An owned shim whose command is no longer implemented is removed."""
    repo = _repo(tmp_path / "repo", "script:gc")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    stale = _shim(shim_dir, "retired")
    stale.write_text("old", encoding="utf-8")
    changed = app_shim.converge(
        shim_dir, repo, enabled=True, environ={}, python_exe=_interpreter
    )
    assert changed == (_shim(shim_dir, "gc"), stale)
    assert not stale.exists()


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
