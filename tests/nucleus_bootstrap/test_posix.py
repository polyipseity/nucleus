"""Tests for the POSIX bootstrap flow, with every child stubbed."""

import hashlib
import io
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_bootstrap import posix, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options
from nucleus_packages import pwsh_module

"""Public API of this test module (empty)."""
__all__ = ()

"""A representative POSIX provision env file."""
_PROVISION_FILE = """# POSIX provisioning pins.

NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_GNUPG_VERSION=2.5.21
NUCLEUS_LIBNOTIFY_SCOPE=linux
NUCLEUS_NIX_INSTALLER_SHA256=SHA
NUCLEUS_NIX_INSTALLER_URL=https://example.invalid/install
"""

"""A representative shared check-only env file."""
_CHECK_FILE = """# Shared check-only pins.

NUCLEUS_YQ_VERSION=4.53.3
"""


def _completed(
    status: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr=stderr)


def _pinned(tmp_path: Path, sha: str = "SHA") -> versions.Versions:
    """Write the sample POSIX env files and return their parsed pins."""
    text = _PROVISION_FILE.replace(
        "NUCLEUS_NIX_INSTALLER_SHA256=SHA", f"NUCLEUS_NIX_INSTALLER_SHA256={sha}"
    )
    (tmp_path / "bootstrap.posix.env").write_text(text, encoding="utf-8")
    (tmp_path / "bootstrap.check.env").write_text(_CHECK_FILE, encoding="utf-8")
    return versions.load(tmp_path, "posix")


def test_macos_mount_is_skipped_when_nix_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host that already carries ``/nix`` takes no action."""
    monkeypatch.setattr(posix.sys, "platform", "darwin")
    monkeypatch.setattr(posix, "_nix_mount_present", lambda: True)
    called: list[object] = []
    monkeypatch.setattr(posix.process, "run", lambda *a, **k: called.append(a))
    posix.ensure_macos_nix_mount()
    assert called == []


def test_macos_mount_appends_nix_and_stops(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing ``/nix`` appends the declaration through sudo, then refuses to continue."""
    monkeypatch.setattr(posix.sys, "platform", "darwin")
    monkeypatch.setattr(posix, "_nix_mount_present", lambda: False)
    monkeypatch.setattr(posix, "_synthetic_conf_declares_nix", lambda: False)
    monkeypatch.setenv("NUCLEUS_PRIVILEGE_COMMAND", "/usr/bin/sudo")
    calls: list[tuple[tuple[str, ...], str | None]] = []

    def fake_run(argv: tuple[str, ...], **options: str) -> process.Completed:
        """Record the sudo invocation and its stdin."""
        calls.append((argv, options.get("input")))
        return _completed()

    monkeypatch.setattr(posix.process, "run", fake_run)
    with pytest.raises(BootstrapError) as raised:
        posix.ensure_macos_nix_mount()
    assert raised.value.code == 1
    assert calls == [(("/usr/bin/sudo", "tee", "-a", "/etc/synthetic.conf"), "nix\n")]
    assert "Reboot once to materialize /nix" in capsys.readouterr().err


def test_macos_mount_without_sudo_is_a_hard_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No sudo means the declaration cannot be written, which is fatal."""
    monkeypatch.setattr(posix.sys, "platform", "darwin")
    monkeypatch.setattr(posix, "_nix_mount_present", lambda: False)
    monkeypatch.setattr(posix, "_synthetic_conf_declares_nix", lambda: False)
    monkeypatch.delenv("NUCLEUS_PRIVILEGE_COMMAND", raising=False)
    with pytest.raises(BootstrapError):
        posix.ensure_macos_nix_mount()
    assert "sudo is required to write /etc/synthetic.conf" in capsys.readouterr().err


def test_install_is_skipped_when_nix_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installed ``nix`` means no download at all."""
    monkeypatch.setattr(posix.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls: list[object] = []
    monkeypatch.setattr(posix.process, "run", lambda *a, **k: calls.append(a))
    posix.install_nix_if_missing(_pinned(tmp_path))
    assert calls == []


def test_install_downloads_verifies_and_runs_the_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pinned URL is downloaded, its digest checked, and ``sh`` runs it."""
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(
        posix.shutil,
        "which",
        lambda name: None if name == "nix" else f"/usr/bin/{name}",
    )
    monkeypatch.setattr(posix, "_activate_nix_profile", lambda: None)
    monkeypatch.setattr(posix, "_require_command", lambda name: None)
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: str) -> process.Completed:
        """Record the call and create the file curl asked for."""
        calls.append(argv)
        if argv[0] == "curl":
            Path(argv[argv.index("-o") + 1]).write_bytes(payload)
        return _completed()

    monkeypatch.setattr(posix.process, "run", fake_run)
    posix.install_nix_if_missing(_pinned(tmp_path, sha))
    assert calls[0] == (
        "curl",
        "-fsSL",
        "https://example.invalid/install",
        "-o",
        calls[0][-1],
    )
    assert calls[1][2] == "--yes"
    assert calls[1][3] == "--no-daemon"


def test_install_accepts_an_upper_case_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pin written in upper case verifies the same bytes and runs the installer.

    The env file spells digests in upper case while ``hexdigest`` yields lower case,
    so this is the case a spelling-sensitive comparison refuses.
    """
    payload = b"installer"
    sha = hashlib.sha256(payload).hexdigest().upper()
    monkeypatch.setattr(
        posix.shutil,
        "which",
        lambda name: None if name == "nix" else f"/usr/bin/{name}",
    )
    monkeypatch.setattr(posix, "_activate_nix_profile", lambda: None)
    monkeypatch.setattr(posix, "_require_command", lambda name: None)
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: str) -> process.Completed:
        """Record the call and create the file curl asked for."""
        calls.append(argv)
        if argv[0] == "curl":
            Path(argv[argv.index("-o") + 1]).write_bytes(payload)
        return _completed()

    monkeypatch.setattr(posix.process, "run", fake_run)
    posix.install_nix_if_missing(_pinned(tmp_path, sha))
    assert calls[1][1] == calls[0][-1]


def test_install_rejects_a_checksum_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A digest that does not match the pin aborts before anything executes."""
    monkeypatch.setattr(
        posix.shutil,
        "which",
        lambda name: None if name == "nix" else f"/usr/bin/{name}",
    )

    def fake_run(argv: tuple[str, ...], **options: str) -> process.Completed:
        """Write an installer body the digest check will reject."""
        if argv[0] == "curl":
            Path(argv[argv.index("-o") + 1]).write_bytes(b"other")
        return _completed()

    monkeypatch.setattr(posix.process, "run", fake_run)
    with pytest.raises(BootstrapError):
        posix.install_nix_if_missing(_pinned(tmp_path, "deadbeef"))
    assert "Nix installer checksum mismatch" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("listing", "present"),
    (
        (
            (
                "Name:               bootstrap-deps\n"
                "Flake attribute:    packages.aarch64-darwin.bootstrap-deps\n"
            ),
            True,
        ),
        ("Flake attribute:    packages.aarch64-darwin.bootstrap-deps-extra\n", False),
        ("", False),
    ),
)
def test_profile_add_only_runs_when_the_attribute_is_absent(
    listing: str,
    present: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Only a whole attribute entry counts, so a longer name is not present."""
    calls: list[tuple[str, ...]] = []

    def fake_nix(arguments: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the profile probe with ``listing`` and record the add."""
        calls.append(arguments)
        return _completed(stdout=listing)

    monkeypatch.setattr(posix, "run_nix", fake_nix)
    posix._install_profile(
        tmp_path,
        posix.PROVISION_DEPS,
        "Installing bootstrap-managed dependencies...",
        "Bootstrap dependencies already present, skipping installation.",
    )
    captured = capsys.readouterr().out
    assert ("Bootstrap dependencies already present" in captured) is present
    assert len(calls) == (1 if present else 2)
    assert (
        ("profile", "add", f"{tmp_path}/src#bootstrap-deps") in calls
    ) is not present


def test_verify_deps_names_the_first_missing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every selected section is checked, and the missing binary is named."""
    # WHY the platform: the flow is the POSIX one, and its platform decides which
    # pins are in scope, so the suite supplies it rather than the host.
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "_add_profile_to_path", lambda: None)
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: None if name == "bun" else f"/bin/{name}"
    )
    with pytest.raises(BootstrapError):
        posix.verify_deps(tmp_path, _pinned(tmp_path), with_check_deps=False)
    assert "missing from PATH after profile add: bun" in capsys.readouterr().err


def test_verify_deps_refuses_an_unsupported_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host that is neither macOS nor Linux is named rather than read as Linux."""
    monkeypatch.setattr(posix, "_add_profile_to_path", lambda: None)
    monkeypatch.setattr(posix.sys, "platform", "freebsd15")
    with pytest.raises(BootstrapError):
        posix.verify_deps(tmp_path, _pinned(tmp_path), with_check_deps=False)
    assert "freebsd15" in capsys.readouterr().err


def test_verify_deps_reports_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A complete PATH prints the verification line."""
    # WHY the platform: see ``test_verify_deps_names_the_first_missing_binary``.
    monkeypatch.setattr(posix.sys, "platform", "linux")
    monkeypatch.setattr(posix, "_add_profile_to_path", lambda: None)
    monkeypatch.setattr(posix.shutil, "which", lambda name: f"/bin/{name}")
    posix.verify_deps(tmp_path, _pinned(tmp_path), with_check_deps=True)
    assert capsys.readouterr().out == (
        "bootstrap: Bootstrap dependency binaries verified from "
        f"{tmp_path / 'bootstrap.posix.env'} and "
        f"{tmp_path / 'bootstrap.check.env'}.\n"
    )


def test_verify_deps_skips_a_tool_scoped_to_another_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A linux-scoped pin is not required on macOS, and is required on Linux."""
    monkeypatch.setattr(posix, "_add_profile_to_path", lambda: None)
    monkeypatch.setattr(
        posix.shutil,
        "which",
        lambda name: None if name == "notify-send" else f"/bin/{name}",
    )
    monkeypatch.setattr(posix.sys, "platform", "darwin")
    posix.verify_deps(tmp_path, _pinned(tmp_path), with_check_deps=False)
    assert "notify-send" not in capsys.readouterr().out
    monkeypatch.setattr(posix.sys, "platform", "linux")
    with pytest.raises(BootstrapError):
        posix.verify_deps(tmp_path, _pinned(tmp_path), with_check_deps=False)
    assert "notify-send" in capsys.readouterr().err


def test_handoff_forwards_every_selected_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply argv follows the flag order: sync flags, target user, passthrough."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(posix, "run_nix", lambda arguments: calls.append(arguments))
    options = Options(
        apply=True,
        ai_sync=False,
        replica_sync=True,
        target_user="guest",
        passthrough=("--store-audit", "two words"),
    )
    posix._hand_off(tmp_path, options)
    assert calls[0] == (
        "run",
        f"{tmp_path}/src#nucleus",
        "--",
        "apply",
        "--no-ai-sync",
        "--replica-sync",
        "--target-user",
        "guest",
        "--store-audit",
        "two words",
    )


def test_pwsh_modules_install_each_lockfile_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each ``name|version`` line reaches the ``nucleus packages`` verb."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    monkeypatch.setenv("NUCLEUS_PRIVILEGE_COMMAND", "/usr/bin/sudo")
    listed: list[tuple[str, ...]] = []
    installed: list[tuple[str, ...]] = []

    def fake_listing(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the pwsh listing with two pins and record that it ran alone."""
        listed.append(argv)
        return _completed(stdout="Pester|5.7.1\nPSScriptAnalyzer|1.25.0\n")

    def fake_install(argv: Sequence[str]) -> int:
        """Record the verb's positionals and report success."""
        installed.append(tuple(argv))
        return 0

    monkeypatch.setattr(posix.process, "run", fake_listing)
    monkeypatch.setattr(pwsh_module, "run", fake_install)
    posix.provision_pwsh_modules(tmp_path)
    assert len(listed) == 1
    assert installed == [
        ("/usr/bin/pwsh", "Pester", "5.7.1", "/usr/bin/sudo"),
        ("/usr/bin/pwsh", "PSScriptAnalyzer", "1.25.0", "/usr/bin/sudo"),
    ]


def test_pwsh_module_listing_failure_fails_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed listing is a named error, never a silent success with no install."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    monkeypatch.setenv("NUCLEUS_PRIVILEGE_COMMAND", "/usr/bin/sudo")
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Fail the listing and record that no helper was invoked."""
        calls.append(argv)
        return _completed(status=2, stderr="boom")

    monkeypatch.setattr(posix.process, "run", fake_run)
    with pytest.raises(BootstrapError) as raised:
        posix.provision_pwsh_modules(tmp_path)
    assert raised.value.code == 1
    assert f"failed to list the PowerShell module pins from {lockfile}" in (
        capsys.readouterr().err
    )
    assert len(calls) == 1


def test_pwsh_module_provisioning_without_sudo_is_a_hard_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin that needs installing without a privilege command stops the run."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    monkeypatch.delenv("NUCLEUS_PRIVILEGE_COMMAND", raising=False)
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the listing with one pin, then record any helper call."""
        calls.append(argv)
        if argv[0] == "/usr/bin/pwsh":
            return _completed(stdout="Pester|5.7.1\n")
        return _completed()

    monkeypatch.setattr(posix.process, "run", fake_run)
    with pytest.raises(BootstrapError) as raised:
        posix.provision_pwsh_modules(tmp_path)
    assert raised.value.code == 1
    assert "sudo is required" in capsys.readouterr().err
    assert len(calls) == 1


def test_pwsh_module_provisioning_without_pins_needs_no_privilege(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listing with nothing to install never demands a privilege command."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    monkeypatch.delenv("NUCLEUS_PRIVILEGE_COMMAND", raising=False)
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the listing with no pins."""
        calls.append(argv)
        return _completed()

    monkeypatch.setattr(posix.process, "run", fake_run)
    posix.provision_pwsh_modules(tmp_path)
    assert len(calls) == 1


def test_pwsh_module_provisioning_is_skipped_without_pwsh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ``pwsh`` means no module work at all."""
    monkeypatch.setattr(posix.shutil, "which", lambda name: None)
    posix.provision_pwsh_modules(tmp_path)


def test_run_nix_forwards_output_an_ascii_console_cannot_carry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check mark in ``nix`` output reaches a ``LANG=C`` console instead of raising."""
    monkeypatch.setattr(
        posix.process,
        "run",
        lambda *_args, **_options: _completed(stdout="ok \u2713\n"),
    )
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="ascii", newline="")
    monkeypatch.setattr(posix.sys, "stdout", console)
    posix.run_nix(("--version",))
    console.flush()
    assert buffer.getvalue() == b"ok ?\n"
