"""Tests for the pre-flight guards and the terminal-context activations."""

import sys
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.command import command_argv
from nucleus_apply import env, preflight, terminal
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(status: int = 0) -> process.Completed:
    """Return a captured result with the given status."""
    return process.Completed(argv=(), returncode=status, stdout="", stderr="")


def test_root_refusal_reports_the_shell_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Running as root writes the shell's unprefixed line and ends with status 1."""
    monkeypatch.setattr(preflight.env, "is_root", lambda: True)
    with pytest.raises(ApplyError) as raised:
        preflight.ensure_not_root()
    assert raised.value.code == 1
    assert capsys.readouterr().err == (
        "error: this script must not be run as root. Run as a regular user "
        "(sudo is used internally when needed).\n"
    )


def test_the_live_checkout_is_not_re_execed_from_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running the checkout's own package does not spawn a second interpreter."""
    live = tmp_path / "src" / "nucleus_apply" / "__init__.py"
    live.parent.mkdir(parents=True)
    live.write_text("", encoding="utf-8")
    called: list[tuple[object, ...]] = []
    monkeypatch.setattr(preflight.os, "execv", lambda *a: called.append(a))
    monkeypatch.setattr(preflight, "__file__", str(live.parent / "preflight.py"))
    preflight.ensure_live_checkout(tmp_path, ())
    assert called == []


def _foreign_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[list[str]]:
    """Plant a checkout marker beside a foreign running package and capture execv."""
    live = tmp_path / "src" / "nucleus_apply" / "__init__.py"
    live.parent.mkdir(parents=True)
    live.write_text("", encoding="utf-8")
    elsewhere = tmp_path / "store" / "nucleus_apply"
    elsewhere.mkdir(parents=True)
    (elsewhere / "__init__.py").write_text("", encoding="utf-8")
    (elsewhere / "preflight.py").write_text("", encoding="utf-8")
    called: list[list[str]] = []
    monkeypatch.setattr(preflight.os, "execv", lambda path, argv: called.append(argv))
    monkeypatch.setattr(preflight, "__file__", str(elsewhere / "preflight.py"))
    return called


def test_a_foreign_package_re_execs_from_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store snapshot hands the command to the checkout's package."""
    called = _foreign_package(tmp_path, monkeypatch)
    preflight.ensure_live_checkout(tmp_path, ("status", "--json"))
    assert len(called) == 1
    arguments = called[0]
    assert arguments[0] == sys.executable
    assert arguments[3] == str(tmp_path)
    assert arguments[4:] == ["status", "--json"]


def test_a_leading_flag_survives_the_re_exec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first argument is replayed even when it is a flag and not a subcommand."""
    called = _foreign_package(tmp_path, monkeypatch)
    monkeypatch.setattr(preflight.sys, "argv", ["nucleus", "apply", "--help"])
    preflight.ensure_live_checkout(tmp_path, ("--no-health-check",))
    assert called[0][4:] == ["--no-health-check"]


def test_the_re_exec_does_not_slice_the_process_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shim-shaped ``sys.argv`` cannot shift the arguments it replays."""
    called = _foreign_package(tmp_path, monkeypatch)
    monkeypatch.setattr(
        preflight.sys, "argv", ["-c", "/repo/src", "--vm-setup", "--help"]
    )
    preflight.ensure_live_checkout(tmp_path, ("--vm-setup",))
    assert called[0][4:] == ["--vm-setup"]


def test_a_missing_checkout_package_keeps_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkout without the package is left to run what is installed."""
    called: list[tuple[object, ...]] = []
    monkeypatch.setattr(preflight.os, "execv", lambda *a: called.append(a))
    preflight.ensure_live_checkout(tmp_path, ())
    assert called == []


def test_install_host_keys_runs_the_generation_then_the_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Key generation and age registration run in that order."""
    secrets = tmp_path / "src" / "scripts" / "secrets"
    secrets.mkdir(parents=True)
    script = secrets / "generate-ssh-host-key.sh"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        preflight.process,
        "run",
        lambda argv, **options: seen.append(argv) or _completed(),
    )
    registered: list[Path] = []
    monkeypatch.setattr(
        preflight.sops,
        "register_machine_age_key",
        lambda root: registered.append(root),
    )
    preflight.install_host_keys(tmp_path)
    assert seen == [(str(script),)]
    assert registered == [tmp_path]


def test_install_host_keys_still_registers_without_the_generation_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkout without the generation script still registers the age key."""
    monkeypatch.setattr(preflight.process, "run", lambda argv, **options: _completed())
    registered: list[Path] = []
    monkeypatch.setattr(
        preflight.sops,
        "register_machine_age_key",
        lambda root: registered.append(root),
    )
    preflight.install_host_keys(tmp_path)
    assert registered == [tmp_path]


def test_install_host_keys_reports_a_registration_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused registration ends the run with the sops label and status 1."""

    def refuse(root: Path) -> None:
        """Stand in for the registration and refuse it."""
        del root
        raise preflight.sops.RecipientError("ssh-to-age failed")

    monkeypatch.setattr(preflight.sops, "register_machine_age_key", refuse)
    with pytest.raises(ApplyError) as raised:
        preflight.install_host_keys(tmp_path)
    assert raised.value.code == 1
    assert capsys.readouterr().err == "sops: error: ssh-to-age failed\n"


def test_install_host_keys_propagates_the_child_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed registration ends the run with the child's status."""
    secrets = tmp_path / "src" / "scripts" / "secrets"
    secrets.mkdir(parents=True)
    script = secrets / "generate-ssh-host-key.sh"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    monkeypatch.setattr(preflight.process, "run", lambda argv, **options: _completed(4))
    with pytest.raises(ApplyError) as raised:
        preflight.install_host_keys(tmp_path)
    assert raised.value.code == 4


def _svc(tmp_path: Path, status: int) -> Path:
    """Create a stub ``scripts/svc.sh`` that records its arguments and exits ``status``."""
    script = tmp_path / "scripts" / "svc.sh"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(f"#!/bin/sh\nexit {status}\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_linux_builder_is_started_only_when_idle(tmp_path: Path) -> None:
    """A loaded builder is left alone and reported as not started here."""
    _svc(tmp_path, 0)
    assert preflight.linux_builder(tmp_path) is False


def test_linux_builder_start_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A builder this call started is reported so the caller can stop it."""
    seen: list[tuple[str, ...]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the argv and answer with the scripted status."""
        seen.append(argv)
        return _completed(0 if argv[-2] == "start" else 1)

    monkeypatch.setattr(preflight.process, "run", fake)
    assert preflight.linux_builder(tmp_path) is True
    assert seen[0] == command_argv(tmp_path / "src", "svc", "status", "linux-builder")


def test_terminal_activations_run_each_line_and_remove_the_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each pending command runs once, and the manifest is removed afterwards."""
    manifest = tmp_path / "terminal-activations.list"
    marker = tmp_path / "ran"
    manifest.write_text(f"# comment\ntouch {marker}\nfalse\n", encoding="utf-8")
    terminal.run(tmp_path)
    assert marker.is_file()
    assert not manifest.exists()
    out = capsys.readouterr()
    assert "running 2 terminal-context activation(s)" in out.out
    assert "command exited with error (continuing)" in out.err


def test_a_comment_only_manifest_is_removed_without_running(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A manifest with no commands is deleted quietly."""
    manifest = tmp_path / "terminal-activations.list"
    manifest.write_text("# nothing today\n", encoding="utf-8")
    terminal.run(tmp_path)
    assert not manifest.exists()
    assert capsys.readouterr().out == ""


def test_an_absent_manifest_is_ignored(tmp_path: Path) -> None:
    """A host with no pending activations runs nothing."""
    terminal.run(tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == []


def test_login_name_matches_the_shell_helper() -> None:
    """The recorded user is what ``id -un`` reports."""
    assert env.login_name() == process.run(("id", "-un"), check=True).stdout.strip()
