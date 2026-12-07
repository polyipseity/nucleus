"""Pin the uv tool-set convergence port."""

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import setup_uv

"""Public API of this test module (empty)."""
__all__ = ()

"""The missing-uv line, spelled as the original's ``Write-NucleusError`` was."""
_MISSING_UV = (
    "Invoke-UvSetup: error: uv not found on PATH; ensure astral-sh.uv was "
    "installed by WinGet DSC before calling this function\n"
)

"""The converged host's line, which the original ended with an em dash and a suffix."""
_CONVERGED = "uv: all managed tools already converged — skipping\n"


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the user profile at ``tmp_path/home`` and set a minimal session PATH."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("NUCLEUS_HOST", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin")
    return home


def _repo(
    tmp_path: Path,
    *,
    entries: Sequence[Mapping[str, object]] | None = None,
    registry: bool = True,
    uv_pins: Mapping[str, object] | None = None,
    lockfile: bool = True,
    flake_nodes: Mapping[str, object] | None = None,
) -> Path:
    """Write a repository root holding the desired registry, lockfile, and flake lock."""
    root = tmp_path / "repo"
    if registry:
        path = root / "src" / "modules" / "packages" / "desired.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "uv": {
                        "Windows": list(
                            entries if entries is not None else ({"name": "yamllint"},)
                        )
                    }
                }
            ),
            encoding="utf-8",
        )
    if lockfile:
        path = root / "src" / "lockfiles" / "lockfile.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"uv": dict(uv_pins or {})}), encoding="utf-8")
    path = root / "src" / "flake.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"nodes": dict(flake_nodes or {})}), encoding="utf-8")
    return root


def _github_node(owner: str, repo: str, rev: str) -> dict[str, object]:
    """Return a flake.lock node locked to a GitHub revision."""
    return {"locked": {"type": "github", "owner": owner, "repo": repo, "rev": rev}}


def _fake_uv(
    monkeypatch: pytest.MonkeyPatch,
    *,
    listed: str = "",
    listed_stderr: str = "",
    failures: Mapping[str, int] | None = None,
) -> list[tuple[str, ...]]:
    """Answer every uv child, failing the commands named in ``failures``."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer from the canned table."""
        command = tuple(argv)
        calls.append(command)
        action = " ".join(command[1:])
        returncode = (failures or {}).get(action, 0)
        if action == "tool list":
            return _completed(returncode, listed, listed_stderr)
        return _completed(returncode)

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(setup_uv.shutil, "which", lambda _name: "/uv")
    return calls


def _actions(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the uv sub-command of every recorded child."""
    return [" ".join(call[1:]) for call in calls]


def test_a_missing_uv_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No uv on PATH is reported on stderr and spawns nothing."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_uv.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    setup_uv.setup_uv(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == _MISSING_UV


def test_a_missing_desired_registry_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry that is not there is named with its path."""
    _home(tmp_path, monkeypatch)
    root = _repo(tmp_path, registry=False)
    setup_uv.setup_uv(repo_root=root)
    assert capsys.readouterr().err == (
        "Invoke-UvSetup: error: desired package registry not found at "
        f"'{root / 'src' / 'modules' / 'packages' / 'desired.json'}'\n"
    )


def test_a_registry_without_a_uv_list_for_the_host_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host the registry does not name stops before uv is even probed."""
    _home(tmp_path, monkeypatch)
    root = _repo(tmp_path)
    path = root / "src" / "modules" / "packages" / "desired.json"
    path.write_text(json.dumps({"uv": {"Linux": []}}), encoding="utf-8")
    setup_uv.setup_uv(repo_root=root)
    assert capsys.readouterr().err == (
        "Invoke-UvSetup: error: desired package registry has no uv list for host "
        "'Windows'\n"
    )


def test_a_non_flake_pin_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin the original cannot parse is a hard error naming the tool."""
    _home(tmp_path, monkeypatch)
    root = _repo(tmp_path, entries=[{"name": "yamllint", "pin": "pypi:1.0"}])
    setup_uv.setup_uv(repo_root=root)
    assert capsys.readouterr().err == (
        "Invoke-UvSetup: error: unsupported pin 'pypi:1.0' for tool 'yamllint'; "
        "expected 'flake:<node>'\n"
    )


def test_a_flake_pin_without_a_lockfile_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing flake.lock is reported with the node and the tool that pins it."""
    _home(tmp_path, monkeypatch)
    root = _repo(tmp_path, entries=[{"name": "hermes-agent", "pin": "flake:hermes"}])
    (root / "src" / "flake.lock").unlink()
    setup_uv.setup_uv(repo_root=root)
    assert capsys.readouterr().err == (
        "Invoke-UvSetup: error: tool 'hermes-agent' is pinned to flake node 'hermes' "
        f"but '{root / 'src' / 'flake.lock'}' is missing\n"
    )


def test_a_flake_pin_to_a_missing_node_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flake.lock without the node is reported with the node's name."""
    _home(tmp_path, monkeypatch)
    root = _repo(tmp_path, entries=[{"name": "hermes-agent", "pin": "flake:hermes"}])
    setup_uv.setup_uv(repo_root=root)
    assert capsys.readouterr().err == (
        "Invoke-UvSetup: error: flake.lock has no locked rev for node 'hermes' "
        "(pinned by tool 'hermes-agent')\n"
    )


def test_a_flake_pin_to_a_non_github_node_reports_and_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A node that is not a GitHub input names the tool it cannot serve."""
    _home(tmp_path, monkeypatch)
    root = _repo(
        tmp_path,
        entries=[{"name": "hermes-agent", "pin": "flake:hermes"}],
        flake_nodes={"hermes": {"locked": {"type": "path", "path": "/tmp/x"}}},
    )
    setup_uv.setup_uv(repo_root=root)
    assert capsys.readouterr().err == (
        "Invoke-UvSetup: error: flake node 'hermes' is not a github input; cannot "
        "derive an install source for tool 'hermes-agent'\n"
    )


def test_a_converged_host_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The declared tool is installed, so the convergence line closes the run."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="yamllint v1.35.1\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert _actions(calls) == ["tool list"]
    assert capsys.readouterr().out == _CONVERGED


def test_an_undeclared_installed_tool_is_uninstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """However a tool arrived, an undeclared one is removed and reported."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="black v24.1.0\nyamllint v1.35.1\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert _actions(calls) == ["tool list", "tool uninstall black"]
    assert capsys.readouterr().out == (
        "uv: uninstalling removed tool 'black'\nuv: 'black' uninstalled\n"
    )


def test_a_failing_uninstall_reports_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero uninstall reports on stderr and returns before the installs."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(
        monkeypatch,
        listed="black v24.1.0\n",
        failures={"tool uninstall black": 4},
    )
    setup_uv.setup_uv(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["tool list", "tool uninstall black"]
    captured = capsys.readouterr()
    assert captured.err == "uv: error: 'uv tool uninstall black' failed (exit 4)\n"
    assert captured.out == "uv: uninstalling removed tool 'black'\n"


def test_the_list_parses_only_versioned_tool_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Headers, separators, and an indented binary line never become uninstall candidates."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(
        monkeypatch,
        listed=(
            "litellm v1.109.0\n- litellm\n\nsome header line\n   yamllint v1.35.1\n"
        ),
        listed_stderr="git-filter-repo v2.47.0\n",
    )
    setup_uv.setup_uv(
        repo_root=_repo(
            tmp_path,
            entries=[{"name": "litellm"}, {"name": "git-filter-repo"}],
            uv_pins={"litellm": "1.109.0", "git-filter-repo": "2.47.0"},
        )
    )
    assert _actions(calls) == ["tool list"]


def test_a_missing_tool_installs_with_its_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared tool that is absent installs at its lockfile version."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch)
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert _actions(calls) == ["tool list", "tool install yamllint==1.35.1"]
    assert capsys.readouterr().out == (
        "uv: installing tool 'yamllint==1.35.1'\n"
        "uv: 'yamllint==1.35.1' installed successfully\n"
    )


def test_a_missing_tool_with_extras_and_python_installs_with_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Extras bracket the spec and the Python requirement becomes an argument."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch)
    setup_uv.setup_uv(
        repo_root=_repo(
            tmp_path,
            entries=[{"name": "litellm", "extras": "proxy", "python": "3.11"}],
            uv_pins={"litellm": "1.109.0"},
        )
    )
    assert _actions(calls) == [
        "python install 3.11",
        "tool list",
        "tool install --python 3.11 litellm==1.109.0[proxy]",
    ]
    assert capsys.readouterr().out == (
        "uv: installing tool 'litellm==1.109.0[proxy]' with Python 3.11\n"
        "uv: 'litellm==1.109.0[proxy]' installed successfully\n"
    )


def test_every_declared_python_version_installs_once_sorted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The requirements install once each, in sorted order, before the listing."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="a v1.0.0\nb v1.0.0\n")
    setup_uv.setup_uv(
        repo_root=_repo(
            tmp_path,
            entries=[
                {"name": "a", "python": "3.12"},
                {"name": "b", "python": "3.11"},
                {"name": "c", "python": "3.11"},
            ],
        )
    )
    assert _actions(calls) == [
        "python install 3.11",
        "python install 3.12",
        "tool list",
        "tool install --python 3.11 c @ git+@",
    ]


def test_a_flake_pinned_tool_installs_from_its_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flake pin becomes a git install source, with no version and no extras."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch)
    setup_uv.setup_uv(
        repo_root=_repo(
            tmp_path,
            entries=[
                {"name": "hermes-agent", "pin": "flake:hermes", "extras": "all"},
            ],
            flake_nodes={
                "hermes": _github_node("NousResearch", "hermes-agent", "abc123")
            },
        )
    )
    spec = "hermes-agent @ git+https://github.com/NousResearch/hermes-agent@abc123"
    assert _actions(calls) == ["tool list", f"tool install {spec}"]
    assert capsys.readouterr().out == (
        f"uv: installing tool '{spec}'\nuv: '{spec}' installed successfully\n"
    )


def test_a_flake_pinned_tool_that_is_installed_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hash pin is never compared against the installed version."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="hermes-agent v9.9.9\n")
    setup_uv.setup_uv(
        repo_root=_repo(
            tmp_path,
            entries=[{"name": "hermes-agent", "pin": "flake:hermes"}],
            flake_nodes={
                "hermes": _github_node("NousResearch", "hermes-agent", "abc123")
            },
        )
    )
    assert _actions(calls) == ["tool list"]
    assert capsys.readouterr().out == _CONVERGED


def test_a_tool_at_another_version_reinstalls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A version mismatch reinstalls, and an installed tool takes ``--reinstall``."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="yamllint v1.0.0\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert _actions(calls) == ["tool list", "tool install --reinstall yamllint==1.35.1"]
    assert capsys.readouterr().out == (
        "uv: installing tool 'yamllint==1.35.1'\n"
        "uv: 'yamllint==1.35.1' installed successfully\n"
    )


def test_a_tool_pinned_to_an_empty_version_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty pin keeps the original's quirk: an installed tool stays as it is."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="yamllint v1.0.0\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": ""}))
    assert _actions(calls) == ["tool list"]


def test_an_unpinned_installed_tool_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool the lockfile does not pin is never reinstalled once installed."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="yamllint v1.0.0\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path))
    assert _actions(calls) == ["tool list"]


def test_the_version_comparison_ignores_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A differently cased version is the same version, as PowerShell's ``-ne`` read it."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="Yamllint v1.35.1\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert _actions(calls) == ["tool list"]


def test_a_failing_install_reports_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero install reports on stderr and returns before the next tool."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, failures={"tool install yamllint==1.35.1": 3})
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert _actions(calls) == ["tool list", "tool install yamllint==1.35.1"]
    captured = capsys.readouterr()
    assert captured.err == (
        "uv: error: 'uv tool install yamllint==1.35.1' failed (exit 3)\n"
    )
    assert captured.out == "uv: installing tool 'yamllint==1.35.1'\n"


def test_the_uv_bin_directory_joins_the_session_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The managed bin directory is appended, as the original's branch did."""
    home = _home(tmp_path, monkeypatch)
    _fake_uv(monkeypatch, listed="yamllint v1.35.1\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{home}\\.local\\bin"


def test_a_present_uv_bin_directory_is_not_duplicated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The presence test is a case-insensitive substring, as ``-notlike`` was."""
    home = _home(tmp_path, monkeypatch)
    bin_dir = f"{home}\\.local\\bin".upper()
    monkeypatch.setenv("PATH", f"/usr/bin{os.pathsep}{bin_dir}")
    _fake_uv(monkeypatch, listed="yamllint v1.35.1\n")
    setup_uv.setup_uv(repo_root=_repo(tmp_path, uv_pins={"yamllint": "1.35.1"}))
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{bin_dir}"


def test_an_absent_lockfile_declares_no_version_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No lockfile means no pins, so the original's empty git source quirk survives."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch)
    setup_uv.setup_uv(repo_root=_repo(tmp_path, lockfile=False))
    assert _actions(calls) == ["tool list", "tool install yamllint @ git+@"]


def test_a_non_string_version_pin_is_not_a_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A source-and-revision lockfile entry leaves an installed tool alone."""
    _home(tmp_path, monkeypatch)
    calls = _fake_uv(monkeypatch, listed="discord-music-rpc v1.0.0\n")
    setup_uv.setup_uv(
        repo_root=_repo(
            tmp_path,
            entries=[{"name": "discord-music-rpc"}],
            uv_pins={
                "discord-music-rpc": {
                    "source": "https://github.com/x/y",
                    "rev": "abc",
                }
            },
        )
    )
    assert _actions(calls) == ["tool list"]


def test_a_malformed_lockfile_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Malformed JSON is the original ``ConvertFrom-Json`` failure, propagated."""
    _home(tmp_path, monkeypatch)
    root = _repo(tmp_path)
    (root / "src" / "lockfiles" / "lockfile.json").write_text("{", encoding="utf-8")
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    with pytest.raises(ValueError):
        setup_uv.setup_uv(repo_root=root)


def test_a_blank_repository_root_resolves_the_packaged_checkout() -> None:
    """A blank root is the original's ``$PSScriptRoot`` walk, two directories up."""
    assert setup_uv._repository_root(None) == (Path(__file__).resolve().parents[2])


def test_the_session_path_is_primed_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Priming an already present directory keeps the session PATH byte-identical."""
    home = _home(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", f"/usr/bin{os.pathsep}{home}\\.local\\bin")
    setup_uv._prime_session(f"{home}\\.local\\bin")
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{home}\\.local\\bin"
