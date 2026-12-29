"""Tests for the pre-flight guards and the terminal-context activations."""

import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream, sudo
from nucleus.core.command import command_argv
from nucleus_apply import env, preflight, terminal
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(status: int = 0) -> process.Completed:
    """Return a captured result with the given status."""
    return process.Completed(argv=(), returncode=status, stdout="", stderr="")


def _assert_strict_env(options: Mapping[str, object]) -> None:
    """Assert the child carries the noninteractive environment marker."""
    env = options["env"]
    assert isinstance(env, Mapping)
    assert env[sudo.NONINTERACTIVE_ENV] == "1"


def test_root_refusal_reports_the_apply_error_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Running as root writes the standard apply error line and ends with status 1."""
    monkeypatch.setattr(preflight.env, "is_root", lambda **kwargs: True)
    with pytest.raises(ApplyError) as raised:
        preflight.ensure_not_root()
    assert raised.value.code == 1
    assert raised.value.reported is True
    assert capsys.readouterr().err == (
        "apply: error: this command must not be run as root. Run as a regular user "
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


def _host_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, exists: bool) -> Path:
    """Point the pre-flight at a per-run host key path and set its presence."""
    host_key = tmp_path / "ssh_host_ed25519_key"
    if exists:
        host_key.write_text("key", encoding="utf-8")
    monkeypatch.setattr(preflight, "_HOST_KEY", host_key)
    return host_key


def test_install_host_keys_generates_then_registers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Key generation and age registration run in that order."""
    host_key = _host_key(tmp_path, monkeypatch, exists=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    seen: list[tuple[str, ...]] = []

    def generate(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the spawn and plant the key the generation would create."""
        _assert_strict_env(options)
        seen.append(argv)
        host_key.write_text("key", encoding="utf-8")
        return _completed()

    monkeypatch.setattr(preflight.stream, "run", generate)
    registered: list[Path] = []
    monkeypatch.setattr(
        preflight.sops,
        "register_machine_age_key",
        lambda root, **kwargs: registered.append(root),
    )
    preflight.install_host_keys(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert seen == [
        (*sudo.SUDO_PREFIX, "env", "PATH=/usr/bin:/bin", "ssh-keygen", "-A")
    ]
    assert registered == [tmp_path]
    assert "SSH host keys generated successfully." in capsys.readouterr().out


def test_an_existing_host_key_is_not_regenerated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host that already carries the key spawns nothing and still registers."""
    _host_key(tmp_path, monkeypatch, exists=True)
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        preflight.stream,
        "run",
        lambda argv, **options: seen.append(argv) or _completed(),
    )
    registered: list[Path] = []
    monkeypatch.setattr(
        preflight.sops,
        "register_machine_age_key",
        lambda root, **kwargs: registered.append(root),
    )
    preflight.install_host_keys(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert seen == []
    assert registered == [tmp_path]


def test_install_host_keys_reports_a_registration_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused registration ends the run with the sops label and status 1."""
    _host_key(tmp_path, monkeypatch, exists=True)

    def refuse(root: Path, **kwargs: object) -> None:
        """Stand in for the registration and refuse it."""
        del root, kwargs
        raise preflight.sops.RecipientError("ssh-to-age failed")

    monkeypatch.setattr(preflight.sops, "register_machine_age_key", refuse)
    with pytest.raises(ApplyError) as raised:
        preflight.install_host_keys(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert raised.value.code == 1
    assert capsys.readouterr().err == "sops: error: ssh-to-age failed\n"


def test_a_failed_generation_ends_the_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A refused ssh-keygen ends the run before the age registration."""
    _host_key(tmp_path, monkeypatch, exists=False)
    monkeypatch.setattr(preflight.stream, "run", lambda argv, **options: _completed(4))
    registered: list[Path] = []
    monkeypatch.setattr(
        preflight.sops,
        "register_machine_age_key",
        lambda root, **kwargs: registered.append(root),
    )
    with pytest.raises(ApplyError) as raised:
        preflight.install_host_keys(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert raised.value.code == 1
    assert registered == []
    assert "SSH: error: ssh-keygen -A failed" in capsys.readouterr().err


def test_a_generation_that_leaves_no_key_ends_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A zero-status generation that creates nothing is still a failure."""
    _host_key(tmp_path, monkeypatch, exists=False)
    monkeypatch.setattr(preflight.stream, "run", lambda argv, **options: _completed())
    with pytest.raises(ApplyError) as raised:
        preflight.install_host_keys(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert raised.value.code == 1
    assert "SSH: error: ssh-keygen -A completed but" in capsys.readouterr().err


def test_linux_builder_is_started_only_when_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A loaded builder is left alone and reported as not started here."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        preflight.stream,
        "run",
        lambda argv, **options: seen.append(argv) or _completed(),
    )
    assert preflight.linux_builder(tmp_path) is False
    assert seen == [command_argv(tmp_path / "src", "svc", "status", "linux-builder")]


def test_linux_builder_start_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A builder this call started is reported so the caller can stop it."""
    seen: list[tuple[str, ...]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the argv and answer with the scripted status."""
        seen.append(argv)
        return _completed(0 if argv[-2] == "start" else 1)

    monkeypatch.setattr(preflight.stream, "run", fake)
    assert preflight.linux_builder(tmp_path) is True
    assert seen[0] == command_argv(tmp_path / "src", "svc", "status", "linux-builder")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the phase feeds each line to bash, which this host does not have",
)
def test_terminal_activations_run_each_line_and_remove_the_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each pending command runs once, and the manifest is removed afterwards.

    WHY the portable line: the phase feeds each line to ``bash``, so the marker
    is written by a shell builtin through a path with forward slashes, which is
    the one spelling ``bash`` resolves on every host.
    """
    manifest = tmp_path / "terminal-activations.list"
    marker = tmp_path / "ran"
    manifest.write_text(
        f"# comment\nprintf ran > {marker.as_posix()}\nfalse\n", encoding="utf-8"
    )
    terminal.run(tmp_path)
    assert marker.is_file()
    assert not manifest.exists()
    out = capsys.readouterr()
    assert "terminal-activations: 2 terminal-context activation(s)\n" in out.out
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


def test_preflight_host_key_generation_streams_and_fails_loudly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Key generation streams live under the ssh label and a failure stays a hard error."""
    _host_key(tmp_path, monkeypatch, exists=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fail(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the generation options and answer a failure."""
        seen.append((argv, options))
        return _completed(1)

    monkeypatch.setattr(preflight.stream, "run", fail)
    with pytest.raises(ApplyError) as raised:
        preflight.install_host_keys(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert raised.value.code == 1
    argv, options = seen[0]
    assert argv == (
        *sudo.SUDO_PREFIX,
        "env",
        "PATH=/usr/bin:/bin",
        "ssh-keygen",
        "-A",
    )
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "SSH"
    assert options["check"] is False
    _assert_strict_env(options)
    assert "SSH: error: ssh-keygen -A failed" in capsys.readouterr().err


def test_preflight_linux_builder_streams_start_and_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The builder probes, start, and stop all stream live under one label."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the call and script an idle builder that starts successfully."""
        calls.append((argv, options))
        return _completed(0 if argv[-2] == "start" else 1)

    monkeypatch.setattr(preflight.stream, "run", fake)
    assert preflight.linux_builder(tmp_path) is True
    preflight.stop_linux_builder(tmp_path)
    assert [argv for argv, _ in calls] == [
        command_argv(tmp_path / "src", "svc", "status", "linux-builder"),
        command_argv(tmp_path / "src", "svc", "start", "linux-builder"),
        command_argv(tmp_path / "src", "svc", "stop", "linux-builder"),
    ]
    for _, options in calls:
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "linux-builder"
        assert options["check"] is False
        _assert_strict_env(options)


def test_login_name_matches_id_un() -> None:
    """The recorded user is what ``id -un`` reports."""
    completed = stream.run(
        ("id", "-un"),
        display=stream.Display.HIDDEN,
        label="test",
        reason=stream.HiddenReason.BACKGROUND,
        check=True,
    )
    assert env.login_name() == completed.stdout.strip()
