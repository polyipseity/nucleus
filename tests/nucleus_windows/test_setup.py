"""Pin the setup ports: the dev root they create and the hooks they install."""

from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import setup_dev

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the user profile at ``tmp_path/home`` and return it."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _repo(tmp_path: Path, *, prek_config: bool = True) -> Path:
    """Create a repository root under ``tmp_path`` and return it."""
    root = tmp_path / "repo"
    root.mkdir()
    if prek_config:
        (root / "prek.toml").write_text("", encoding="utf-8")
    return root


def test_a_missing_dev_root_is_created_and_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The first run creates ``<profile>/dev`` and names the directory it made."""
    home = _home(monkeypatch, tmp_path)
    setup_dev.initialize_dev_directory()
    assert (home / "dev").is_dir()
    assert capsys.readouterr().out == (
        f"provision-devdirectory: created {home / 'dev'}\n"
    )


def test_an_existing_dev_root_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A second run is a no-op that reports the existing directory."""
    home = _home(monkeypatch, tmp_path)
    (home / "dev").mkdir()
    (home / "dev" / "keep.txt").write_text("x", encoding="utf-8")
    setup_dev.initialize_dev_directory()
    assert (home / "dev" / "keep.txt").read_text(encoding="utf-8") == "x"
    assert capsys.readouterr().out == (
        f"provision-devdirectory: {home / 'dev'} already exists; skipping\n"
    )


def test_disabled_creates_nothing_and_reports_the_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A disabled run touches neither the dev root nor any output stream."""
    home = _home(monkeypatch, tmp_path)
    setup_dev.initialize_dev_directory(enabled=False)
    assert not (home / "dev").exists()
    assert capsys.readouterr().out == (
        "provision-devdirectory: Initialize-DevDirectory: disabled; skipping\n"
    )


def test_a_missing_repository_root_raises_naming_it(tmp_path: Path) -> None:
    """A root that is not a directory is a hard error, as it was in PowerShell."""
    missing = tmp_path / "absent"
    with pytest.raises(setup_dev.DevSetupError) as raised:
        setup_dev.install_prek_hook(repository_root=missing)
    assert (
        str(raised.value) == f"Install-PrekHook: repository root not found: {missing}"
    )


def test_a_repository_without_a_prek_config_is_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ``prek.toml`` means the repository opted out, so no child is spawned."""

    def run(argv, **_options) -> process.Completed:
        """Fail the test: an opted-out repository runs nothing."""
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(process, "run", run)
    setup_dev.install_prek_hook(repository_root=_repo(tmp_path, prek_config=False))


def test_the_hook_installer_runs_in_the_repository_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The explicit executable is spawned with the original arguments and cwd."""
    root = _repo(tmp_path)
    calls: list[tuple[tuple[str, ...], Path | None]] = []

    def run(argv, **options) -> process.Completed:
        """Record the command and its working directory, then answer success."""
        calls.append((tuple(argv), options.get("cwd")))
        return _completed(0)

    monkeypatch.setattr(process, "run", run)
    setup_dev.install_prek_hook(repository_root=root, prek_executable_path="prek.exe")
    assert calls == [(("prek.exe", "install", "--quiet"), root)]


def test_an_unresolvable_prek_aborts_with_the_original_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A repository that opted in must not silently lose its hooks."""
    root = _repo(tmp_path)
    monkeypatch.setattr(setup_dev, "_prek_on_path", lambda: "")
    with pytest.raises(setup_dev.DevSetupError) as raised:
        setup_dev.install_prek_hook(repository_root=root)
    assert str(raised.value) == (
        "Install-PrekHook: prek executable not found (looked for prek.exe and prek "
        "on PATH, and no -PrekExecutablePath was supplied)"
    )
    assert capsys.readouterr().err == (
        "prek: error: prek executable not found; cannot install the Git hooks "
        f"declared by {root / 'prek.toml'}\n"
    )


def test_a_blank_executable_path_falls_back_to_the_path_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blank explicit path is not a resolution, so the probe still runs."""
    root = _repo(tmp_path)
    calls: list[tuple[str, ...]] = []

    def run(argv, **_options) -> process.Completed:
        """Record the command and answer success."""
        calls.append(tuple(argv))
        return _completed(0)

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_dev, "_prek_on_path", lambda: "C:/prek/prek.exe")
    setup_dev.install_prek_hook(repository_root=root, prek_executable_path="  ")
    assert calls == [("C:/prek/prek.exe", "install", "--quiet")]


def test_a_failing_install_raises_with_the_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero prek exit stops the run with the original wording."""
    monkeypatch.setattr(process, "run", lambda *_a, **_o: _completed(3))
    with pytest.raises(setup_dev.DevSetupError) as raised:
        setup_dev.install_prek_hook(
            repository_root=_repo(tmp_path), prek_executable_path="prek.exe"
        )
    assert str(raised.value) == "prek install failed with exit code 3"
