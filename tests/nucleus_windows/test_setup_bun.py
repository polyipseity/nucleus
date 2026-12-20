"""Pin the bun global package set convergence port."""

import json
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import setup_bun
from nucleus_windows.managed_paths import managed_bin_dir

"""Public API of this test module (empty)."""
__all__ = ()

"""The host key every test's desired registry declares its list under."""
_HOST = "Windows"

"""The declared packages the default registry carries, pinned by :data:`_PINS`."""
_DESIRED: list[dict[str, str]] = [
    {"binary": "srt", "name": "@anthropic-ai/sandbox-runtime", "why": "Sandboxing."},
    {"name": "clawhub", "why": "Fetched-skill install vehicle."},
]

"""The pins the default lockfile carries for those packages."""
_PINS: dict[str, object] = {
    "@anthropic-ai/sandbox-runtime": "0.0.81",
    "clawhub": "0.23.3",
}

"""The dependencies a converged host's bun global registry records at its pins."""
_CONVERGED_DEPENDENCIES: dict[str, str] = {
    "@anthropic-ai/sandbox-runtime": "0.0.81",
    "clawhub": "0.23.3",
}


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
    monkeypatch.delenv("npm_config_python", raising=False)
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")


def _bin_dir() -> Path:
    """Return the module's own managed bun bin directory, creating it."""
    bun_bin_dir = Path(managed_bin_dir("bun", os.environ))
    bun_bin_dir.mkdir(parents=True, exist_ok=True)
    return bun_bin_dir


def _install_binaries(names: Sequence[str]) -> None:
    """Create the binaries a converged ``~/.bun/bin`` carries."""
    bun_bin_dir = _bin_dir()
    for name in names:
        (bun_bin_dir / f"{name}.exe").touch()


def _global_registry(value: object) -> None:
    """Write bun's global package registry under the profile."""
    path = Path(os.environ["HOME"]) / ".bun" / "install" / "global" / "package.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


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
    registry.write_text(json.dumps({"bun": section}), encoding="utf-8")
    if lockfile:
        path = root / "src" / "lockfiles" / "lockfile.json"
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"bun": dict(_PINS if pins is None else pins)}),
            encoding="utf-8",
        )
    return root


def _fake_children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    failures: Mapping[str, int] | None = None,
    bun: bool = True,
    python: bool = True,
    on_run: Callable[[], None] | None = None,
) -> list[tuple[str, ...]]:
    """Answer every child from a canned table, resolving only the named programs."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer with the canned exit status."""
        command = tuple(argv)
        calls.append(command)
        if on_run is not None:
            on_run()
        return _completed((failures or {}).get(" ".join(command[1:]), 0))

    def which(name: str) -> str | None:
        """Resolve only the programs the test says are installed."""
        if name.startswith("bun"):
            return "/bun/bin/bun.exe" if bun else None
        if name.startswith("python"):
            return "/python/python.exe" if python else None
        return None

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_bun.shutil, "which", which)
    return calls


def _actions(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the arguments of every recorded child."""
    return [" ".join(call[1:]) for call in calls]


def test_a_converged_host_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The declared set is installed at its pins, so nothing runs and nothing prints."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert calls == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_a_missing_desired_registry_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry that was never compiled is reported before anything runs."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    missing = tmp_path / "repo" / "src" / "modules" / "packages" / "desired.json"
    setup_bun.setup_bun(repo_root=tmp_path / "repo")
    assert capsys.readouterr().err == (
        f"Invoke-BunSetup: error: desired package registry not found at '{missing}'\n"
    )


def test_a_registry_without_this_host_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry carrying no list for this host stops before any install."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_bun.setup_bun(repo_root=_repo(tmp_path, host_list=False))
    assert capsys.readouterr().err == (
        "Invoke-BunSetup: error: desired package registry has no bun list for host "
        f"'{_HOST}'\n"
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
        setup_bun.shutil, "which", lambda *_a, **_o: pytest.fail("nothing may probe")
    )
    setup_bun.setup_bun(repo_root=_repo(tmp_path, host_value=malformed))
    assert capsys.readouterr().err == (
        "Invoke-BunSetup: error: malformed desired package registry: bun list for "
        f"host '{_HOST}' is not a list\n"
    )
    assert os.environ["PATH"] == "/usr/bin"
    assert list(Path(os.environ["HOME"]).iterdir()) == []


def test_a_missing_bun_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """WinGet DSC not having installed bun is reported and nothing runs."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, bun=False)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "Invoke-BunSetup: error: bun not found on PATH; ensure Oven-sh.Bun was "
        "installed by WinGet DSC before calling this function\n"
    )


def test_an_undeclared_package_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A package the declared set does not name is removed, however it arrived."""
    _home(tmp_path, monkeypatch)
    _global_registry(
        {
            "dependencies": {
                **_CONVERGED_DEPENDENCIES,
                "playwright": "1.64.1",
                "typescript": "5.9.2",
            }
        }
    )
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "remove -g playwright",
        "remove -g typescript",
    ]
    assert capsys.readouterr().out == (
        "bun-setup: removing playwright\n"
        "bun-setup: playwright removed\n"
        "bun-setup: removing typescript\n"
        "bun-setup: typescript removed\n"
    )


def test_a_failed_removal_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``bun remove -g`` stops the run before the second removal."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": {"playwright": "1.64.1", "typescript": "5.9.2"}})
    calls = _fake_children(monkeypatch, failures={"remove -g playwright": 3})
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["remove -g playwright"]
    assert capsys.readouterr().err == (
        "bun-setup: error: 'bun remove -g playwright' failed (exit 3)\n"
    )


def test_a_missing_package_is_installed_at_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent package is installed as ``name@version`` and its binary confirmed."""
    _home(tmp_path, monkeypatch)
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "install -g --linker hoisted @anthropic-ai/sandbox-runtime@0.0.81",
        "install -g --linker hoisted clawhub@0.23.3",
    ]
    assert capsys.readouterr().out == (
        "bun-setup: node-gyp Python: /python/python.exe\n"
        "bun-setup: installing @anthropic-ai/sandbox-runtime@0.0.81\n"
        "bun-setup: @anthropic-ai/sandbox-runtime installed successfully\n"
        "bun-setup: installing clawhub@0.23.3\n"
        "bun-setup: clawhub installed successfully\n"
    )


def test_an_off_pin_package_is_reinstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A package at a version other than its pin is reinstalled."""
    _home(tmp_path, monkeypatch)
    _global_registry(
        {
            "dependencies": {
                "@anthropic-ai/sandbox-runtime": "0.0.81",
                "clawhub": "0.23.2",
            }
        }
    )
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install -g --linker hoisted clawhub@0.23.3"]
    assert capsys.readouterr().out.endswith(
        "bun-setup: installing clawhub@0.23.3\n"
        "bun-setup: clawhub installed successfully\n"
    )


def test_a_version_differing_only_in_case_is_the_same_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original compared with ``-ne``, which ignores case."""
    _home(tmp_path, monkeypatch)
    _global_registry(
        {
            "dependencies": {
                "@anthropic-ai/sandbox-runtime": "0.0.81",
                "clawhub": "0.23.3-RC.1",
            }
        }
    )
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(
        repo_root=_repo(tmp_path, pins={**_PINS, "clawhub": "0.23.3-rc.1"})
    )
    assert calls == []


def test_an_empty_pin_installs_the_bare_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty version pin installs the package unnamed, as the original's test did."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": {"@anthropic-ai/sandbox-runtime": "0.0.81"}})
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path, pins={**_PINS, "clawhub": ""}))
    assert _actions(calls) == ["install -g --linker hoisted clawhub"]
    assert capsys.readouterr().out.endswith(
        "bun-setup: installing clawhub\nbun-setup: clawhub installed successfully\n"
    )


def test_an_installed_unpinned_package_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The quirk is kept: an installed package the lockfile does not pin is skipped."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(
        repo_root=_repo(tmp_path, pins={"@anthropic-ai/sandbox-runtime": "0.0.81"})
    )
    assert calls == []


def test_an_absent_lockfile_pins_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkout whose lockfile is absent pins nothing, so an installed set converges."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path, lockfile=False))
    assert calls == []


def test_a_missing_binary_reinstalls_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A package recorded at its pin but absent from the bin directory is reinstalled."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    _bin_dir().joinpath("clawhub.exe").unlink()
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install -g --linker hoisted clawhub@0.23.3"]


def test_a_source_pin_installs_from_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A source and revision pin installs straight from VCS."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["srt", "clawhub", "pay-respects"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(
        repo_root=_repo(
            tmp_path,
            pins={
                **_PINS,
                "pay-respects": {
                    "source": "https://e.invalid/p",
                    "rev": "rev1",
                },
            },
            desired=[*_DESIRED, {"name": "pay-respects", "why": "Typo correction."}],
        )
    )
    assert _actions(calls) == [
        "install -g --linker hoisted git+https://e.invalid/p#rev1"
    ]
    assert capsys.readouterr().out.endswith(
        "bun-setup: installing pay-respects from git+https://e.invalid/p#rev1\n"
        "bun-setup: pay-respects installed successfully\n"
    )


def test_an_installed_source_pin_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hash-pinned package that is installed needs no revision comparison."""
    _home(tmp_path, monkeypatch)
    _global_registry(
        {
            "dependencies": {
                **_CONVERGED_DEPENDENCIES,
                "pay-respects": "git+https://e.invalid/p#rev1",
            }
        }
    )
    _install_binaries(["srt", "clawhub", "pay-respects"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(
        repo_root=_repo(
            tmp_path,
            pins={
                **_PINS,
                "pay-respects": {"source": "https://e.invalid/p", "rev": "rev1"},
            },
            desired=[*_DESIRED, {"name": "pay-respects", "why": "Typo correction."}],
        )
    )
    assert calls == []


def test_a_failed_install_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``bun install -g`` is reported with its exit status."""
    _home(tmp_path, monkeypatch)
    _install_binaries(["srt", "clawhub"])
    _fake_children(
        monkeypatch,
        failures={
            "install -g --linker hoisted @anthropic-ai/sandbox-runtime@0.0.81": 1
        },
    )
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "bun-setup: error: 'bun install -g --linker hoisted "
        "@anthropic-ai/sandbox-runtime@0.0.81' failed (exit 1)\n"
    )


def test_a_missing_binary_after_install_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An install that produced no binary under the expected name is an error."""
    _home(tmp_path, monkeypatch)
    bun_bin_dir = _bin_dir()
    _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "bun-setup: error: @anthropic-ai/sandbox-runtime installed but binary 'srt' "
        f"not found in '{bun_bin_dir}'\n"
    )


def test_a_binary_named_apart_from_its_package_is_confirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The entry's ``binary`` field is what the existence check looks for."""
    _home(tmp_path, monkeypatch)
    _install_binaries(["clawhub"])
    _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path, desired=[_DESIRED[1]]))
    assert capsys.readouterr().out.endswith(
        "bun-setup: installing clawhub@0.23.3\n"
        "bun-setup: clawhub installed successfully\n"
    )


def test_a_scoped_package_without_an_override_is_checked_by_its_basename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a ``binary`` field the last path component is the binary name."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["sandbox-runtime", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(
        repo_root=_repo(
            tmp_path,
            desired=[
                {"name": "@anthropic-ai/sandbox-runtime", "why": "Sandboxing."},
                _DESIRED[1],
            ],
        )
    )
    assert calls == []


def test_a_missing_interpreter_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An install pending without a Python interpreter stops the run."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, python=False)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "bun-setup: error: python.exe not found on PATH; node-gyp cannot rebuild "
        "native dependencies of the managed bun packages (install "
        "Python.Python.3.13 via DSC, then re-apply)\n"
    )


def test_a_converged_host_never_probes_the_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No install pending means no interpreter dependency, as the original guarded."""
    _home(tmp_path, monkeypatch)
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["srt", "clawhub"])
    probed: list[str] = []
    calls = _fake_children(monkeypatch, python=False)

    def which(name: str) -> str | None:
        """Record every probe and resolve only bun."""
        probed.append(name)
        return "/bun/bin/bun.exe" if name.startswith("bun") else None

    monkeypatch.setattr(setup_bun.shutil, "which", which)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert calls == []
    assert probed == [process.executable("bun")]


def test_a_configured_interpreter_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ``npm_config_python`` the session already carries is left as it is."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setenv("npm_config_python", "/custom/python.exe")
    _install_binaries(["srt", "clawhub"])
    _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert os.environ["npm_config_python"] == "/custom/python.exe"


def test_the_session_path_is_extended_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bun bin directory joins PATH for the children, unless already present."""
    _home(tmp_path, monkeypatch)
    _install_binaries(["srt", "clawhub"])
    bun_bin_dir = managed_bin_dir("bun", os.environ)
    observed: list[str] = []
    _fake_children(monkeypatch, on_run=lambda: observed.append(os.environ["PATH"]))
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert observed == [
        f"/usr/bin{os.pathsep}{bun_bin_dir}",
        f"/usr/bin{os.pathsep}{bun_bin_dir}",
    ]
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{bun_bin_dir}"


def test_an_already_present_bun_bin_dir_is_not_appended_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original only appended when the directory was not already on PATH."""
    _home(tmp_path, monkeypatch)
    bun_bin_dir = managed_bin_dir("bun", os.environ)
    monkeypatch.setenv("PATH", f"/usr/bin{os.pathsep}{bun_bin_dir}")
    _global_registry({"dependencies": _CONVERGED_DEPENDENCIES})
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert calls == []
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{bun_bin_dir}"


def test_an_unparseable_global_registry_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A parse failure leaves the installed set empty and reinstalls every package."""
    _home(tmp_path, monkeypatch)
    path = Path(os.environ["HOME"]) / ".bun" / "install" / "global" / "package.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "install -g --linker hoisted @anthropic-ai/sandbox-runtime@0.0.81",
        "install -g --linker hoisted clawhub@0.23.3",
    ]
    assert capsys.readouterr().err.startswith(
        f"Invoke-BunSetup: warning: could not parse '{path}'; treating as empty "
        "installed set\n"
    )


def test_an_absent_global_registry_installs_the_declared_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host that never installed a global package has nothing to remove."""
    _home(tmp_path, monkeypatch)
    _install_binaries(["srt", "clawhub"])
    calls = _fake_children(monkeypatch)
    setup_bun.setup_bun(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "install -g --linker hoisted @anthropic-ai/sandbox-runtime@0.0.81",
        "install -g --linker hoisted clawhub@0.23.3",
    ]
