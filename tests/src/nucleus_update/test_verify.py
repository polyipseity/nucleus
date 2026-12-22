"""The installed-version probes: scoping, drift, hashes, and warn-only sections."""

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest

from nucleus_update import verify
from tests.src.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()

"""The two lockfile sections whose pins are model files."""
_MODEL_SECTIONS = ("whisper", "deepfilternet")

"""The ``pwsh`` query the module probe sends for one PSGallery module name."""
_PESTER_QUERY = (
    "pwsh",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
    (
        "Get-Module -ListAvailable -Name 'Pester' | Select-Object -First 1 "
        "| ForEach-Object { $_.Version.ToString() }"
    ),
)


@pytest.fixture(autouse=True)
def _user_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Export a USER root, as every real caller of the command has."""
    root = tmp_path / "user-root"
    root.mkdir()
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root))
    return root


def _write(path: Path, body: dict[str, Any]) -> Path:
    """Write one JSON fixture, creating its directory first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body))
    return path


def _lockfile(repo: Path, body: dict[str, Any]) -> None:
    """Replace the temporary checkout's lockfile."""
    _write(repo / "src" / "lockfiles" / "lockfile.json", body)


def _desired(repo: Path, body: dict[str, Any]) -> None:
    """Replace the temporary checkout's package registry."""
    _write(repo / "src" / "nucleus_packages" / "desired.json", body)


def _sri(content: bytes) -> str:
    """Return the SRI string Nix would record for ``content``."""
    return "sha256-" + base64.b64encode(hashlib.sha256(content).digest()).decode()


def _deployed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: bytes
) -> tuple[Path, Path]:
    """Deploy one model under a temporary USER root and return the root and the file."""
    root = tmp_path / "user"
    model = root / "models" / "ggml.bin"
    model.parent.mkdir(parents=True)
    model.write_bytes(content)
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root))
    return root, model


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
    runner.answer(*_PESTER_QUERY, stdout="6.3.0\n")
    _lockfile(repo, {"psgallery": {"Pester": {"version": "6.2.0", "hash": "sha256-x"}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 1
    assert (
        "psgallery.Pester: expected 6.2.0, installed 6.3.0" in capsys.readouterr().err
    )


def test_psgallery_reads_a_plain_version_pin(
    repo: Path, runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A version-string pin is compared against the installed module version."""
    _lockfile(repo, {"psgallery": {"Pester": "6.2.0"}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 1
    assert "psgallery.Pester: expected 6.2.0, not installed" in capsys.readouterr().err

    runner.answer(*_PESTER_QUERY, stdout="6.2.1\n")
    assert verify.run(repo, "MacBook") == 1
    assert "psgallery.Pester: expected 6.2.0, installed 6.2.1" in (
        capsys.readouterr().err
    )


@pytest.mark.parametrize("section", _MODEL_SECTIONS)
def test_a_model_section_hashes_the_deployed_copy(
    section: str,
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each model section is reported present with the digest it verified.

    The reported value is hex while the pin is SRI, so the probe has decoded the
    pin rather than echoing it.
    """
    _, model = _deployed(tmp_path, monkeypatch, b"abc")
    _lockfile(repo, {section: {model.name: {"hash": _sri(b"abc")}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 0
    hex_digest = hashlib.sha256(b"abc").hexdigest()
    assert f"{model.name} present (sha256:{hex_digest})" in capsys.readouterr().out


@pytest.mark.parametrize("section", _MODEL_SECTIONS)
def test_a_tampered_model_is_reported_with_both_digests(
    section: str,
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A replaced deployed model is drift, and the message carries both digests.

    The deployed copy is the file the model's tool opens, so replacing it is drift
    even though the store copy the hash was pinned from is untouched. Both values
    are named so the drift is diagnosable without rehashing by hand.
    """
    _, model = _deployed(tmp_path, monkeypatch, b"tampered")
    _lockfile(repo, {section: {model.name: {"hash": _sri(b"abc")}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 1
    expected = hashlib.sha256(b"abc").hexdigest()
    found = hashlib.sha256(b"tampered").hexdigest()
    assert (
        f"{section}.{model.name}: expected sha256:{expected}, found {found}"
        in capsys.readouterr().err
    )


@pytest.mark.parametrize("section", _MODEL_SECTIONS)
def test_a_model_that_was_never_deployed_is_reported(
    section: str,
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pin with nothing deployed fails as a missing file instead of passing quietly."""
    root = tmp_path / "user"
    (root / "models").mkdir(parents=True)
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(root))
    _lockfile(repo, {section: {"absent.bin": {"hash": _sri(b"abc")}}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 1
    path = root / "models" / "absent.bin"
    assert f"{section}.absent.bin: not deployed at {path}" in capsys.readouterr().err


@pytest.mark.parametrize("section", _MODEL_SECTIONS)
def test_an_empty_model_section_is_a_no_op(
    section: str,
    repo: Path,
    runner: Runner,
    commands: set[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host that pins no model must not report drift it cannot have."""
    _lockfile(repo, {section: {}})
    _desired(repo, {})
    assert verify.run(repo, "MacBook") == 0
    assert "all applicable pinned sections match" in capsys.readouterr().out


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
