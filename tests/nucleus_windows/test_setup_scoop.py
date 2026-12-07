"""Pin the Scoop package set convergence port."""

import json
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import managed_paths, setup_scoop

"""Public API of this test module (empty)."""
__all__ = ()

"""The converged host's line, which the original ended with an em dash and a suffix."""
_CONVERGED = "scoop: all managed packages already converged — skipping\n"

"""The host key every test's desired registry declares its list under."""
_HOST = "Windows"

"""The declared packages the default registry carries, pinned by :data:`_PINS`."""
_DESIRED: list[dict[str, object]] = [
    {"bucket": "nucleus", "name": "deep-filter", "why": "Speech enhancement CLI."},
    {"bucket": "fonts", "name": "inter", "noShim": True, "why": "Inter UI font."},
    {"name": "qemu", "why": "Guest VM runner."},
]

"""The pins the default lockfile carries for those packages."""
_PINS: dict[str, object] = {
    "deep-filter": "0.5.6",
    "inter": "4.1",
    "qemu": "9.0.0",
}

"""The bucket listing of a host carrying every registered bucket."""
_BUCKETS = (
    "Name      Source                                    Updated     Manifests\n"
    "----      ------                                    -------     ---------\n"
    "extras    https://github.com/ScoopInstaller/Extras  2026-01-01       2100\n"
    "fonts     https://github.com/KnotUntied/scoop-fonts 2026-01-01         42\n"
    "main      https://github.com/ScoopInstaller/Main    2026-01-01       1400\n"
)

"""The ``scoop list`` output of a host carrying the declared set at its pins."""
_LISTED = (
    "Installed apps:\n"
    "Name         Version Source Bucket\n"
    "----         ------- ------ ------\n"
    "'deep-filter' (0.5.6)\n"
    "'inter' (4.1)\n"
    "'qemu' (9.0.0)\n"
)


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _shims(home: Path) -> Path:
    """Return the Scoop shims directory the profile variable names."""
    return Path(managed_paths.scoop_shims_dir({"USERPROFILE": str(home)}))


def _home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    apps: Sequence[str] = (),
    shims: Sequence[str] = (),
) -> Path:
    """Point the profile at ``tmp_path/home``, install the scoop shim, and seed apps and shims."""
    home = tmp_path / "home"
    home.mkdir()
    shims_dir = Path(managed_paths.scoop_shims_dir({"USERPROFILE": str(home)}))
    shims_dir.mkdir(parents=True)
    (shims_dir / "scoop.cmd").write_text("@echo off\n", encoding="utf-8")
    for name in shims:
        (shims_dir / f"{name}.cmd").write_text("@echo off\n", encoding="utf-8")
    apps_dir = shims_dir.parent / "apps"
    apps_dir.mkdir()
    for name in apps:
        (apps_dir / name).mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.delenv("NUCLEUS_HOST", raising=False)
    return home


def _repo(
    tmp_path: Path,
    *,
    pins: Mapping[str, object] | None = None,
    desired: Sequence[object] | None = None,
    lockfile: bool = True,
    host_list: bool = True,
    manifests: Sequence[str] = (),
) -> Path:
    """Write a repository root holding the lockfile, the registry, and any manifests."""
    root = tmp_path / "repo"
    registry = root / "src" / "modules" / "packages" / "desired.json"
    registry.parent.mkdir(parents=True)
    section: dict[str, object] = (
        {} if not host_list else {_HOST: list(desired or _DESIRED)}
    )
    registry.write_text(json.dumps({"scoop": section}), encoding="utf-8")
    if lockfile:
        path = root / "src" / "lockfiles" / "lockfile.json"
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"scoop": dict(_PINS if pins is None else pins)}),
            encoding="utf-8",
        )
    if manifests:
        source = root / "src" / "modules" / "scoop-manifests"
        source.mkdir(parents=True)
        for name in manifests:
            (source / name).write_text(json.dumps({"version": "1"}), encoding="utf-8")
    return root


def _fake_children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    buckets: str = _BUCKETS,
    listed: str = _LISTED,
    failures: Mapping[str, int] | None = None,
    on_run: Callable[[], None] | None = None,
) -> list[tuple[str, ...]]:
    """Answer every child from a canned table, keyed by the arguments after ``scoop``."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer from the canned table."""
        command = tuple(argv)
        calls.append(command)
        if on_run is not None:
            on_run()
        action = " ".join(command[1:])
        returncode = (failures or {}).get(action, 0)
        if action == "bucket list":
            return _completed(returncode, buckets)
        if action == "list":
            return _completed(returncode, listed)
        return _completed(returncode)

    monkeypatch.setattr(process, "run", run)
    return calls


def _actions(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the arguments of every recorded child."""
    return [" ".join(call[1:]) for call in calls]


def test_a_converged_host_holds_every_package_and_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The declared set is installed at its pins, so only the holds and skip line remain."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    calls = _fake_children(monkeypatch)
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "bucket list",
        "bucket list",
        "bucket list",
        "list",
        "hold deep-filter",
        "hold inter",
        "hold qemu",
    ]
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
    setup_scoop.setup_scoop(repo_root=tmp_path / "repo")
    assert capsys.readouterr().err == (
        f"Invoke-ScoopSetup: error: desired package registry not found at '{missing}'\n"
    )


def test_a_registry_without_this_host_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry carrying no list for this host stops before any install."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path, host_list=False))
    assert capsys.readouterr().err == (
        "Invoke-ScoopSetup: error: desired package registry has no scoop list for "
        f"host '{_HOST}'\n"
    )


def test_a_missing_scoop_shim_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The DSC bootstrap not having run is reported, and nothing runs."""
    home = _home(tmp_path, monkeypatch)
    _shims(home).joinpath("scoop.cmd").unlink()
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "Invoke-ScoopSetup: error: scoop not found at "
        f"'{_shims(home)}\\scoop.cmd'; ensure the ScoopInstall DSC "
        "bootstrap ran before calling this function\n"
    )


def test_a_missing_bucket_is_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each absent bucket is registered, the fonts bucket with its explicit URL."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    calls = _fake_children(monkeypatch, buckets="")
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "bucket list",
        "bucket add extras",
        "bucket list",
        "bucket add main",
        "bucket list",
        "bucket add fonts https://github.com/KnotUntied/scoop-fonts.git",
        "list",
        "hold deep-filter",
        "hold inter",
        "hold qemu",
    ]
    assert capsys.readouterr().out == (
        "scoop: adding bucket 'extras'\n"
        "scoop: adding bucket 'main'\n"
        "scoop: adding bucket 'fonts'\n" + _CONVERGED
    )


def test_a_failed_bucket_add_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``scoop bucket add`` stops the run before the next bucket."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    calls = _fake_children(monkeypatch, buckets="", failures={"bucket add extras": 3})
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["bucket list", "bucket add extras"]
    assert capsys.readouterr().err == (
        "scoop: error: failed to add bucket 'extras' (exit 3)\n"
    )


def test_a_bucket_absent_from_a_nonzero_listing_is_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``scoop bucket list`` exits non-zero while nothing is registered; its status is ignored."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    _fake_children(monkeypatch, buckets="")
    monkeypatch.setattr(
        setup_scoop,
        "_bucket_listing",
        lambda: process.run(("scoop", "bucket", "list"), check=False).stderr,
    )
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().out.startswith("scoop: adding bucket 'extras'\n")


def test_repository_manifests_are_staged_into_the_nucleus_bucket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The custom bucket is copied below the profile before any app is installed."""
    home = _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    _fake_children(monkeypatch)
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path, manifests=("b.json", "a.json")))
    bucket_dir = _shims(home).parent / "buckets" / "nucleus"
    assert sorted(path.name for path in bucket_dir.iterdir()) == ["a.json", "b.json"]
    assert capsys.readouterr().out == (
        "scoop: provisioned nucleus custom bucket with 2 manifest(s)\n" + _CONVERGED
    )


def test_an_undeclared_app_is_uninstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An app directory the declared set does not name is removed and restaged."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu", "ripgrep"])
    calls = _fake_children(monkeypatch, listed=_LISTED + "'ripgrep' (14.1.1)\n")
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert _actions(calls)[-4:] == [
        "uninstall ripgrep",
        "hold deep-filter",
        "hold inter",
        "hold qemu",
    ]
    assert capsys.readouterr().out == (
        "scoop: uninstalling removed package 'ripgrep'\nscoop: 'ripgrep' uninstalled\n"
    )


def test_a_failed_uninstall_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``scoop uninstall`` stops the run before the holds."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu", "ripgrep"])
    calls = _fake_children(
        monkeypatch,
        listed=_LISTED + "'ripgrep' (14.1.1)\n",
        failures={"uninstall ripgrep": 1},
    )
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert _actions(calls)[-1] == "uninstall ripgrep"
    assert capsys.readouterr().err == (
        "scoop: error: 'scoop uninstall ripgrep' failed (exit 1)\n"
    )


def test_a_missing_app_is_installed_at_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent app installs as ``bucket/name@version`` and its shim is confirmed."""
    _home(
        tmp_path,
        monkeypatch,
        apps=["inter", "qemu"],
        shims=["deep-filter", "qemu"],
    )
    _fake_children(monkeypatch, listed="'inter' (4.1)\n'qemu' (9.0.0)\n")
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().out == (
        "scoop: installing 'nucleus/deep-filter@0.5.6'\n"
        "scoop: 'deep-filter' installed successfully\n"
    )


def test_a_bare_package_installs_without_a_bucket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared package naming no bucket installs as ``name@version``."""
    _home(
        tmp_path,
        monkeypatch,
        apps=["deep-filter", "inter"],
        shims=["deep-filter", "qemu"],
    )
    _fake_children(monkeypatch, listed="'deep-filter' (0.5.6)\n'inter' (4.1)\n")
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().out.endswith(
        "scoop: installing 'qemu@9.0.0'\nscoop: 'qemu' installed successfully\n"
    )


def test_an_unpinned_install_names_no_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A package the lockfile does not pin installs by name alone."""
    _home(
        tmp_path,
        monkeypatch,
        apps=["inter", "qemu"],
        shims=["deep-filter", "qemu"],
    )
    _fake_children(monkeypatch, listed="'inter' (4.1)\n'qemu' (9.0.0)\n")
    setup_scoop.setup_scoop(
        repo_root=_repo(
            tmp_path,
            pins={key: value for key, value in _PINS.items() if key != "deep-filter"},
        )
    )
    assert capsys.readouterr().out == (
        "scoop: installing 'nucleus/deep-filter'\n"
        "scoop: 'deep-filter' installed successfully\n"
    )


def test_a_failed_install_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``scoop install`` is reported with its exit status."""
    _home(tmp_path, monkeypatch, apps=["inter", "qemu"])
    calls = _fake_children(
        monkeypatch,
        listed="'inter' (4.1)\n'qemu' (9.0.0)\n",
        failures={"install nucleus/deep-filter@0.5.6": 2},
    )
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert _actions(calls)[-1] == "install nucleus/deep-filter@0.5.6"
    assert capsys.readouterr().err == (
        "scoop: error: 'scoop install nucleus/deep-filter@0.5.6' failed (exit 2)\n"
    )


def test_a_missing_shim_after_install_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An install that produced no command for the package is an error."""
    home = _home(tmp_path, monkeypatch, apps=["inter", "qemu"])
    _fake_children(monkeypatch, listed="'inter' (4.1)\n'qemu' (9.0.0)\n")
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "scoop: error: 'deep-filter' installed but no shim found under "
        f"'{_shims(home)}'\n"
    )


def test_a_no_shim_package_is_not_probed_for_a_shim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared font installs without producing a command, so no shim is expected."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "qemu"])
    _fake_children(monkeypatch, listed="'deep-filter' (0.5.6)\n'qemu' (9.0.0)\n")
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().out == (
        "scoop: installing 'fonts/inter@4.1'\nscoop: 'inter' installed successfully\n"
    )


def test_an_off_pin_app_is_reinstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An app at a version other than its pin is installed again."""
    _home(
        tmp_path,
        monkeypatch,
        apps=["deep-filter", "inter", "qemu"],
        shims=["deep-filter", "qemu"],
    )
    _fake_children(
        monkeypatch,
        listed="'deep-filter' (0.5.5)\n'inter' (4.1)\n'qemu' (9.0.0)\n",
    )
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().out == (
        "scoop: installing 'nucleus/deep-filter@0.5.6'\n"
        "scoop: 'deep-filter' installed successfully\n"
    )


def test_an_unlisted_version_counts_as_off_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The quirk is kept: an installed app ``scoop list`` does not report differs from any pin."""
    _home(
        tmp_path,
        monkeypatch,
        apps=["deep-filter", "inter", "qemu"],
        shims=["deep-filter", "qemu"],
    )
    _fake_children(monkeypatch, listed="'inter' (4.1)\n'qemu' (9.0.0)\n")
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert capsys.readouterr().out == (
        "scoop: installing 'nucleus/deep-filter@0.5.6'\n"
        "scoop: 'deep-filter' installed successfully\n"
    )


def test_a_version_differing_only_in_case_is_the_same_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The original compared with ``-ne``, which ignores case."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    _fake_children(
        monkeypatch,
        listed="'deep-filter' (0.5.6-RC.1)\n'inter' (4.1)\n'qemu' (9.0.0)\n",
    )
    setup_scoop.setup_scoop(
        repo_root=_repo(tmp_path, pins={**_PINS, "deep-filter": "0.5.6-rc.1"})
    )
    assert capsys.readouterr().out == _CONVERGED


def test_an_installed_unpinned_app_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The quirk is kept: an installed app the lockfile does not pin is skipped."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    _fake_children(
        monkeypatch,
        listed="'deep-filter' (0.4.0)\n'inter' (4.1)\n'qemu' (9.0.0)\n",
    )
    setup_scoop.setup_scoop(
        repo_root=_repo(tmp_path, pins={"inter": "4.1", "qemu": "9.0.0"})
    )
    assert capsys.readouterr().out == _CONVERGED


def test_an_absent_lockfile_pins_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout without a lockfile pins nothing, so an installed set converges."""
    _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    _fake_children(monkeypatch)
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path, lockfile=False))
    assert capsys.readouterr().out == _CONVERGED


def test_the_shims_directory_joins_path_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The DSC bootstrap's ``PATH`` addition never reaches this session, so it is added here."""
    home = _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    shims = str(_shims(home))
    observed: list[str] = []
    _fake_children(monkeypatch, on_run=lambda: observed.append(os.environ["PATH"]))
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert observed[0] == f"/usr/bin{os.pathsep}{shims}"
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{shims}"


def test_an_already_present_shims_directory_is_not_appended_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original only added the directory when ``PATH`` did not carry it."""
    home = _home(tmp_path, monkeypatch, apps=["deep-filter", "inter", "qemu"])
    path = f"/usr/bin{os.pathsep}{_shims(home)}"
    monkeypatch.setenv("PATH", path)
    _fake_children(monkeypatch)
    setup_scoop.setup_scoop(repo_root=_repo(tmp_path))
    assert os.environ["PATH"] == path
