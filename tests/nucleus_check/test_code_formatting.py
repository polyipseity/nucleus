"""Tests for step 01: treefmt, then Packer validation with stub children.

Each test runs the step against a fixture checkout with ``treefmt`` and
``packer`` stubs first on ``PATH``; none runs the real formatter, Packer, or a
plugin download. The stubs answer from the environment, so a template can be
made to warn or fail without a plugin cache.
"""

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from nucleus_check.checks import code_formatting
from tests.nucleus_check._steps import make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""The stub ``treefmt``: it succeeds without touching a file."""
_STUB_TREEFMT = """#!/bin/sh
printf 'treefmt stub\\n'
"""

"""The stub ``packer``: it logs, then answers from ``STUB_*`` variables.

``init`` and ``validate`` are the two verbs the step runs, so each one gets one
answer variable and the log proves which verbs a phase reached.
"""
_STUB_PACKER = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_LOG"
case "$1" in
init) exit "${STUB_INIT_RC:-0}" ;;
validate)
  if [ -n "${STUB_WARNING:-}" ]; then
    printf '%s\\n' "$STUB_WARNING" >&2
  fi
  exit "${STUB_VALIDATE_RC:-0}"
  ;;
esac
exit 2
"""

"""The Windows template whose default checksum is ``none``, without the annotation."""
_WINDOWS_UNANNOTATED = """variable "windows_iso_checksum" {
  type    = string
  default = "none"
}

source "qemu" "windows" {
  iso_checksum = var.windows_iso_checksum
}
"""

"""The same template with the annotation that authorizes the warning filter."""
_WINDOWS_ANNOTATED = """variable "windows_iso_checksum" {
  type    = string
  default = "none"
}

source "qemu" "windows" {
  iso_checksum = var.windows_iso_checksum # check-suppress:packer_validate: Microsoft publishes no stable checksums.
}
"""

"""The Windows template path the fixture checkout carries."""
_WINDOWS = Path("src") / "vms" / "Windows" / "packer.pkr.hcl"

"""The NixOS template path the fixture checkout carries."""
_NIXOS = Path("src") / "vms" / "NixOS" / "packer.pkr.hcl"

"""The macOS template path the fixture checkout carries."""
_MACOS = Path("src") / "vms" / "macOS" / "packer.pkr.hcl"


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _write(path: Path, text: str) -> Path:
    """Write ``text`` to ``path``, creating missing parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _executable(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` and mark it executable."""
    _write(path, text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _lockfile() -> str:
    """Return a lockfile with a digest for every architecture the tests may run on."""
    return json.dumps(
        {
            "vm-setup": {
                "nixos-iso": {
                    "aarch64-linux": {"digest": "sha256:aarch64"},
                    "x86_64-linux": {"digest": "sha256:x86_64"},
                }
            }
        }
    )


def _fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write the checkout and both stub children the tests share."""
    root = tmp_path / "repo"
    _write(root / "src/lockfiles/lockfile.json", _lockfile())
    _write(root / _WINDOWS, _WINDOWS_ANNOTATED)
    _write(root / _NIXOS, 'variable "nixos_iso_checksum" {}\n')
    _write(root / _MACOS, 'variable "macos_version" {}\n')
    binary = tmp_path / "bin"
    binary.mkdir()
    _executable(binary / "treefmt", _STUB_TREEFMT)
    _executable(binary / "packer", _STUB_PACKER)
    monkeypatch.setenv("PATH", f"{binary}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "packer.log"))
    monkeypatch.setenv("STUB_WARNING", "")
    monkeypatch.setenv("STUB_INIT_RC", "0")
    monkeypatch.setenv("STUB_VALIDATE_RC", "0")
    monkeypatch.delenv("SANDBOX_RUNTIME", raising=False)
    return root


def _calls(tmp_path: Path) -> tuple[str, ...]:
    """Return every stub ``packer`` invocation, in order."""
    path = tmp_path / "packer.log"
    if not path.exists():
        return ()
    return tuple(line for line in path.read_text(encoding="utf-8").splitlines() if line)


def _validated() -> tuple[str, ...]:
    """Return the template directories this platform validates."""
    if sys.platform == "darwin":
        return ("src/vms/NixOS", "src/vms/Windows", "src/vms/macOS")
    return ("src/vms/NixOS", "src/vms/Windows")


def test_unannotated_none_checksum_fails_naming_the_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An ``iso_checksum`` resolving to ``none`` without the annotation fails the step.

    The error names the line, because the annotation belongs on that line, and
    no template is validated, because the filter may hide the warning only once
    the annotation authorizes it.
    """
    root = _fixture(tmp_path, monkeypatch)
    _write(root / _WINDOWS, _WINDOWS_UNANNOTATED)

    code = code_formatting.run(make_context(tmp_path, repo_root=root), ())

    captured = capsys.readouterr()
    line = next(
        entry
        for entry in _WINDOWS_UNANNOTATED.splitlines()
        if "iso_checksum =" in entry
    )
    assert code == 1
    assert "treefmt OK." in captured.out
    assert (
        "iso_checksum resolves to 'none' without "
        f"'# check-suppress:packer_validate:' annotation: {line}" in captured.err
    )
    assert "packer_validate annotation check failed" in captured.err
    assert _calls(tmp_path) == ()


def test_annotated_none_checksum_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The annotated template passes, and each template is validated in its directory."""
    root = _fixture(tmp_path, monkeypatch)

    code = code_formatting.run(make_context(tmp_path, repo_root=root), ())

    captured = capsys.readouterr()
    directories = _validated()
    calls = _calls(tmp_path)
    assert code == 0
    assert captured.err == ""
    assert "Packer template validation passed." in captured.out
    for directory in directories:
        assert f"validating {directory}..." in captured.out
    assert calls.count("init .") == 2 * len(directories)
    assert len([call for call in calls if call.startswith("validate ")]) == len(
        directories
    )


def test_known_checksum_warning_is_filtered(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The documented warning block disappears; the lines around it stay visible."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "STUB_WARNING",
        "Warning: A checksum of 'none' was specified for the ISO\n"
        "  the block continues here\n"
        "(source code not available)\n"
        "after the warning",
    )

    code = code_formatting.run(make_context(tmp_path, repo_root=root), ())

    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 0
    assert "Warning: A checksum of 'none' was specified" not in text
    assert "the block continues here" not in text
    assert "(source code not available)" not in text
    assert "after the warning" in captured.err


def test_an_unterminated_warning_block_is_replayed_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A warning with no end marker is not the documented block, so nothing is hidden."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "STUB_WARNING",
        "Warning: A checksum of 'none' was specified for the ISO\n"
        "  the block never ends\n"
        "last line of the stream",
    )

    code = code_formatting.run(make_context(tmp_path, repo_root=root), ())

    captured = capsys.readouterr()
    assert code == 0
    assert "Warning: A checksum of 'none' was specified" in captured.err
    assert "the block never ends" in captured.err
    assert "last line of the stream" in captured.err


def test_scoped_run_without_templates_reports_the_skip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no template in scope says so and claims no validation."""
    root = _fixture(tmp_path, monkeypatch)

    context = make_context(tmp_path, repo_root=root, has_args=True)
    code = code_formatting.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert "0 Packer templates in scope — check-packer not run." in captured.out
    assert "Packer template validation passed." not in captured.out
    assert _calls(tmp_path) == ()


def test_missing_packer_is_a_hard_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host without Packer fails the phase instead of skipping it."""
    root = _fixture(tmp_path, monkeypatch)
    binary = tmp_path / "no-packer"
    binary.mkdir()
    _executable(binary / "treefmt", _STUB_TREEFMT)
    monkeypatch.setenv("PATH", str(binary))

    code = code_formatting.run(make_context(tmp_path, repo_root=root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert "packer is required but was not found in PATH" in captured.err
    assert _calls(tmp_path) == ()


def test_sandbox_skips_validation_before_reading_the_template(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The sandbox cannot host Packer's plugin IPC, so the phase reports and skips.

    Packer plugins need Unix sockets, which the sandbox denies, so the notice is
    the phase's whole result there and the annotation gate is not reached.
    """
    root = _fixture(tmp_path, monkeypatch)
    _write(root / _WINDOWS, _WINDOWS_UNANNOTATED)
    monkeypatch.setenv("SANDBOX_RUNTIME", "1")

    code = code_formatting.run(make_context(tmp_path, repo_root=root), ())

    captured = capsys.readouterr()
    assert code == 0
    assert (
        "[notice] Packer validation skipped (SRT sandbox blocks Unix sockets)"
        in captured.out
    )
    assert "iso_checksum resolves to 'none'" not in captured.err
    assert _calls(tmp_path) == ()
