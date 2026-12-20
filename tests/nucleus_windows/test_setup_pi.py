"""Pin the pi extension convergence port."""

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import setup_pi
from nucleus_windows.managed_paths import managed_bin_dir

"""Public API of this test module (empty)."""
__all__ = ()

"""The host key every test's desired registry declares its list under."""
_HOST = "Windows"

"""The declared extensions the default registry carries."""
_DESIRED: list[dict[str, str]] = [
    {"name": "@scope/pi-plan-mode", "why": "Plan mode."},
    {"name": "pi-memory", "why": "Memory notes."},
]

"""The pins the default lockfile carries for those extensions."""
_PINS: dict[str, object] = {"@scope/pi-plan-mode": "0.63.3", "pi-memory": "0.4.2"}

"""The dependency versions a converged host's npm record carries."""
_CONVERGED: dict[str, str] = {
    "@scope/pi-plan-mode": "0.63.3",
    "pi-memory": "0.4.2",
}


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the user profile at ``tmp_path/home`` and clear the session state."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    return home


def _settings(home: Path, packages: object) -> None:
    """Write pi's settings document under the profile."""
    path = home / ".pi" / "agent" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"packages": packages}), encoding="utf-8")


def _install_record(home: Path, dependencies: Mapping[str, object]) -> None:
    """Write the npm install record under the profile."""
    path = home / ".pi" / "agent" / "npm" / "package.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"dependencies": dict(dependencies)}), encoding="utf-8")


def _repo(
    tmp_path: Path,
    *,
    pins: Mapping[str, object] | None = None,
    desired: Sequence[object] | None = None,
    lockfile: bool = True,
    host_list: bool = True,
    registry_text: str | None = None,
) -> Path:
    """Write a repository root holding the lockfile and the desired registry."""
    root = tmp_path / "repo"
    registry = root / "src" / "modules" / "packages" / "desired.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    entries = list(_DESIRED if desired is None else desired)
    section: dict[str, object] = {} if not host_list else {_HOST: entries}
    registry.write_text(registry_text or json.dumps({"pi": section}), encoding="utf-8")
    if lockfile:
        path = root / "src" / "lockfiles" / "lockfile.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"pi": dict(_PINS if pins is None else pins)}),
            encoding="utf-8",
        )
    return root


def _binary(name: str) -> str:
    """Return the absolute path a fake probe resolves ``name`` to."""
    return str(Path("/bun/bin") / process.executable(name))


def _fake_children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    failures: Mapping[str, int] | None = None,
    bun: bool = True,
    pi: bool = True,
) -> list[tuple[str, ...]]:
    """Answer every child from a canned table, resolving only the named programs."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer with the canned exit status."""
        command = tuple(argv)
        calls.append(command)
        return _completed((failures or {}).get(" ".join(command[1:]), 0))

    def which(name: str) -> str | None:
        """Resolve only the programs the test says are installed.

        The probe names the file the spawn would run, so the stub answers to the
        host's spelling (``bun.exe`` on Windows) rather than the bare name.
        """
        if name == process.executable("bun"):
            return _binary("bun") if bun else None
        if name == process.executable("pi"):
            return _binary("pi") if pi else None
        return None

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_pi.shutil, "which", which)
    return calls


def _actions(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the arguments of every recorded child."""
    return [" ".join(call[1:]) for call in calls]


def test_a_converged_host_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every declared extension sits at its pin, so nothing runs but the notice."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, ["npm:@scope/pi-plan-mode@0.63.3", "npm:pi-memory@0.4.2"])
    _install_record(home, _CONVERGED)
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert calls == []
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == ("pi: all managed extensions already converged, skipping\n")


def test_a_missing_lockfile_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout without a lockfile cannot resolve a version, so it stops."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(process, "run", lambda *_a, **_o: pytest.fail("nothing runs"))
    root = _repo(tmp_path, lockfile=False)
    with pytest.raises(setup_pi.PiSetupError) as raised:
        setup_pi.setup_pi(repo_root=root)
    assert str(raised.value).startswith("Invoke-PiSetup: lockfile not found at ")
    assert capsys.readouterr().err == (
        "pi-setup: error: lockfile not found at "
        f"'{root / 'src' / 'lockfiles' / 'lockfile.json'}'; "
        "cannot resolve pi extension versions\n"
    )


def test_a_missing_desired_registry_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry that was never compiled stops the convergence."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(process, "run", lambda *_a, **_o: pytest.fail("nothing runs"))
    root = tmp_path / "repo"
    (root / "src" / "lockfiles").mkdir(parents=True)
    (root / "src" / "lockfiles" / "lockfile.json").write_text("{}", encoding="utf-8")
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=root)
    missing = root / "src" / "modules" / "packages" / "desired.json"
    assert capsys.readouterr().err == (
        f"pi-setup: error: desired package registry not found at '{missing}'\n"
    )


def test_an_unparseable_registry_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed registry is a hard error naming it, not an empty set."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(process, "run", lambda *_a, **_o: pytest.fail("nothing runs"))
    root = _repo(tmp_path, registry_text="{not json")
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=root)
    registry = root / "src" / "modules" / "packages" / "desired.json"
    reported = capsys.readouterr().err
    assert reported.startswith(
        "pi-setup: error: could not parse the lockfile or the "
        "desired-package registry: "
    )
    assert str(registry) in reported


def test_a_registry_without_this_host_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry carrying no list for this host stops before any install."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(process, "run", lambda *_a, **_o: pytest.fail("nothing runs"))
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=_repo(tmp_path, host_list=False))
    assert capsys.readouterr().err == (
        f"pi-setup: error: desired package registry has no pi list for host '{_HOST}'\n"
    )


@pytest.mark.parametrize("malformed", ["oops", {}])
def test_a_malformed_desired_package_list_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    malformed: object,
) -> None:
    """A string or object host value is a hard error, not an iterated or empty set."""
    home = _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    monkeypatch.setattr(
        setup_pi.shutil, "which", lambda *_a, **_o: pytest.fail("nothing may probe")
    )
    root = _repo(tmp_path, registry_text=json.dumps({"pi": {_HOST: malformed}}))
    with pytest.raises(setup_pi.PiSetupError) as raised:
        setup_pi.setup_pi(repo_root=root)
    assert str(raised.value).startswith(
        "Invoke-PiSetup: malformed desired package registry: pi list for host "
    )
    assert capsys.readouterr().err == (
        "pi-setup: error: malformed desired package registry: pi list for host "
        f"'{_HOST}' is not a list\n"
    )
    assert os.environ["PATH"] == "/usr/bin"
    assert not (home / ".pi").exists()


def test_a_missing_bun_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """WinGet not having installed bun is reported before anything runs."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, bun=False)
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "pi-setup: error: bun not found on PATH; ensure Oven-sh.Bun was "
        "installed before this step\n"
    )


def test_bun_on_disk_is_found_when_the_process_path_lacks_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second probe finds a bun WinGet installed after this process started."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, ["npm:pi-memory@0.4.2"])
    _install_record(home, {"pi-memory": "0.4.2"})
    bun_dir = tmp_path / "winget" / "bun"
    bun_dir.mkdir(parents=True)
    executable = bun_dir / process.executable("bun")
    executable.touch()
    monkeypatch.setenv("PATH", str(bun_dir))
    answers = iter([None, str(executable)])

    def which(name: str) -> str | None:
        """Fail the first bun probe, then resolve the executable found on disk."""
        if name == process.executable("bun"):
            return next(answers, None)
        if name == process.executable("pi"):
            return _binary("pi")
        return None

    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the child that only ran because bun was found on disk."""
        calls.append(tuple(argv))
        return _completed(0)

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_pi.shutil, "which", which)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install npm:@scope/pi-plan-mode@0.63.3 --no-approve"]


def test_a_missing_pi_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bun install that never placed pi is reported before anything runs."""
    _home(tmp_path, monkeypatch)
    _fake_children(monkeypatch, pi=False)
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "pi-setup: error: pi not found on PATH; ensure Invoke-BunSetup "
        "installed @earendil-works/pi-coding-agent before this step\n"
    )


def test_an_unparseable_settings_document_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """pi's own package registry is read before anything else happens."""
    home = _home(tmp_path, monkeypatch)
    path = home / ".pi" / "agent" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    _fake_children(monkeypatch)
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err.startswith(
        f"pi-setup: error: could not parse the pi package registry '{path}': "
    )


def test_an_unparseable_install_record_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The npm install record is a second authoritative record, so it is checked too."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    path = home / ".pi" / "agent" / "npm" / "package.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    _fake_children(monkeypatch)
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err.startswith(
        f"pi-setup: error: could not parse the pi install record '{path}': "
    )


def test_an_undeclared_extension_recorded_in_settings_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A package pi's settings name but the declared set does not is removed."""
    home = _home(tmp_path, monkeypatch)
    _settings(
        home,
        [
            "npm:@scope/pi-plan-mode@0.63.3",
            "npm:pi-memory@0.4.2",
            "npm:pi-goal-x@0.35.4",
        ],
    )
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path, desired=[_DESIRED[0]]))
    assert _actions(calls) == [
        "remove npm:pi-goal-x",
        "remove npm:pi-memory",
        "install npm:@scope/pi-plan-mode@0.63.3 --no-approve",
    ]
    assert capsys.readouterr().out == (
        "pi: removing pi-goal-x\n"
        "pi: pi-goal-x removed\n"
        "pi: removing pi-memory\n"
        "pi: pi-memory removed\n"
        "pi: installing npm:@scope/pi-plan-mode@0.63.3\n"
        "pi: @scope/pi-plan-mode installed successfully\n"
    )


def test_a_bare_spec_and_a_blank_entry_are_read_the_same_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``npm:`` prefix and trailing version go, and a blank spec names nothing."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, ["pi-extmgr", "", "  ", "npm:@scope/pi-plan-mode@1.0.0"])
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path, desired=[]))
    assert _actions(calls) == [
        "remove npm:@scope/pi-plan-mode",
        "remove npm:pi-extmgr",
    ]


def test_a_single_package_string_is_one_spec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``packages`` value that is one string names one package, as ``@()`` read it."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, "npm:pi-extmgr@0.4.2")
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path, desired=[]))
    assert _actions(calls) == ["remove npm:pi-extmgr"]


def test_a_duplicated_extension_is_converged_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The union of both records collapses duplicates, as ``Sort-Object -Unique`` did."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, ["npm:pi-goal-x@0.35.4", "npm:pi-goal-x@0.35.4"])
    _install_record(home, {**_CONVERGED, "pi-goal-x": "0.35.4"})
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["remove npm:pi-goal-x"]


def test_a_failed_removal_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``pi remove`` stops the run before the second removal."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, ["npm:pi-extmgr@0.4.2", "npm:pi-goal-x@0.35.4"])
    calls = _fake_children(monkeypatch, failures={"remove npm:pi-extmgr": 3})
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=_repo(tmp_path, desired=[]))
    assert _actions(calls) == ["remove npm:pi-extmgr"]
    assert capsys.readouterr().err == (
        "pi: error: 'pi remove npm:pi-extmgr' failed (exit 3)\n"
    )


def test_a_missing_extension_is_installed_at_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent extension installs as ``npm:name@version`` without approval."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "install npm:@scope/pi-plan-mode@0.63.3 --no-approve",
        "install npm:pi-memory@0.4.2 --no-approve",
    ]
    assert capsys.readouterr().out == (
        "pi: installing npm:@scope/pi-plan-mode@0.63.3\n"
        "pi: @scope/pi-plan-mode installed successfully\n"
        "pi: installing npm:pi-memory@0.4.2\n"
        "pi: pi-memory installed successfully\n"
    )


def test_an_unpinned_extension_is_installed_unnamed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a pin the spec carries no version, and pi resolves it itself."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path, pins={"@scope/pi-plan-mode": "0.63.3"}))
    assert _actions(calls) == [
        "install npm:@scope/pi-plan-mode@0.63.3 --no-approve",
        "install npm:pi-memory --no-approve",
    ]
    assert capsys.readouterr().out.endswith(
        "pi: installing npm:pi-memory\npi: pi-memory installed successfully\n"
    )


def test_an_off_pin_extension_is_reinstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recorded version other than the pin reinstalls the extension."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    _install_record(home, {"@scope/pi-plan-mode": "0.63.3", "pi-memory": "0.4.1"})
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["install npm:pi-memory@0.4.2 --no-approve"]


def test_a_version_differing_only_in_case_is_the_same_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original compared with ``-ne``, which ignores case."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    _install_record(home, {"@scope/pi-plan-mode": "0.63.3", "pi-memory": "0.4.2-RC.1"})
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(
        repo_root=_repo(tmp_path, pins={**_PINS, "pi-memory": "0.4.2-rc.1"})
    )
    assert calls == []


def test_an_installed_unpinned_extension_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The quirk is kept: an installed extension the lockfile does not pin is skipped."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    _install_record(home, _CONVERGED)
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path, pins={"@scope/pi-plan-mode": "0.63.3"}))
    assert calls == []


def test_a_failed_install_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``pi install`` is reported with its exit status."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    _fake_children(
        monkeypatch, failures={"install npm:@scope/pi-plan-mode@0.63.3 --no-approve": 1}
    )
    with pytest.raises(setup_pi.PiSetupError):
        setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "pi: error: 'pi install npm:@scope/pi-plan-mode@0.63.3' failed (exit 1)\n"
    )


def test_the_session_path_gains_bun_and_the_managed_bin_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The children resolve bun and the bun-installed binaries, each dir added once."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, ["npm:pi-goal-x@0.35.4"])
    _install_record(home, _CONVERGED)
    observed: list[str] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the session path the child would see."""
        observed.append(os.environ["PATH"])
        return _completed(0)

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(
        setup_pi.shutil,
        "which",
        lambda name: {
            process.executable("bun"): _binary("bun"),
            process.executable("pi"): _binary("pi"),
        }.get(name),
    )
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    managed = managed_bin_dir("bun", os.environ)
    bun_dir = str(Path("/bun/bin"))
    expected = f"/usr/bin{os.pathsep}{bun_dir}{os.pathsep}{managed}"
    assert observed == [expected]
    assert os.environ["PATH"] == expected


def test_an_already_present_directory_is_not_appended_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original only appended when the directory was not already on PATH."""
    home = _home(tmp_path, monkeypatch)
    managed = managed_bin_dir("bun", os.environ)
    bun_dir = str(Path("/bun/bin"))
    monkeypatch.setenv("PATH", f"{bun_dir}{os.pathsep}{managed}")
    _settings(home, [])
    _install_record(home, _CONVERGED)
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert calls == []
    assert os.environ["PATH"] == f"{bun_dir}{os.pathsep}{managed}"


def test_the_environment_repository_root_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A staged copy still reads the live checkout's registry, as the original did."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, [])
    _install_record(home, _CONVERGED)
    live = _repo(tmp_path, desired=[])
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(live))
    _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=tmp_path / "staged")
    assert "pi: removing @scope/pi-plan-mode" in capsys.readouterr().out


def test_an_absent_record_installs_the_declared_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host that never installed an extension has nothing to remove."""
    _home(tmp_path, monkeypatch)
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "install npm:@scope/pi-plan-mode@0.63.3 --no-approve",
        "install npm:pi-memory@0.4.2 --no-approve",
    ]


def test_the_hook_actions_are_ordered_removals_then_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every removal runs before every install, as the original's two loops did."""
    home = _home(tmp_path, monkeypatch)
    _settings(home, ["npm:pi-goal-x@0.35.4"])
    calls = _fake_children(monkeypatch)
    setup_pi.setup_pi(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "remove npm:pi-goal-x",
        "install npm:@scope/pi-plan-mode@0.63.3 --no-approve",
        "install npm:pi-memory@0.4.2 --no-approve",
    ]
