"""Pin the cargo-binstall crate set convergence port."""

import json
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import setup_cargo_binstall
from nucleus_windows.managed_paths import managed_bin_dir

"""Public API of this test module (empty)."""
__all__ = ()

"""The converged host's line, which the original ended with an em dash and a suffix."""
_CONVERGED = "cargo-binstall-setup: all managed packages already converged — skipping\n"

"""The host key every test's desired registry declares its list under."""
_HOST = "Windows"

"""The declared packages the default registry carries, pinned by :data:`_PINS`."""
_DESIRED: list[dict[str, str]] = [
    {"name": "cargo-cache", "why": "Cargo cache inspection and pruning."},
    {"name": "cargo-nextest", "why": "Managed Rust test runner."},
    {"binary": "nls", "name": "nickel-lang-lsp", "why": "Provides the nls binary."},
]

"""The pins the default lockfile carries for those packages."""
_PINS: dict[str, object] = {
    "cargo-cache": "0.8.3",
    "cargo-nextest": "0.9.150",
    "nickel-lang-lsp": "1.18.0",
}

"""The ``cargo install --list`` output of a host carrying the declared set."""
_CONVERGED_LIST = (
    "cargo-cache v0.8.3:\n"
    "cargo-nextest v0.9.150:\n"
    "    cargo-nextest.exe\n"
    "nickel-lang-lsp v1.18.0:\n"
)


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the user profile at ``tmp_path/home`` and clear the session variables."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.delenv("RUSTC_WRAPPER", raising=False)
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")


def _bin_dir() -> Path:
    """Return the module's own managed cargo bin directory, creating it."""
    cargo_bin_dir = Path(managed_bin_dir("cargo", os.environ))
    cargo_bin_dir.mkdir(parents=True, exist_ok=True)
    return cargo_bin_dir


def _repo(
    tmp_path: Path,
    *,
    pins: Mapping[str, object] | None = None,
    desired: Sequence[object] | None = None,
    lockfile: bool = True,
    host_list: bool = True,
    host_value: object | None = None,
) -> Path:
    """Write a repository root holding the lockfile and the desired registry."""
    root = tmp_path / "repo"
    registry = root / "src" / "modules" / "packages" / "desired.json"
    registry.parent.mkdir(parents=True)
    if not host_list:
        section: dict[str, object] = {}
    elif host_value is not None:
        section = {_HOST: host_value}
    else:
        section = {_HOST: list(desired or _DESIRED)}
    registry.write_text(json.dumps({"cargo-binstall": section}), encoding="utf-8")
    if lockfile:
        path = root / "src" / "lockfiles" / "lockfile.json"
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"cargo-binstall": dict(_PINS if pins is None else pins)}),
            encoding="utf-8",
        )
    return root


def _fake_children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    listed: str = _CONVERGED_LIST,
    failures: Mapping[str, int] | None = None,
    cargo_binstall: bool = True,
    sccache: bool = True,
    on_run: Callable[[], None] | None = None,
) -> list[tuple[str, ...]]:
    """Answer every child from a canned table, resolving only the named programs."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer from the canned table."""
        command = tuple(argv)
        calls.append(command)
        if on_run is not None:
            on_run()
        action = " ".join(command[1:])
        returncode = (failures or {}).get(action, 0)
        if action == "install --list":
            return _completed(returncode, listed)
        return _completed(returncode)

    def which(name: str) -> str | None:
        """Resolve only the programs the test says are installed."""
        if name.startswith("cargo-binstall"):
            return "/scoop/shims/cargo-binstall.exe" if cargo_binstall else None
        if name.startswith("sccache"):
            return "/scoop/shims/sccache.exe" if sccache else None
        return None

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_cargo_binstall.shutil, "which", which)
    return calls


def _actions(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the arguments of every recorded child."""
    return [" ".join(call[1:]) for call in calls]


def test_a_converged_host_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The declared set is installed at its pins, so only the skip line remains."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(monkeypatch)
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install --list"]
    assert capsys.readouterr().out == _CONVERGED


def test_a_missing_desired_registry_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry that was never compiled is reported before anything runs."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    missing = tmp_path / "repo" / "src" / "modules" / "packages" / "desired.json"
    setup_cargo_binstall.setup_cargo_binstall(repo_root=tmp_path / "repo")
    assert capsys.readouterr().err == (
        "Invoke-CargoBinstallSetup: error: desired package registry not found at "
        f"'{missing}'\n"
    )


def test_a_registry_without_this_host_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry carrying no list for this host stops before any install."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_cargo_binstall.setup_cargo_binstall(
        repo_root=_repo(tmp_path, host_list=False)
    )
    assert capsys.readouterr().err == (
        "Invoke-CargoBinstallSetup: error: desired package registry has no "
        f"cargo-binstall list for host '{_HOST}'\n"
    )


@pytest.mark.parametrize("malformed", ["oops", {}])
def test_a_malformed_desired_package_list_reports_and_returns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    malformed: object,
) -> None:
    """A string or object host value is a hard error, not an iterated or empty set."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    monkeypatch.setattr(
        setup_cargo_binstall.shutil,
        "which",
        lambda *_a, **_o: pytest.fail("nothing may probe"),
    )
    setup_cargo_binstall.setup_cargo_binstall(
        repo_root=_repo(tmp_path, host_value=malformed)
    )
    assert capsys.readouterr().err == (
        "Invoke-CargoBinstallSetup: error: malformed desired package registry: "
        f"cargo-binstall list for host '{_HOST}' is not a list\n"
    )
    assert os.environ["PATH"] == "/usr/bin"
    assert "RUSTC_WRAPPER" not in os.environ
    assert list(Path(os.environ["HOME"]).iterdir()) == []


def test_a_missing_cargo_binstall_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Scoop not having installed cargo-binstall is reported and nothing runs."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, cargo_binstall=False)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "Invoke-CargoBinstallSetup: error: cargo-binstall not found on PATH; ensure "
        "Invoke-ScoopSetup has run and installed cargo-binstall from the Scoop main "
        "bucket\n"
    )


def test_an_undeclared_crate_is_uninstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A crate the declared set does not name is removed, however it got installed."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(
        monkeypatch,
        listed=_CONVERGED_LIST + "ripgrep v14.1.1:\ncargo-update v17.0.0:\n",
    )
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "install --list",
        "uninstall ripgrep",
        "uninstall cargo-update",
    ]
    assert capsys.readouterr().out == (
        "cargo-binstall-setup: uninstalling ripgrep\n"
        "cargo-binstall-setup: ripgrep uninstalled\n"
        "cargo-binstall-setup: uninstalling cargo-update\n"
        "cargo-binstall-setup: cargo-update uninstalled\n"
    )


def test_a_failed_uninstall_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``cargo uninstall`` stops the run before the second removal."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(
        monkeypatch,
        listed="ripgrep v14.1.1:\nbroot v1.0.0:\n",
        failures={"uninstall ripgrep": 2},
    )
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install --list", "uninstall ripgrep"]
    assert capsys.readouterr().err == (
        "cargo-binstall-setup: error: 'cargo uninstall ripgrep' failed (exit 2)\n"
    )


def test_a_missing_crate_is_installed_at_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent crate is installed as ``crate@version`` and its binary confirmed."""
    _home(tmp_path, monkeypatch)
    _bin_dir().joinpath("cargo-cache.exe").touch()
    calls = _fake_children(
        monkeypatch, listed="cargo-nextest v0.9.150:\nnickel-lang-lsp v1.18.0:\n"
    )
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install --list", "--no-confirm cargo-cache@0.8.3"]
    assert capsys.readouterr().out == (
        "cargo-binstall-setup: installing cargo-cache@0.8.3\n"
        "cargo-binstall-setup: cargo-cache installed successfully\n"
    )


def test_an_off_pin_crate_is_reinstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A crate at a version other than its pin is installed through cargo-binstall."""
    _home(tmp_path, monkeypatch)
    _bin_dir().joinpath("cargo-cache.exe").touch()
    calls = _fake_children(
        monkeypatch,
        listed=(
            "cargo-cache v0.8.2:\ncargo-nextest v0.9.150:\nnickel-lang-lsp v1.18.0:\n"
        ),
    )
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install --list", "--no-confirm cargo-cache@0.8.3"]
    assert capsys.readouterr().out == (
        "cargo-binstall-setup: installing cargo-cache@0.8.3\n"
        "cargo-binstall-setup: cargo-cache installed successfully\n"
    )


def test_a_version_differing_only_in_case_is_the_same_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The original compared with ``-ne``, which ignores case."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(
        monkeypatch, listed=_CONVERGED_LIST.replace("v1.18.0", "v1.18.0-RC.1")
    )
    setup_cargo_binstall.setup_cargo_binstall(
        repo_root=_repo(tmp_path, pins={**_PINS, "nickel-lang-lsp": "1.18.0-rc.1"})
    )
    assert _actions(calls) == ["install --list"]
    assert capsys.readouterr().out == _CONVERGED


def test_an_empty_pin_installs_the_bare_crate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty version pin installs the crate unnamed, as the original's test did."""
    _home(tmp_path, monkeypatch)
    _bin_dir().joinpath("cargo-cache.exe").touch()
    calls = _fake_children(
        monkeypatch, listed="cargo-nextest v0.9.150:\nnickel-lang-lsp v1.18.0:\n"
    )
    setup_cargo_binstall.setup_cargo_binstall(
        repo_root=_repo(tmp_path, pins={**_PINS, "cargo-cache": ""})
    )
    assert _actions(calls) == ["install --list", "--no-confirm cargo-cache"]
    assert capsys.readouterr().out == (
        "cargo-binstall-setup: installing cargo-cache\n"
        "cargo-binstall-setup: cargo-cache installed successfully\n"
    )


def test_an_installed_unpinned_crate_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The quirk is kept: an installed crate the lockfile does not pin is skipped."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(monkeypatch)
    setup_cargo_binstall.setup_cargo_binstall(
        repo_root=_repo(
            tmp_path,
            pins={"cargo-nextest": "0.9.150", "nickel-lang-lsp": "1.18.0"},
        )
    )
    assert _actions(calls) == ["install --list"]
    assert capsys.readouterr().out == _CONVERGED


def test_an_absent_lockfile_pins_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout whose lockfile is absent pins nothing, so an installed set converges."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(monkeypatch)
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path, lockfile=False))
    assert _actions(calls) == ["install --list"]
    assert capsys.readouterr().out == _CONVERGED


def test_a_source_pin_builds_from_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A source and revision pin has no release to fetch, so cargo builds it."""
    _home(tmp_path, monkeypatch)
    _bin_dir().joinpath("pay-respects.exe").touch()
    calls = _fake_children(
        monkeypatch,
        listed=(
            "cargo-cache v0.8.3:\ncargo-nextest v0.9.150:\nnickel-lang-lsp v1.18.0:\n"
        ),
    )
    setup_cargo_binstall.setup_cargo_binstall(
        repo_root=_repo(
            tmp_path,
            pins={
                **_PINS,
                "pay-respects": {
                    "source": "https://example.invalid/pay-respects",
                    "rev": "abc123",
                },
            },
            desired=[*_DESIRED, {"name": "pay-respects", "why": "Typo correction."}],
        )
    )
    assert _actions(calls) == [
        "install --list",
        "install --git https://example.invalid/pay-respects --rev abc123 pay-respects",
    ]
    assert capsys.readouterr().out == (
        "cargo-binstall-setup: installing pay-respects from "
        "https://example.invalid/pay-respects @ abc123\n"
        "cargo-binstall-setup: pay-respects installed successfully\n"
    )


def test_a_failed_source_install_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``cargo install --git`` is reported with its exit status."""
    _home(tmp_path, monkeypatch)
    _fake_children(
        monkeypatch,
        listed=(
            "cargo-cache v0.8.3:\ncargo-nextest v0.9.150:\nnickel-lang-lsp v1.18.0:\n"
        ),
        failures={"install --git https://e.invalid/p --rev rev1 pay-respects": 101},
    )
    setup_cargo_binstall.setup_cargo_binstall(
        repo_root=_repo(
            tmp_path,
            pins={
                **_PINS,
                "pay-respects": {"source": "https://e.invalid/p", "rev": "rev1"},
            },
            desired=[*_DESIRED, {"name": "pay-respects", "why": "Typo correction."}],
        )
    )
    assert capsys.readouterr().err == (
        "cargo-binstall-setup: error: 'cargo install --git https://e.invalid/p --rev "
        "rev1 pay-respects' failed (exit 101)\n"
    )


def test_a_failed_cargo_binstall_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``cargo-binstall`` is reported with its exit status."""
    _home(tmp_path, monkeypatch)
    _fake_children(
        monkeypatch,
        listed="cargo-nextest v0.9.150:\nnickel-lang-lsp v1.18.0:\n",
        failures={"--no-confirm cargo-cache@0.8.3": 1},
    )
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "cargo-binstall-setup: error: 'cargo-binstall cargo-cache@0.8.3' failed "
        "(exit 1)\n"
    )


def test_a_missing_binary_after_install_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An install that produced no binary under the entry's name is an error."""
    _home(tmp_path, monkeypatch)
    cargo_bin_dir = _bin_dir()
    _fake_children(
        monkeypatch, listed="cargo-nextest v0.9.150:\nnickel-lang-lsp v1.18.0:\n"
    )
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "cargo-binstall-setup: error: cargo-cache installed but cargo-cache.exe not "
        f"found at '{cargo_bin_dir / 'cargo-cache.exe'}'\n"
    )


def test_a_binary_named_apart_from_its_crate_is_confirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The entry's ``binary`` field is what the existence check looks for."""
    _home(tmp_path, monkeypatch)
    cargo_bin_dir = _bin_dir()
    (cargo_bin_dir / "cargo-cache.exe").touch()
    (cargo_bin_dir / "cargo-nextest.exe").touch()
    _fake_children(monkeypatch, listed="cargo-cache v0.8.3:\ncargo-nextest v0.9.150:\n")
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "cargo-binstall-setup: error: nickel-lang-lsp installed but nls.exe not "
        f"found at '{cargo_bin_dir / 'nls.exe'}'\n"
    )


def test_the_session_path_and_wrapper_are_primed_and_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cargo bin directory joins PATH, sccache wraps rustc, and the wrapper is restored."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("RUSTC_WRAPPER", "/usr/bin/old-wrapper")
    cargo_bin_dir = managed_bin_dir("cargo", os.environ)
    observed: list[tuple[str, str | None]] = []

    def observe() -> None:
        """Record the session environment the child inherited."""
        observed.append((os.environ["PATH"], os.environ.get("RUSTC_WRAPPER")))

    _fake_children(monkeypatch, listed=_CONVERGED_LIST, on_run=observe)
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))

    assert observed == [
        (f"/usr/bin{os.pathsep}{cargo_bin_dir}", "/scoop/shims/sccache.exe")
    ]
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{cargo_bin_dir}"
    assert os.environ["RUSTC_WRAPPER"] == "/usr/bin/old-wrapper"


def test_a_failed_run_restores_the_wrapper_it_primed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An early return must not leave the caller's RUSTC_WRAPPER pointing at sccache.

    WHY this exists: the session is primed before four failure paths that return
    early, so a restore written inline was skipped on every one of them and the
    mutation outlived the run.
    """
    _home(tmp_path, monkeypatch)
    # WHY a missing cargo-binstall: it is the first early return, so it is the
    # shortest path from the prime to a skip and the one that leaked.
    _fake_children(monkeypatch, listed=_CONVERGED_LIST, cargo_binstall=False)
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert "RUSTC_WRAPPER" not in os.environ


def test_a_failed_run_keeps_the_wrapper_it_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The saved wrapper comes back even when the run fails."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("RUSTC_WRAPPER", "/usr/bin/old-wrapper")
    _fake_children(monkeypatch, listed=_CONVERGED_LIST, cargo_binstall=False)
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert os.environ["RUSTC_WRAPPER"] == "/usr/bin/old-wrapper"


def test_a_session_without_sccache_keeps_no_wrapper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No sccache on PATH leaves ``RUSTC_WRAPPER`` unset afterwards."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, listed=_CONVERGED_LIST, sccache=False)
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert "RUSTC_WRAPPER" not in os.environ


def test_an_already_present_cargo_bin_dir_is_not_appended_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original only appended when the directory was not already on PATH."""
    _home(tmp_path, monkeypatch)
    cargo_bin_dir = managed_bin_dir("cargo", os.environ)
    monkeypatch.setenv("PATH", f"/usr/bin{os.pathsep}{cargo_bin_dir}")
    _fake_children(monkeypatch, listed=_CONVERGED_LIST)
    setup_cargo_binstall.setup_cargo_binstall(repo_root=_repo(tmp_path))
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{cargo_bin_dir}"
