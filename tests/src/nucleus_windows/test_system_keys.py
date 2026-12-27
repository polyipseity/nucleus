"""Tests for the three Windows key and service steps."""

import pathlib

import pytest

from nucleus.core import process
from nucleus_windows import system_keys

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _completed(
    argv: tuple[str, ...], returncode: int = 0, stdout: str = ""
) -> process.Completed:
    """Return a completed child with a fixed status."""
    return process.Completed(argv=argv, returncode=returncode, stdout=stdout, stderr="")


def test_a_missing_manifest_is_an_error(tmp_path: pathlib.Path) -> None:
    """The manifest names the candidates, so its absence is not silence."""
    with pytest.raises(
        FileNotFoundError, match="guest SSH public key manifest not found"
    ):
        system_keys.guest_ssh_public_key(tmp_path, tmp_path / ".ssh")


def test_no_ssh_directory_answers_none(tmp_path: pathlib.Path) -> None:
    """An account with no `.ssh` has no key to offer."""
    manifest = (
        tmp_path
        / "src"
        / "nucleus_vm"
        / "manifests"
        / "vm-guest-ssh-public-key-paths.json"
    )
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"staticRelativePaths": ["id_ed25519.pub"]}')
    assert system_keys.guest_ssh_public_key(tmp_path, tmp_path / ".ssh") is None


def test_the_static_candidate_wins(tmp_path: pathlib.Path) -> None:
    """A static path is tried before any username template."""
    manifest = (
        tmp_path
        / "src"
        / "nucleus_vm"
        / "manifests"
        / "vm-guest-ssh-public-key-paths.json"
    )
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '{"staticRelativePaths": ["missing.pub", "id_ed25519.pub"],'
        ' "usernameRelativePathTemplates": ["ssh_personal_{username}.pub"]}'
    )
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    (ssh / "id_ed25519.pub").write_text("  ssh-ed25519 AAAA static\n")
    (ssh / "ssh_personal_poly.pub").write_text("ssh-ed25519 AAAA personal\n")
    assert (
        system_keys.guest_ssh_public_key(tmp_path, ssh, "poly")
        == "ssh-ed25519 AAAA static"
    )


def test_the_username_template_is_used_without_a_static_key(
    tmp_path: pathlib.Path,
) -> None:
    """With no static candidate the template resolves for the named user."""
    manifest = (
        tmp_path
        / "src"
        / "nucleus_vm"
        / "manifests"
        / "vm-guest-ssh-public-key-paths.json"
    )
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '{"staticRelativePaths": ["absent.pub"],'
        ' "usernameRelativePathTemplates": ["ssh_personal_{username}.pub"]}'
    )
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    (ssh / "ssh_personal_poly.pub").write_text("ssh-ed25519 AAAA personal\n")
    assert (
        system_keys.guest_ssh_public_key(tmp_path, ssh, "poly")
        == "ssh-ed25519 AAAA personal"
    )


def test_an_empty_username_skips_the_templates(tmp_path: pathlib.Path) -> None:
    """Without a username the templates cannot resolve, so they are skipped."""
    manifest = (
        tmp_path
        / "src"
        / "nucleus_vm"
        / "manifests"
        / "vm-guest-ssh-public-key-paths.json"
    )
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '{"usernameRelativePathTemplates": ["ssh_personal_{username}.pub"]}'
    )
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    (ssh / "ssh_personal_poly.pub").write_text("ssh-ed25519 AAAA personal\n")
    assert system_keys.guest_ssh_public_key(tmp_path, ssh, "  ") is None


def test_a_present_key_returns_immediately(tmp_path: pathlib.Path) -> None:
    """An existing key means there is nothing to generate."""
    key = tmp_path / "ssh_host_ed25519_key"
    key.write_text("")
    assert system_keys.initialize_ssh_host_key(key) is True


def test_no_sshd_warns_and_answers_false(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A machine without sshd cannot generate a key yet."""
    warned: list[str] = []
    monkeypatch.setattr(system_keys, "_service_known", lambda _name, **kwargs: False)
    monkeypatch.setattr(system_keys, "_emit", lambda m, level=None: warned.append(m))
    assert system_keys.initialize_ssh_host_key(tmp_path / "key") is False
    assert len(warned) == 1
    assert "sshd service not installed" in warned[0]


def test_an_absent_key_after_the_wait_warns(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key that never appears is a warning that names the timeout."""
    warned: list[str] = []
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(system_keys, "_service_known", lambda _name, **kwargs: True)
    monkeypatch.setattr(system_keys, "_service_running", lambda _name, **kwargs: False)
    monkeypatch.setattr(
        system_keys, "_service", lambda n, a, **kwargs: calls.append((n, a))
    )
    monkeypatch.setattr(system_keys.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        system_keys,
        "_emit",
        lambda m, level=None, **kwargs: warned.append(m) if level else None,
    )
    assert (
        system_keys.initialize_ssh_host_key(tmp_path / "key", timeout_seconds=2)
        is False
    )
    assert calls == [("sshd", "start"), ("sshd", "stop")]
    assert len(warned) == 1
    assert "still absent after 2s" in warned[0]


def test_a_generated_key_reports_success(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the key exists the step reports it and leaves sshd stopped."""
    key = tmp_path / "key"
    messages: list[str] = []
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(system_keys, "_service_known", lambda _name, **kwargs: True)
    monkeypatch.setattr(system_keys, "_service_running", lambda _name, **kwargs: False)
    monkeypatch.setattr(
        system_keys,
        "_service",
        lambda n, a, **kwargs: (calls.append((n, a)), key.write_text("")),
    )
    monkeypatch.setattr(system_keys.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        system_keys,
        "_emit",
        lambda m, level=None, **kwargs: messages.append(m) if level is None else None,
    )
    assert system_keys.initialize_ssh_host_key(key) is True
    assert calls == [("sshd", "start"), ("sshd", "stop")]
    assert messages[-1] == "SSH host keys generated."


def test_rdp_enables_the_service_and_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enabling starts the service and adds the inbound rule."""
    calls: list[object] = []
    monkeypatch.setattr(
        system_keys, "_service", lambda n, a, **kwargs: calls.append((n, a))
    )
    monkeypatch.setattr(
        system_keys, "_firewall", lambda v, n, **kwargs: calls.append((v, n))
    )
    assert system_keys.windows_rdp() is True
    assert calls == [("TermService", "start"), ("add", system_keys._RDP_RULE)]


def test_rdp_disables_the_service_and_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disabling removes the rule and stops the service."""
    calls: list[object] = []
    monkeypatch.setattr(
        system_keys, "_service", lambda n, a, **kwargs: calls.append((n, a))
    )
    monkeypatch.setattr(
        system_keys, "_firewall", lambda v, n, **kwargs: calls.append((v, n))
    )
    assert system_keys.windows_rdp(enabled=False) is False
    assert calls == [("delete", system_keys._RDP_RULE), ("TermService", "stop")]
