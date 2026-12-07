"""Pin the rustup toolchain convergence port."""

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import jsonio, process
from nucleus_windows import setup_rustup
from nucleus_windows.config_resolve import ConfigResolveError

"""Public API of this test module (empty)."""
__all__ = ()

"""The missing-rustup line, spelled as the original's ``Write-NucleusError`` was."""
_MISSING_RUSTUP = (
    "Invoke-RustupSetup: error: rustup not found on PATH; ensure "
    "Rustlang.Rustup was installed by WinGet DSC before calling this function\n"
)

"""The converged host's line, which the original ended with an em dash and a suffix."""
_CONVERGED = "rustup: all managed toolchains already converged — skipping\n"

"""The sole expected line of ``rustup toolchain list`` on a converged host."""
_LIST_HEADER = "stable-x86_64-pc-windows-msvc (default)\n"


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the user profile at ``tmp_path/home`` and clear the session ``PATH``."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("USERNAME", "tester")
    monkeypatch.setenv("PATH", "/usr/bin")
    return home


def _repo(
    tmp_path: Path,
    *,
    pins: Mapping[str, object] | None = None,
    lockfile: bool = True,
    config_user: str = "tester",
) -> Path:
    """Write a repository root holding the lockfile and one cargo config overlay."""
    root = tmp_path / "repo"
    overlay = root / "src" / "users" / config_user / "cargo"
    overlay.mkdir(parents=True)
    (overlay / "config.toml").write_text("[build]\n", encoding="utf-8")
    if lockfile:
        path = root / "src" / "lockfiles" / "lockfile.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"rustup": dict(pins or {})}), encoding="utf-8")
    return root


def _fake_rustup(
    monkeypatch: pytest.MonkeyPatch,
    *,
    listed: str = _LIST_HEADER,
    failures: Mapping[str, int] | None = None,
    listed_stderr: str = "",
) -> list[tuple[str, ...]]:
    """Answer every rustup child, failing the commands named in ``failures``."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer from the canned table."""
        command = tuple(argv)
        calls.append(command)
        action = " ".join(command[1:])
        returncode = (failures or {}).get(action, 0)
        if action == "toolchain list":
            return _completed(returncode, listed, listed_stderr)
        return _completed(returncode)

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_rustup.shutil, "which", lambda _name: "/rustup")
    return calls


def _actions(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the rustup sub-command of every recorded child."""
    return [" ".join(call[1:]) for call in calls]


def test_a_missing_rustup_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No rustup on PATH is reported on stderr and spawns nothing."""
    home = _home(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_rustup.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path, pins={"stable": "1.95.0"}))
    assert capsys.readouterr().err == _MISSING_RUSTUP
    assert not (home / ".cargo" / "config.toml").exists()


def test_a_converged_host_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The declared channel is installed, so only the default and the link remain."""
    home = _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path, pins={"stable": "1.95.0"})
    calls = _fake_rustup(monkeypatch, listed=_LIST_HEADER)
    setup_rustup.setup_rustup(repo_root=repo)
    assert _actions(calls) == ["toolchain list", "default none"]
    assert capsys.readouterr().out == (
        _CONVERGED + "rustup: setting global default toolchain to none\n"
        "rustup: global default toolchain set to none\n"
        f"cargo: symlinked {home / '.cargo' / 'config.toml'} → "
        f"{repo / 'src' / 'users' / 'tester' / 'cargo' / 'config.toml'}\n"
    )
    config = home / ".cargo" / "config.toml"
    assert config.is_symlink()
    assert (
        config.resolve()
        == (repo / "src" / "users" / "tester" / "cargo" / "config.toml").resolve()
    )


def test_an_undeclared_toolchain_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A channel outside the declared set is zapped, then the declared one installed."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(
        monkeypatch,
        listed=(
            "nightly-x86_64-pc-windows-msvc (default)\n"
            "1.75.0-x86_64-pc-windows-msvc\n"
            "\n"
        ),
    )
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "toolchain list",
        "toolchain remove nightly-x86_64-pc-windows-msvc",
        "toolchain remove 1.75.0-x86_64-pc-windows-msvc",
        "toolchain install stable",
        "default none",
    ]
    assert capsys.readouterr().out.startswith(
        "rustup: removing toolchain 'nightly-x86_64-pc-windows-msvc'\n"
        "rustup: 'nightly-x86_64-pc-windows-msvc' removed\n"
        "rustup: removing toolchain '1.75.0-x86_64-pc-windows-msvc'\n"
        "rustup: '1.75.0-x86_64-pc-windows-msvc' removed\n"
        "rustup: installing toolchain 'stable'\n"
        "rustup: 'stable' installed\n"
    )


def test_a_stable_version_pin_installs_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stable pin is tracked only, so the install names the bare channel."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(monkeypatch, listed="")
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path, pins={"stable": "1.95.0"}))
    assert _actions(calls) == [
        "toolchain list",
        "toolchain install stable",
        "default none",
    ]


def test_a_nightly_pin_installs_verbatim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nightly archive pin is an installable spec and is used as written."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(monkeypatch, listed="")
    setup_rustup.setup_rustup(
        repo_root=_repo(tmp_path, pins={"nightly": "nightly-2026-04-14"})
    )
    assert _actions(calls) == [
        "toolchain list",
        "toolchain install stable",
        "default none",
    ]


def test_a_nightly_is_removed_even_when_its_pin_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``nightly`` is undeclared, so the pin never rescues an installed nightly."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(
        monkeypatch,
        listed=(
            "nightly-2026-04-14-x86_64-pc-windows-msvc\nstable-x86_64-pc-windows-msvc\n"
        ),
    )
    setup_rustup.setup_rustup(
        repo_root=_repo(tmp_path, pins={"nightly": "nightly-2026-04-14"})
    )
    assert _actions(calls) == [
        "toolchain list",
        "toolchain remove nightly-2026-04-14-x86_64-pc-windows-msvc",
        "default none",
    ]


def test_a_stable_version_pin_never_removes_by_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stable pin is tracked only, so the installed stable toolchain stays."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(monkeypatch, listed="stable-x86_64-pc-windows-msvc\n")
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path, pins={"stable": "1.95.0"}))
    assert _actions(calls) == ["toolchain list", "default none"]


def test_a_nightly_pin_without_an_archive_date_is_not_removal_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare ``nightly`` pin names no date, so no installed nightly is removed."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(
        monkeypatch, listed="nightly-2026-01-01-x86_64-pc-windows-msvc\n"
    )
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path, pins={"nightly": "nightly"}))
    assert _actions(calls) == [
        "toolchain list",
        "toolchain remove nightly-2026-01-01-x86_64-pc-windows-msvc",
        "toolchain install stable",
        "default none",
    ]


def test_the_listed_names_take_both_streams_and_the_first_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``2>&1`` merged the streams, and the ``(default)`` suffix is not a name."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(
        monkeypatch,
        listed="   \n",
        listed_stderr="stable-x86_64-pc-windows-msvc (default)\n",
    )
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["toolchain list", "default none"]


def test_a_failing_removal_reports_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero removal reports on stderr and returns before the installs."""
    home = _home(tmp_path, monkeypatch)
    calls = _fake_rustup(
        monkeypatch,
        listed="beta-x86_64-pc-windows-msvc\n",
        failures={"toolchain remove beta-x86_64-pc-windows-msvc": 5},
    )
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    assert _actions(calls) == [
        "toolchain list",
        "toolchain remove beta-x86_64-pc-windows-msvc",
    ]
    captured = capsys.readouterr()
    assert captured.err == (
        "rustup: error: 'rustup toolchain remove beta-x86_64-pc-windows-msvc' "
        "failed (exit 5)\n"
    )
    assert captured.out == (
        "rustup: removing toolchain 'beta-x86_64-pc-windows-msvc'\n"
    )
    assert not (home / ".cargo" / "config.toml").exists()


def test_a_failing_install_reports_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero install reports on stderr and returns before the default."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(
        monkeypatch, listed="", failures={"toolchain install stable": 2}
    )
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["toolchain list", "toolchain install stable"]
    captured = capsys.readouterr()
    assert captured.err == (
        "rustup: error: 'rustup toolchain install stable' failed (exit 2)\n"
    )
    assert captured.out == "rustup: installing toolchain 'stable'\n"


def test_a_failing_default_reports_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero default reports on stderr and returns before the cargo link."""
    home = _home(tmp_path, monkeypatch)
    calls = _fake_rustup(
        monkeypatch,
        listed="stable-x86_64-pc-windows-msvc\n",
        failures={"default none": 7},
    )
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["toolchain list", "default none"]
    captured = capsys.readouterr()
    assert captured.err == "rustup: error: 'rustup default none' failed (exit 7)\n"
    assert captured.out == (
        _CONVERGED + "rustup: setting global default toolchain to none\n"
    )
    assert not (home / ".cargo").exists()


def test_the_cargo_bin_directory_joins_the_session_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cargo directory absent from PATH is appended, as the original did."""
    home = _home(tmp_path, monkeypatch)
    _fake_rustup(monkeypatch, listed="stable-x86_64-pc-windows-msvc\n")
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    cargo_bin = f"{home}\\.cargo\\bin"
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{cargo_bin}"


def test_a_present_cargo_bin_directory_is_not_duplicated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The presence test is a case-insensitive substring, as ``-notlike`` was."""
    home = _home(tmp_path, monkeypatch)
    cargo_bin = f"{home}\\.cargo\\bin".upper()
    monkeypatch.setenv("PATH", f"/usr/bin{os.pathsep}{cargo_bin}")
    _fake_rustup(monkeypatch, listed="stable-x86_64-pc-windows-msvc\n")
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{cargo_bin}"


def test_a_case_variant_toolchain_covers_the_declared_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Membership is case-insensitive, as the original's ``-contains`` was."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(monkeypatch, listed="Stable-x86_64-pc-windows-msvc\n")
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["toolchain list", "default none"]


def test_a_blank_user_means_the_session_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blank or absent user falls back to ``%USERNAME%``."""
    home = _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path)
    _fake_rustup(monkeypatch, listed="stable-x86_64-pc-windows-msvc\n")
    setup_rustup.setup_rustup(user="  ", repo_root=repo)
    assert capsys.readouterr().out.endswith(
        f"cargo: symlinked {home / '.cargo' / 'config.toml'} → "
        f"{repo / 'src' / 'users' / 'tester' / 'cargo' / 'config.toml'}\n"
    )


def test_the_default_overlay_serves_an_unknown_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a per-user overlay the ``default`` one is deployed."""
    home = _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path, config_user="default")
    _fake_rustup(monkeypatch, listed="stable-x86_64-pc-windows-msvc\n")
    setup_rustup.setup_rustup(user="someone-else", repo_root=repo)
    config = home / ".cargo" / "config.toml"
    assert (
        config.resolve()
        == (repo / "src" / "users" / "default" / "cargo" / "config.toml").resolve()
    )


def test_an_absent_lockfile_declares_no_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No lockfile means no pins, so the declared channel installs by name."""
    _home(tmp_path, monkeypatch)
    calls = _fake_rustup(monkeypatch, listed="")
    setup_rustup.setup_rustup(repo_root=_repo(tmp_path, lockfile=False))
    assert _actions(calls) == [
        "toolchain list",
        "toolchain install stable",
        "default none",
    ]


def test_a_non_string_pin_is_not_a_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry that is not a string neither installs nor removes by version."""
    _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path, pins={"nightly": {"date": "2026-04-14"}})
    calls = _fake_rustup(monkeypatch, listed="nightly-x86_64-pc-windows-msvc\n")
    setup_rustup.setup_rustup(repo_root=repo)
    assert _actions(calls) == [
        "toolchain list",
        "toolchain remove nightly-x86_64-pc-windows-msvc",
        "toolchain install stable",
        "default none",
    ]


def test_a_malformed_lockfile_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Malformed JSON is the original ``ConvertFrom-Json`` failure, propagated."""
    _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path)
    (repo / "src" / "lockfiles" / "lockfile.json").write_text("{", encoding="utf-8")
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    with pytest.raises(ValueError):
        setup_rustup.setup_rustup(repo_root=repo)


def test_a_missing_overlay_file_is_a_resolution_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing cargo overlay is the resolver's failure, as the original's throw was."""
    _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path, config_user="default")
    (repo / "src" / "users" / "default" / "cargo" / "config.toml").unlink()
    _fake_rustup(monkeypatch, listed="stable-x86_64-pc-windows-msvc\n")
    with pytest.raises(ConfigResolveError, match="no first-level entry"):
        setup_rustup.setup_rustup(repo_root=repo)


def test_a_blank_repository_root_resolves_the_packaged_checkout() -> None:
    """A blank root is the original's ``$PSScriptRoot`` walk, two directories up."""
    assert setup_rustup._repository_root(None) == (Path(__file__).resolve().parents[2])


def test_a_lockfile_without_the_rustup_key_declares_no_pins(tmp_path: Path) -> None:
    """A lockfile carrying no ``rustup`` object answers no pins."""
    repo = tmp_path / "repo"
    path = repo / "src" / "lockfiles" / "lockfile.json"
    path.parent.mkdir(parents=True)
    jsonio.write_atomic(path, {"suggestions": {}})
    assert setup_rustup._rustup_pins(repo) == {}


def test_the_pins_are_the_string_entries_of_the_rustup_object(tmp_path: Path) -> None:
    """Only the string entries survive as pins."""
    repo = tmp_path / "repo"
    path = repo / "src" / "lockfiles" / "lockfile.json"
    path.parent.mkdir(parents=True)
    jsonio.write_atomic(path, {"rustup": {"nightly": "nightly-2026-04-14", "n": 1}})
    assert setup_rustup._rustup_pins(repo) == {"nightly": "nightly-2026-04-14"}


def test_the_channel_spec_of_a_nightly_pin_is_the_pin(tmp_path: Path) -> None:
    """A dated nightly pin is the spec; a stable pin leaves the bare channel."""
    pins = {"nightly": "nightly-2026-04-14", "stable": "1.95.0"}
    assert setup_rustup._channel_spec("nightly", pins) == "nightly-2026-04-14"
    assert setup_rustup._channel_spec("stable", pins) == "stable"
