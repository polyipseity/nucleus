"""The installed-version probes: scoping, drift, hashes, and warn-only sections."""

import base64
import hashlib
import json
import os
from pathlib import Path

import pytest

from nucleus_update import verify
from tests.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _user_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Export a USER root, as sourcing lib.sh does for every real caller."""
    root = tmp_path / "user-root"
    root.mkdir()
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root))
    return root


def _write(path: Path, body: dict) -> Path:
    """Write one JSON fixture, creating its directory first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body))
    return path


def _lockfile(repo: Path, body: dict) -> None:
    """Replace the temporary checkout's lockfile."""
    _write(repo / "src" / "lockfiles" / "lockfile.json", body)


def _desired(repo: Path, body: dict) -> None:
    """Replace the temporary checkout's package registry."""
    _write(repo / "src" / "modules" / "packages" / "desired.json", body)


def _sri(content: bytes) -> str:
    """Return the SRI string Nix would record for ``content``."""
    return "sha256-" + base64.b64encode(hashlib.sha256(content).digest()).decode()


def test_desired_scoping_ignores_another_hosts_pins(
    repo: Path,
    home: Path,
    runner: Runner,
    commands: set[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Windows-only bun pin is never drift against a MacBook's globals."""
    global_json = home / ".bun" / "install" / "global" / "package.json"
    _write(global_json, {"dependencies": {"pi": "1.0.0"}})
    _lockfile(repo, {"bun": {"pi": "1.0.0", "win-only": "9.9.9"}})
    _desired(
        repo, {"bun": {"MacBook": [{"name": "pi"}], "Windows": [{"name": "win-only"}]}}
    )
    assert verify.run(repo, "MacBook") == 0
    assert "all applicable pinned sections match" in capsys.readouterr().out


def test_bun_reports_missing_and_mismatched_globals(
    repo: Path,
    home: Path,
    runner: Runner,
    commands: set[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An absent package and a different version both count as drift."""
    global_json = home / ".bun" / "install" / "global" / "package.json"
    _write(global_json, {"dependencies": {"other": "2.0.0"}})
    _lockfile(repo, {"bun": {"pi": "1.0.0", "other": "1.0.0"}})
    _desired(repo, {"bun": {"MacBook": [{"name": "pi"}, {"name": "other"}]}})
    assert verify.run(repo, "MacBook") == 1
    captured = capsys.readouterr()
    assert "bun.pi: expected 1.0.0, not installed" in captured.err
    assert "bun.other: expected 1.0.0, installed 2.0.0" in captured.err
    assert "found 2 pinned section(s) with version drift" in captured.err


def test_uv_version_pin_compares_the_tool_list(
    repo: Path, runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """``uv tool list`` is the installed set for a version pin."""
    runner.answer("uv", "tool", "list", stdout="black v23.0.0\n")
    _lockfile(repo, {"uv": {"black": "24.0.0"}})
    _desired(repo, {"uv": {"MacBook": [{"name": "black"}]}})
    assert verify.run(repo, "MacBook") == 1
    assert "uv.black: expected 24.0.0, installed 23.0.0" in capsys.readouterr().err


def test_uv_revision_pin_reads_the_pep610_record(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An object pin is verified through the commit uv recorded."""
    tools = tmp_path / "tools"
    record = (
        tools
        / "tool"
        / "lib"
        / "python3.14"
        / "site-packages"
        / "x.dist-info"
        / "direct_url.json"
    )
    _write(record, {"vcs_info": {"commit_id": "abc123"}})
    monkeypatch.setenv("UV_TOOL_DIR", str(tools))
    runner.answer("uv", "tool", "list", stdout="tool v1.0.0\n")
    _lockfile(repo, {"uv": {"tool": {"rev": "abc123"}}})
    _desired(repo, {"uv": {"MacBook": [{"name": "tool"}]}})
    assert verify.run(repo, "MacBook") == 0


def test_uv_revision_pin_reports_a_mismatch(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A different installed commit is drift."""
    tools = tmp_path / "tools"
    record = tools / "tool" / "direct_url.json"
    _write(record, {"vcs_info": {"commit_id": "def456"}})
    monkeypatch.setenv("UV_TOOL_DIR", str(tools))
    runner.answer("uv", "tool", "list", stdout="tool v1.0.0\n")
    _lockfile(repo, {"uv": {"tool": {"rev": "abc123"}}})
    _desired(repo, {"uv": {"MacBook": [{"name": "tool"}]}})
    assert verify.run(repo, "MacBook") == 1
    assert (
        "uv.tool: expected revision abc123, installed def456" in capsys.readouterr().err
    )


def test_rustup_checks_the_stable_toolchain(
    repo: Path, runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The pinned stable version must be an installed toolchain."""
    runner.answer("rustup", "toolchain", "list", stdout="stable-aarch64-apple-darwin\n")
    _lockfile(repo, {"rustup": {"stable": "1.95.0"}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 1
    assert "expected toolchain stable-1.95.0 not installed" in capsys.readouterr().err

    runner.answer(
        "rustup",
        "toolchain",
        "list",
        stdout="stable-1.95.0-aarch64-apple-darwin\n",
    )
    assert verify.run(repo, "MacBook") == 0
    assert "stable-1.95.0 present" in capsys.readouterr().out


def test_psgallery_reads_an_object_pins_version(
    repo: Path, runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """An object pin is compared by version, not by its hash."""
    runner.answer(
        "pwsh",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "Get-Module -ListAvailable -Name 'Pester' | Select-Object -First 1 "
        "| ForEach-Object { $_.Version.ToString() }",
        stdout="6.3.0\n",
    )
    _lockfile(repo, {"psgallery": {"Pester": {"version": "6.2.0", "hash": "sha256-x"}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 1
    assert (
        "psgallery.Pester: expected 6.2.0, installed 6.3.0" in capsys.readouterr().err
    )


def test_model_hashes_the_deployed_file(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pinned model must be present and still hash to its SRI value."""
    root = tmp_path / "user"
    model = root / "models" / "ggml.bin"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"weights")
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root))
    _lockfile(repo, {"whisper": {"ggml.bin": {"hash": _sri(b"weights")}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 0
    assert "ggml.bin present" in capsys.readouterr().out

    _lockfile(repo, {"whisper": {"ggml.bin": {"hash": _sri(b"other")}}})
    assert verify.run(repo, "MacBook") == 1
    assert "expected sha256:" in capsys.readouterr().err


def test_unset_user_root_names_the_missing_export(
    repo: Path,
    runner: Runner,
    commands: set[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probe that needs the root fails instead of guessing a path."""
    monkeypatch.delenv("NUCLEUS_USER_ROOT")
    _lockfile(repo, {"whisper": {"ggml.bin": {"hash": _sri(b"weights")}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 1
    assert "NUCLEUS_USER_ROOT is unset; cannot verify the whisper model" in (
        capsys.readouterr().err
    )


def test_superpowers_symlink_must_point_into_the_store(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A real Nix store target passes; a copy elsewhere is reported."""
    root = tmp_path / "user"
    plugin = root / "plugins" / "superpowers"
    plugin.parent.mkdir(parents=True)
    os.symlink("/nix/store/abc-superpowers", plugin)
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root))
    _lockfile(repo, {"cursor": {"superpowers": {"rev": "abc"}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 0
    assert (
        "abc present (store path: /nix/store/abc-superpowers)"
        in capsys.readouterr().out
    )

    plugin.unlink()
    plugin.symlink_to(tmp_path / "elsewhere")
    assert verify.run(repo, "MacBook") == 1
    assert "is not a Nix store path" in capsys.readouterr().err


def test_suggestions_and_extensions_only_warn(
    repo: Path, runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A drifted extension and every suggestion section warn but never fail."""
    runner.answer(
        "code",
        "--list-extensions",
        "--show-versions",
        stdout="ms-python.python@2024.2.0\n",
    )
    _lockfile(
        repo,
        {
            "suggestions": {
                "vscode": {"ms-python.python": "2024.1.0"},
                "cursor": {"ms-python.python": "2024.1.0"},
                "opencode": {"pkg": {"rev": "abc"}},
            }
        },
    )
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 0
    captured = capsys.readouterr()
    assert "ms-python.python: expected 2024.1.0, installed 2024.2.0 (warn-only)" in (
        captured.err
    )
    assert "opencode: non-authoritative suggestion" in captured.err
    assert "vscode: non-authoritative suggestion" in captured.err


def test_missing_lockfile_is_reported(
    repo: Path,
    runner: Runner,
    commands: set[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without a lockfile there is nothing to verify."""
    (repo / "src" / "lockfiles" / "lockfile.json").unlink()
    assert verify.run(repo, "MacBook") == 1
    assert "lockfile.json could not be read" in capsys.readouterr().err


def test_desired_registry_is_required(
    repo: Path, runner: Runner, commands: set[str]
) -> None:
    """A missing registry is fatal, so an empty scope cannot pass silently."""
    _write(repo / "src" / "lockfiles" / "lockfile.json", {})
    with pytest.raises(
        verify.console.UpdateError, match="desired package registry not found"
    ):
        verify.run(repo, "MacBook")
