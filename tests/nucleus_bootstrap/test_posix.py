"""Tests for the POSIX bootstrap flow, with every child stubbed."""

import hashlib
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_bootstrap import posix, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this test module (empty)."""
__all__ = ()

"""A representative dependency env file, mirroring the real sections."""
_VERSION_FILE = """# --- PROVISION: POSIX -----------------------------------------------------

NUCLEUS_BUN_VERSION=1.4.4
NUCLEUS_GNUPG_VERSION=2.5.21
NUCLEUS_LIBNOTIFY_SCOPE=linux
NUCLEUS_NIX_INSTALLER_SHA256=SHA
NUCLEUS_NIX_INSTALLER_URL=https://example.invalid/install

# --- CHECK-ONLY: POSIX ----------------------------------------------------

NUCLEUS_YQ_VERSION=4.53.3
"""


def _completed(
    status: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr=stderr)


def _pinned(tmp_path: Path, sha: str = "SHA") -> versions.Versions:
    """Write the sample env file and return its parsed pins."""
    text = _VERSION_FILE.replace(
        "NUCLEUS_NIX_INSTALLER_SHA256=SHA", f"NUCLEUS_NIX_INSTALLER_SHA256={sha}"
    )
    path = tmp_path / "bootstrap-versions.env"
    path.write_text(text, encoding="utf-8")
    return versions.load(path)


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
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/sudo" if name == "sudo" else None
    )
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
    monkeypatch.setattr(posix.shutil, "which", lambda name: None)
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
    ("present", "message"),
    (
        (True, "Bootstrap dependencies already present, skipping installation."),
        (False, "Installing bootstrap-managed dependencies..."),
    ),
)
def test_profile_add_only_runs_when_the_attribute_is_absent(
    present: bool,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An attribute already in the profile is left alone."""
    calls: list[tuple[str, ...]] = []

    def fake_nix(arguments: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the profile probe and record the add."""
        calls.append(arguments)
        return _completed(stdout="bootstrap-deps" if present else "")

    monkeypatch.setattr(posix, "run_nix", fake_nix)
    posix._install_profile(
        tmp_path,
        posix.PROVISION_DEPS,
        "Installing bootstrap-managed dependencies...",
        "Bootstrap dependencies already present, skipping installation.",
    )
    assert message in capsys.readouterr().out
    assert len(calls) == (1 if present else 2)
    assert (
        ("profile", "add", f"{tmp_path}/src#bootstrap-deps") in calls
    ) is not present


def test_verify_deps_names_the_first_missing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every selected section is checked, and the missing binary is named."""
    monkeypatch.setattr(posix, "_add_profile_to_path", lambda: None)
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: None if name == "bun" else f"/bin/{name}"
    )
    with pytest.raises(BootstrapError):
        posix.verify_deps(tmp_path, _pinned(tmp_path), with_check_deps=False)
    assert "missing from PATH after profile add: bun" in capsys.readouterr().err


def test_verify_deps_reports_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A complete PATH prints the shell's verification line."""
    monkeypatch.setattr(posix, "_add_profile_to_path", lambda: None)
    monkeypatch.setattr(posix.shutil, "which", lambda name: f"/bin/{name}")
    posix.verify_deps(tmp_path, _pinned(tmp_path), with_check_deps=True)
    assert "Bootstrap dependency binaries verified" in capsys.readouterr().out


def test_handoff_forwards_every_selected_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The apply argv is the script's order: sync flags, target user, passthrough."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(posix, "run_nix", lambda arguments: calls.append(arguments))
    options = Options(
        apply=True,
        ai_sync=False,
        replica_sync=True,
        target_user="guest",
        passthrough=("--store-audit",),
    )
    posix._hand_off(tmp_path, options)
    assert calls[0] == (
        "run",
        f"{tmp_path}/src#apply",
        "--",
        "--no-ai-sync",
        "--replica-sync",
        "--target-user",
        "guest",
        "--store-audit",
    )


def test_pwsh_modules_install_each_lockfile_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each ``name|version`` line reaches the shared install helper."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text("{}", encoding="utf-8")
    helper = tmp_path / "src" / "scripts" / "packages" / "install-pwsh-module.sh"
    helper.parent.mkdir(parents=True)
    helper.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        posix.shutil, "which", lambda name: "/usr/bin/pwsh" if name == "pwsh" else None
    )
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **options: bool) -> process.Completed:
        """Answer the pwsh listing with two pins, then succeed."""
        calls.append(argv)
        if argv[0] == "/usr/bin/pwsh":
            return _completed(stdout="Pester|5.7.1\nPSScriptAnalyzer|1.25.0\n")
        return _completed()

    monkeypatch.setattr(posix.process, "run", fake_run)
    posix.provision_pwsh_modules(tmp_path)
    assert calls[1] == (str(helper), "/usr/bin/pwsh", "Pester", "5.7.1", "")
    assert calls[2] == (str(helper), "/usr/bin/pwsh", "PSScriptAnalyzer", "1.25.0", "")


def test_pwsh_module_provisioning_is_skipped_without_pwsh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ``pwsh`` means no module work at all."""
    monkeypatch.setattr(posix.shutil, "which", lambda name: None)
    posix.provision_pwsh_modules(tmp_path)
