"""Pin the rv package step: the argv it runs, and every way it can refuse."""

import os
import re
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import repo, roots, rv_packages
from nucleus.core.platform_ import current_host
from nucleus_windows import service_entries

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


class _Runner:
    """A stand-in for the rv child that records its argv and answers one status."""

    def __init__(self, status: int = 0) -> None:
        """Record the status every call answers, and start with no calls."""
        self.status = status
        self.calls: list[tuple[str, ...]] = []
        self.cwds: list[Path] = []

    def __call__(self, argv: Sequence[str]) -> int:
        """Record the argv and the working directory it ran in."""
        self.calls.append(tuple(argv))
        self.cwds.append(Path.cwd())
        return self.status


def _project(tmp_path: Path, *, manifest: bool = True) -> Path:
    """Create the repository root and optionally its rv manifest."""
    project = _rv_dir(tmp_path)
    if manifest:
        (project / "rproject.toml").write_text("[dependencies]\n")
    return tmp_path / "repo"


def _rv_dir(tmp_path: Path) -> Path:
    """Create and return the rv project directory below the repository root."""
    project = tmp_path / "repo" / "src" / "lockfiles"
    project.mkdir(parents=True, exist_ok=True)
    return project


def _rv(tmp_path: Path) -> str:
    """Create and return an executable-looking rv path the step will accept."""
    binary = tmp_path / "bin" / "rv"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text("")
    return str(binary)


def _library(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> str:
    """Relocate the USER root to ``tmp_path``, clear the override, name the default."""
    monkeypatch.setenv(roots.USER_ROOT_ENV, str(tmp_path / "root"))
    monkeypatch.delenv("RV_LIBRARY_DIR", raising=False)
    return str(roots.user_root(current_host()) / "rv" / "library")


def test_disabled_reports_the_skip_and_runs_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A disabled run says so and never reaches the child."""
    _library(monkeypatch, tmp_path)
    runner = _Runner()
    repo = _project(tmp_path)
    rv_packages.rv_packages(repo, enabled=False, rv_exe=_rv(tmp_path), run=runner)
    assert runner.calls == []
    assert capsys.readouterr().out == (
        "rv-packages: [notice] disabled - skipping rv package provisioning\n"
    )


def test_a_missing_manifest_is_a_no_op(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host that declares no rv project has nothing to sync."""
    _library(monkeypatch, tmp_path)
    runner = _Runner()
    repo = _project(tmp_path, manifest=False)
    rv_packages.rv_packages(repo, enabled=True, rv_exe=_rv(tmp_path), run=runner)
    assert runner.calls == []
    assert capsys.readouterr().out == (
        f"rv-packages: no rv manifest at "
        f"{repo / 'src' / 'lockfiles' / 'rproject.toml'}, skipping\n"
    )


def test_a_manifest_only_at_the_old_nested_path_is_a_no_op(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Only src/lockfiles/rproject.toml selects the project, never a nested copy."""
    _library(monkeypatch, tmp_path)
    runner = _Runner()
    repo = _project(tmp_path, manifest=False)
    old = repo / "src" / "lockfiles" / "rv"
    old.mkdir(parents=True)
    (old / "rproject.toml").write_text("[dependencies]\n")
    (old / "rv.lock").write_text("version = 1\n")
    rv_packages.rv_packages(repo, enabled=True, rv_exe=_rv(tmp_path), run=runner)
    assert runner.calls == []
    assert capsys.readouterr().out == (
        f"rv-packages: no rv manifest at "
        f"{repo / 'src' / 'lockfiles' / 'rproject.toml'}, skipping\n"
    )


def test_a_missing_binary_is_a_hard_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The manifest declares a gap, so an unresolvable rv fails the apply."""
    _library(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    repo = _project(tmp_path)
    with pytest.raises(rv_packages.RvPackagesError, match="rv binary not found: "):
        rv_packages.rv_packages(repo, enabled=True, run=_Runner())
    assert capsys.readouterr().err == "rv-packages: error: rv binary not found: \n"


def test_a_given_binary_that_does_not_exist_is_a_hard_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit path is checked on disk, not taken on trust."""
    _library(monkeypatch, tmp_path)
    repo = _project(tmp_path)
    absent = tmp_path / "bin" / "rv"
    with pytest.raises(
        rv_packages.RvPackagesError,
        match=re.escape(f"rv binary not found: {absent}"),
    ):
        rv_packages.rv_packages(repo, enabled=True, rv_exe=str(absent), run=_Runner())


def test_an_absent_lockfile_is_generated_and_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The first sync writes the lockfile, and the notice asks for a commit."""
    library = _library(monkeypatch, tmp_path)
    binary = _rv(tmp_path)
    project = _rv_dir(tmp_path)
    runner = _Runner()

    def sync(argv: Sequence[str]) -> int:
        """Write a non-empty lockfile, as rv would, then answer zero."""
        (project / "rv.lock").write_text("version = 1\n")
        return runner(argv)

    rv_packages.rv_packages(_project(tmp_path), enabled=True, rv_exe=binary, run=sync)
    assert runner.calls == [(binary, "sync")]
    assert runner.cwds == [project]
    assert capsys.readouterr().out == (
        f"rv-packages: [notice] generated {project / 'rv.lock'}, commit it\n"
        f"rv-packages: synced rv packages for {project}\n"
    )
    assert os.environ["RV_LIBRARY_DIR"] == library
    assert Path(library).is_dir()


def test_generated_lockfile_is_used_locked_on_the_next_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lockfile generated by one sync pins the next sync with ``--locked``."""
    _library(monkeypatch, tmp_path)
    binary = _rv(tmp_path)
    project = _rv_dir(tmp_path)
    lockfile = project / "rv.lock"
    runner = _Runner()

    def sync(argv: Sequence[str]) -> int:
        """Write a non-empty lockfile on the generating sync, then answer zero."""
        if "--locked" not in argv:
            lockfile.write_text("version = 1\n")
        return runner(argv)

    repo = _project(tmp_path)
    rv_packages.rv_packages(repo, enabled=True, rv_exe=binary, run=sync)
    rv_packages.rv_packages(repo, enabled=True, rv_exe=binary, run=sync)
    assert runner.calls == [(binary, "sync"), (binary, "sync", "--locked")]
    assert lockfile.is_file()
    assert lockfile.read_text() == "version = 1\n"


def test_a_present_lockfile_is_synced_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A committed lockfile pins the sync, so drift cannot pass silently."""
    _library(monkeypatch, tmp_path)
    binary = _rv(tmp_path)
    project = _rv_dir(tmp_path)
    lockfile = project / "rv.lock"
    lockfile.write_text("version = 1\n")
    runner = _Runner()
    rv_packages.rv_packages(_project(tmp_path), enabled=True, rv_exe=binary, run=runner)
    assert runner.calls == [(binary, "sync", "--locked")]
    assert lockfile.read_text() == "version = 1\n"
    assert capsys.readouterr().out == (
        f"rv-packages: synced rv packages for {project}\n"
    )


def test_a_failing_locked_sync_names_the_verb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drift exits non-zero, and the message names what was run."""
    _library(monkeypatch, tmp_path)
    project = _rv_dir(tmp_path)
    (project / "rv.lock").write_text("version = 1\n")
    with pytest.raises(rv_packages.RvPackagesError, match="rv sync --locked exited 3"):
        rv_packages.rv_packages(
            _project(tmp_path),
            enabled=True,
            rv_exe=_rv(tmp_path),
            run=_Runner(status=3),
        )
    assert capsys.readouterr().err == "rv-packages: error: rv sync --locked exited 3\n"


def test_a_failing_generating_sync_names_the_verb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The generating sync is reported by its own argv."""
    _library(monkeypatch, tmp_path)
    repo = _project(tmp_path)
    with pytest.raises(rv_packages.RvPackagesError, match="rv sync exited 1"):
        rv_packages.rv_packages(
            repo, enabled=True, rv_exe=_rv(tmp_path), run=_Runner(1)
        )


def test_a_sync_that_writes_no_lockfile_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A zero exit with no lockfile leaves the project unpinned."""
    _library(monkeypatch, tmp_path)
    repo = _project(tmp_path)
    lockfile = repo / "src" / "lockfiles" / "rv.lock"
    with pytest.raises(
        rv_packages.RvPackagesError,
        match=re.escape(f"rv sync completed but rv.lock is still missing: {lockfile}"),
    ):
        rv_packages.rv_packages(repo, enabled=True, rv_exe=_rv(tmp_path), run=_Runner())


def test_an_empty_lockfile_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty lockfile pins nothing, so it fails like an absent one."""
    _library(monkeypatch, tmp_path)
    project = _rv_dir(tmp_path)
    (project / "rv.lock").write_text("")
    with pytest.raises(
        rv_packages.RvPackagesError,
        match=re.escape(f"rv.lock is empty: {project / 'rv.lock'}"),
    ):
        rv_packages.rv_packages(
            _project(tmp_path),
            enabled=True,
            rv_exe=_rv(tmp_path),
            run=_Runner(),
        )


def test_a_declared_library_directory_is_reused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An inherited override keeps its value instead of taking the default."""
    project = _rv_dir(tmp_path)
    (project / "rv.lock").write_text("version = 1\n")
    declared = tmp_path / "custom-library"
    monkeypatch.setenv(roots.USER_ROOT_ENV, str(tmp_path / "root"))
    monkeypatch.setenv("RV_LIBRARY_DIR", str(declared))
    rv_packages.rv_packages(
        _project(tmp_path), enabled=True, rv_exe=_rv(tmp_path), run=_Runner()
    )
    assert os.environ["RV_LIBRARY_DIR"] == str(declared)
    assert declared.is_dir()


def test_the_live_entry_point_syncs_the_checkout_not_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store snapshot root is ignored, so the child runs in the checkout."""
    _library(monkeypatch, tmp_path)
    live = _project(tmp_path / "live")
    project = live / "src" / "lockfiles"
    binary = _rv(tmp_path)
    monkeypatch.setattr(repo, "repository_root", lambda: live)
    runner = _Runner()

    def sync(argv: Sequence[str]) -> int:
        """Write a non-empty lockfile, as rv would, then answer zero."""
        (project / "rv.lock").write_text("version = 1\n")
        return runner(argv)

    rv_packages.rv_packages_live(
        Path("/nix/store/abc/nucleus"), enabled=True, rv_exe=binary, run=sync
    )
    assert runner.calls == [(binary, "sync")]
    assert runner.cwds == [project]


def test_a_declared_checkout_is_the_hint_for_the_live_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    restore_published_environment: None,
) -> None:
    """A non-store declared root is published, so the sync runs in that checkout."""
    _library(monkeypatch, tmp_path)
    declared = _project(tmp_path / "declared")
    (declared / "src" / "flake.nix").write_text("[inputs]\n", encoding="utf-8")
    project = declared / "src" / "lockfiles"
    binary = _rv(tmp_path)
    runner = _Runner()

    def sync(argv: Sequence[str]) -> int:
        """Write a non-empty lockfile, as rv would, then answer zero."""
        (project / "rv.lock").write_text("version = 1\n")
        return runner(argv)

    rv_packages.rv_packages_live(declared, enabled=True, rv_exe=binary, run=sync)
    assert os.environ["NUCLEUS_REPO_ROOT"] == str(declared)
    assert runner.calls == [(binary, "sync")]
    assert runner.cwds == [project]


def test_an_unresolvable_checkout_is_reported_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout that cannot be resolved fails as this step's own error, once."""
    _library(monkeypatch, tmp_path)
    cause = (
        "cannot determine the nucleus repository root; set NUCLEUS_REPO_ROOT to a "
        "checkout (checked /nonexistent/repo-root and the package at /store/snapshot)"
    )

    def unresolved() -> Path:
        """Refuse to name a checkout, as the repo owner does when none is found."""
        raise repo.RepositoryError(cause)

    monkeypatch.setattr(repo, "repository_root", unresolved)
    with pytest.raises(rv_packages.RvPackagesError, match=re.escape(cause)):
        rv_packages.rv_packages_live(
            Path("/nix/store/abc/nucleus"),
            enabled=True,
            rv_exe=_rv(tmp_path),
            run=_Runner(),
        )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"rv-packages: error: {cause}\n"


def test_the_entry_point_passes_the_enabled_flag_and_the_binary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The entry point reads ``--enabled`` and ``--rv-exe`` for the live sync."""
    recorded: list[tuple[Path, bool, str]] = []
    monkeypatch.setattr(
        rv_packages,
        "rv_packages_live",
        lambda repo_root, *, enabled, rv_exe, **kwargs: recorded.append(
            (repo_root, enabled, rv_exe)
        ),
    )
    status = service_entries.rv_packages_main(
        ("--repo-root", os.getcwd(), "--enabled", "true", "--rv-exe", "C:\\rv.exe")
    )
    assert status == 0
    assert recorded == [(Path(os.getcwd()), True, "C:\\rv.exe")]
    assert capsys.readouterr() == ("", "")


def test_the_entry_point_rejects_an_unknown_argument() -> None:
    """The shared parser refuses a token no apply passes."""
    assert service_entries.rv_packages_main(("--repo-root", ".", "--bogus", "x")) == 2


def test_the_entry_point_reports_a_missing_repository_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A root that is not a directory is reported rather than half-used."""
    absent = tmp_path / "absent"
    status = service_entries.rv_packages_main(
        ("--repo-root", str(absent), "--enabled", "true")
    )
    assert status == 2
    assert capsys.readouterr().err == (
        f"system/services: error: rv-packages: RepoRoot does not exist: {absent}\n"
    )


def test_a_failed_sync_is_reported_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    restore_published_environment: None,
) -> None:
    """The core step writes the failure line, so the entry point does not repeat it."""
    declared = tmp_path / "not-a-checkout"
    declared.mkdir()
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(declared))
    status = service_entries.rv_packages_main(
        ("--repo-root", str(declared), "--enabled", "true")
    )
    assert status == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].startswith("rv-packages: error: ")
    assert str(declared) in lines[0]


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the child is a POSIX shell-script fake, which Windows cannot run",
)
def test_rv_commands_stream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The rv sync streams both markers under its label before exit."""
    _library(monkeypatch, tmp_path)
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    binary = tmp_path / "rv"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text(
        "#!/bin/sh\n"
        'printf "rv-marker\\n"\n'
        f': > "{ready}"\n'
        f'while [ ! -f "{gate}" ]; do sleep 0.02; done\n'
        'printf "rv-error\\n" >&2\n'
        'printf "[dependencies]\\n" > rv.lock\n'
        "exit 0\n",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    repo = _project(tmp_path)
    errors: list[BaseException] = []

    def sync() -> None:
        """Run the real rv sync and record any exception."""
        try:
            rv_packages.rv_packages(repo, enabled=True, rv_exe=str(binary))
        except BaseException as error:  # noqa: BLE001 -- asserted below
            errors.append(error)

    thread = threading.Thread(target=sync)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "rv-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "rv-marker" in output
        assert "rv-packages: running" not in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert errors == []
    assert "rv-packages: rv-marker" in output
    assert "rv-packages: rv-error" in error
    assert (repo / "src" / "lockfiles" / "rv.lock").is_file()
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error


def _manifest(tmp_path: Path, body: str) -> Path:
    """Write the rv manifest below a fresh repository root and return that root."""
    project = _rv_dir(tmp_path)
    (project / "rproject.toml").write_text(body, encoding="utf-8")
    return tmp_path / "repo"


def _lockfile(tmp_path: Path, body: str) -> Path:
    """Write the rv lockfile below a fresh repository root and return that root."""
    project = _rv_dir(tmp_path)
    (project / "rv.lock").write_text(body, encoding="utf-8")
    return tmp_path / "repo"


def test_declared_packages_keeps_the_manifest_order(tmp_path: Path) -> None:
    """The declaration is read from the manifest's project table as written."""
    root = _manifest(
        tmp_path,
        '[project]\nname = "nucleus-r"\ndependencies = ["xml2", "DBI", "jsonlite"]\n',
    )
    assert rv_packages.declared_packages(root) == ("xml2", "DBI", "jsonlite")


def test_declared_packages_refuses_an_absent_manifest(tmp_path: Path) -> None:
    """A repository with no rv manifest has no declaration to read."""
    with pytest.raises(rv_packages.RvPackagesError, match="rv manifest not found"):
        rv_packages.declared_packages(tmp_path / "repo")


def test_declared_packages_refuses_a_declaration_that_is_not_strings(
    tmp_path: Path,
) -> None:
    """A dependencies list holding anything but strings is refused, never coerced."""
    root = _manifest(tmp_path, "[project]\ndependencies = [1, 2]\n")
    with pytest.raises(
        rv_packages.RvPackagesError,
        match="declares no dependencies list of strings",
    ):
        rv_packages.declared_packages(root)


def test_declared_packages_refuses_a_manifest_without_dependencies(
    tmp_path: Path,
) -> None:
    """A manifest that declares no dependencies key is refused as malformed."""
    root = _manifest(tmp_path, '[project]\nname = "nucleus-r"\n')
    with pytest.raises(
        rv_packages.RvPackagesError,
        match="declares no dependencies list of strings",
    ):
        rv_packages.declared_packages(root)


def test_locked_packages_keeps_the_lockfile_order(tmp_path: Path) -> None:
    """Every package row contributes its name, in the order the rows hold."""
    root = _lockfile(
        tmp_path,
        'version = 2\n[[packages]]\nname = "DBI"\n[[packages]]\nname = "xml2"\n',
    )
    assert rv_packages.locked_packages(root) == ("DBI", "xml2")


def test_locked_packages_refuses_an_absent_lockfile(tmp_path: Path) -> None:
    """A repository with no rv lockfile has no pinned packages to report."""
    with pytest.raises(rv_packages.RvPackagesError, match="rv lockfile not found"):
        rv_packages.locked_packages(tmp_path / "repo")


def test_locked_packages_refuses_a_package_row_without_a_name(tmp_path: Path) -> None:
    """A package row that names nothing is refused rather than skipped."""
    root = _lockfile(tmp_path, 'version = 2\n[[packages]]\nversion = "1.0"\n')
    with pytest.raises(
        rv_packages.RvPackagesError,
        match="holds a package row with no name",
    ):
        rv_packages.locked_packages(root)
