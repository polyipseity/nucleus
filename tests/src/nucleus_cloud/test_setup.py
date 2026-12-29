"""``cloud setup``: remotes, credentials, display names, and the re-apply."""

import json
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process, stream, sudo
from nucleus_cloud import cli, setup

from .conftest import _REAL_RUN, Runner, set_registry

"""Public API of this test module (empty)."""
__all__ = ()

"""Every remote name ``setup`` guarantees."""
_ALL_REMOTES = "GoogleDrive:\niCloud:\nOneDrive:\n"


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("cloud", arguments, frozenset(), {}))


def _mounts() -> dict[str, object]:
    """Return a registry whose enabled mounts are iCloud and GoogleDrive."""
    return {
        "primaryUser": "tester",
        "tester": {
            "cloudDrives": {
                "mounts": [
                    {
                        "id": "iCloud",
                        "localPath": "clouds/iCloud",
                        "remoteName": "iCloud",
                        "provider": "iCloud",
                    },
                    {
                        "id": "GoogleDrive",
                        "localPath": "clouds/GoogleDrive",
                        "remoteName": "GoogleDrive",
                    },
                ],
                "replicas": [],
            }
        },
    }


def test_setup_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The subcommand parser shows the shared usage text and stops."""
    assert _run("setup", "--help") == 0
    assert capsys.readouterr().out.startswith("usage: nucleus cloud ")


def test_setup_rejects_an_unknown_argument(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """An unknown token aborts before any remote is touched."""
    assert _run("setup", "--force") == 2
    assert capsys.readouterr().err.startswith(
        "cloud: error: unknown option '--force'\n"
    )


def test_setup_reports_a_missing_rclone(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    host: None,
) -> None:
    """rclone is the whole point of the subcommand, so its absence is an error."""
    monkeypatch.setattr("nucleus_cloud.setup.shutil.which", lambda _name: None)
    assert _run("setup") == 1
    assert (
        "cloud: error: rclone not found on PATH. "
        "Run apply/bootstrap first, then retry.\n" in capsys.readouterr().err
    )


def test_setup_creates_a_missing_remote(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A missing remote is created with the provider options the registry asks for."""
    runner.queue(
        ("rclone", "listremotes"),
        [(0, "GoogleDrive:\nOneDrive:\n", ""), (0, _ALL_REMOTES, "")],
    )
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "create"), out="")
    runner.rule(("rclone", "config", "update"), out="")
    assert _run("setup") == 0
    assert runner.ran(
        "rclone",
        "config",
        "create",
        "iCloud",
        "iclouddrive",
        "service",
        "drive",
        "--all",
    )
    captured = capsys.readouterr()
    assert "cloud: missing rclone remotes: iCloud\n" in captured.out
    assert (
        "cloud: setting up remote 'iCloud' (provider: iclouddrive)...\n" in captured.out
    )
    assert "cloud: setup complete\n" in captured.out


def test_setup_creates_nothing_when_every_remote_is_present(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A complete remote set is only validated."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "update"), out="")
    assert _run("setup", "--no-apply") == 0
    captured = capsys.readouterr()
    assert "cloud: required remotes are configured.\n" in captured.out
    assert "cloud: all credentials valid.\n" in captured.out
    assert "cloud: setup complete\n" in captured.out
    assert not runner.ran("rclone", "config", "create")
    assert not runner.ran("nix")


def test_setup_recreates_a_remote_whose_listing_fails(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A stale token is deleted and the remote is recreated, then revalidated."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.queue(("rclone", "lsd", "iCloud:"), [(1, "", ""), (0, "", "")])
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "create"), out="")
    assert _run("setup", "--no-apply") == 0
    assert runner.ran("rclone", "config", "delete", "iCloud")
    assert runner.ran("rclone", "config", "create", "iCloud", "iclouddrive")
    captured = capsys.readouterr()
    assert (
        "cloud: warning: ✗ iCloud credentials stale or unreachable; will recreate...\n"
        in captured.err
    )
    assert "cloud: deleting and recreating remote 'iCloud'...\n" in captured.out


def test_setup_fails_when_a_recreated_remote_stays_invalid(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A credential that still fails after recreation is a hard error."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.queue(("rclone", "lsd", "iCloud:"), [(1, "", "")])
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "create"), out="")
    assert _run("setup", "--no-apply") == 1
    captured = capsys.readouterr()
    assert (
        "cloud: warning: ✗ iCloud credentials still invalid after recreation\n"
        in captured.err
    )
    assert (
        "cloud: error: credential validation failed after recreation; "
        "recheck in 'rclone config'.\n" in captured.err
    )


def test_setup_warns_when_a_remote_cannot_be_deleted(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A delete that fails is reported and the recreation still runs."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.queue(("rclone", "lsd", "iCloud:"), [(1, "", ""), (0, "", "")])
    runner.rule(("rclone", "config", "delete"), code=1)
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "create"), out="")
    assert _run("setup", "--no-apply") == 0
    assert (
        "cloud: warning: could not delete 'iCloud' config entry; continuing.\n"
        in capsys.readouterr().err
    )


def test_setup_enables_acknowledge_abuse_when_it_is_off(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """GoogleDrive needs the acknowledgement before it serves an abuse-flagged file."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "update"), out="")
    assert _run("setup", "--no-apply") == 0
    assert runner.ran(
        "rclone", "config", "update", "GoogleDrive", "acknowledge_abuse", "true"
    )
    assert (
        "cloud: enabled acknowledge_abuse on GoogleDrive\n" in capsys.readouterr().out
    )


def test_setup_skips_acknowledge_abuse_when_it_is_on(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """An already-acknowledged remote is not updated again."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out='{"GoogleDrive": {"acknowledge_abuse": true}}',
    )
    runner.rule(("rclone", "config", "update"), out="")
    assert _run("setup", "--no-apply") == 0
    capsys.readouterr()
    assert not runner.ran(
        "rclone", "config", "update", "GoogleDrive", "acknowledge_abuse"
    )


def test_setup_syncs_display_names_into_descriptions(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """The registry's display name becomes the remote's rclone description."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out=(
            '{"GoogleDrive": {"acknowledge_abuse": true}, '
            '"iCloud": {"description": "iCloud Drive"}}'
        ),
    )
    runner.rule(("rclone", "config", "update"), out="")
    assert _run("setup", "--no-apply") == 0
    captured = capsys.readouterr()
    assert (
        "cloud: syncing display names from user registry to rclone config...\n"
        in captured.out
    )
    assert "cloud: updated GoogleDrive description to 'Google Drive'\n" in captured.out
    assert not runner.ran("rclone", "config", "update", "iCloud", "description")


def test_setup_warns_when_a_description_cannot_be_updated(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A failed description update does not stop the mount restart."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out='{"GoogleDrive": {"acknowledge_abuse": true}}',
    )
    runner.rule(("rclone", "config", "update"), code=1)
    assert _run("setup", "--no-apply") == 0
    assert (
        "cloud: warning: failed to update GoogleDrive description; "
        "continuing with mount restart.\n" in capsys.readouterr().err
    )


def test_setup_restarts_the_managed_mounts_and_skips_icloud(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every enabled mount is kickstarted except the iCloud one."""
    monkeypatch.setattr("nucleus_cloud.setup.sys.platform", "darwin")
    set_registry(repo, _mounts())
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out='{"GoogleDrive": {"acknowledge_abuse": true}}',
    )
    runner.rule(("rclone", "config", "update"), out="")
    runner.rule(("launchctl", "print"), out="state = running\n")
    runner.rule(("launchctl", "kickstart"), out="")
    assert _run("setup", "--no-apply") == 0
    captured = capsys.readouterr()
    assert "cloud: restarting managed macOS cloud mount services...\n" in captured.out
    assert (
        "cloud: skipping launchctl restart for iCloud mount (iCloud); "
        "restart via nucleus apply if needed.\n" in captured.out
    )
    assert "cloud: restarted local.cloud-mount.GoogleDrive (GoogleDrive)\n" in (
        captured.out
    )
    assert "cloud: restarted local.cloud-mount.iCloud" not in captured.out


def test_setup_restarts_a_linux_unit_through_systemctl(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """On Linux the unit name carries the mount id and keeps its suffix."""
    set_registry(repo, _mounts())
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out='{"GoogleDrive": {"acknowledge_abuse": true}}',
    )
    runner.rule(("rclone", "config", "update"), out="")
    runner.rule(("systemctl", "--user", "is-active"), out="")
    runner.rule(("systemctl", "--user", "restart"), out="")
    monkeypatch.setattr("nucleus_cloud.setup.sys.platform", "linux")
    assert _run("setup", "--no-apply") == 0
    captured = capsys.readouterr()
    assert "cloud: restarting managed Linux cloud mount services...\n" in captured.out
    assert runner.ran(
        "systemctl", "--user", "restart", "cloud-mount-GoogleDrive.service"
    )
    assert "cloud: restarted cloud-mount-GoogleDrive.service (GoogleDrive)\n" in (
        captured.out
    )


def test_setup_warns_about_a_missing_mount_service(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A job launchd does not carry is a hint to run apply, not a failure."""
    monkeypatch.setattr("nucleus_cloud.setup.sys.platform", "darwin")
    set_registry(repo, _mounts())
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out='{"GoogleDrive": {"acknowledge_abuse": true}}',
    )
    runner.rule(("rclone", "config", "update"), out="")
    runner.rule(("launchctl", "print"), code=1)
    assert _run("setup", "--no-apply") == 0
    assert (
        "cloud: warning: mount service local.cloud-mount.GoogleDrive (GoogleDrive) "
        "is not loaded; run nucleus apply to create/load it.\n"
        in capsys.readouterr().err
    )


def test_setup_runs_nucleus_apply_only_when_asked(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--apply`` runs the flake app from the checkout; ``--no-apply`` does not."""
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out='{"GoogleDrive": {"acknowledge_abuse": true}}',
    )
    runner.rule(("rclone", "config", "update"), out="")
    runner.rule(("launchctl", "print"), out="state = running\n")
    runner.rule(("nix",), out="applied\n")
    assert _run("setup", "--apply") == 0
    assert runner.ran(
        "nix",
        "--option",
        "warn-dirty",
        "false",
        "run",
        f"{repo}/src#nucleus",
        "--",
        "apply",
    )
    captured = capsys.readouterr()
    assert "cloud: converging cloud mount services...\n" in captured.out
    assert "cloud: running" not in captured.out
    assert "cloud: running" not in captured.err
    assert "cloud: setup complete\n" in captured.out
    env = runner.environment("nix")
    assert env is not None
    assert env.get(sudo.NONINTERACTIVE_ENV) == "1"


def test_setup_returns_the_apply_exit_status(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A failing apply keeps its own status and skips the completion line."""
    runner.rule(("rclone", "listremotes"), out=_ALL_REMOTES)
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(
        ("rclone", "config", "dump"),
        out='{"GoogleDrive": {"acknowledge_abuse": true}}',
    )
    runner.rule(("rclone", "config", "update"), out="")
    runner.rule(("launchctl", "print"), out="state = running\n")
    runner.rule(("nix",), code=3, err="nix: broken\n")
    assert _run("setup", "--apply") == 3
    captured = capsys.readouterr()
    assert "cloud: setup complete\n" not in captured.out


def test_setup_reads_the_registry_icloud_service(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """A non-default ``iCloudService`` reaches ``rclone config create``."""
    set_registry(
        repo,
        {
            "primaryUser": "tester",
            "tester": {
                "cloudDrives": {
                    "mounts": [
                        {
                            "id": "iCloud",
                            "localPath": "clouds/iCloud",
                            "remoteName": "iCloud",
                            "provider": "iCloud",
                            "iCloudService": "documents",
                        }
                    ],
                    "replicas": [],
                }
            },
        },
    )
    runner.queue(
        ("rclone", "listremotes"),
        [(0, "GoogleDrive:\nOneDrive:\n", ""), (0, _ALL_REMOTES, "")],
    )
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "create"), out="")
    runner.rule(("rclone", "config", "update"), out="")
    assert _run("setup", "--no-apply") == 0
    assert runner.ran(
        "rclone",
        "config",
        "create",
        "iCloud",
        "iclouddrive",
        "service",
        "documents",
        "--all",
    )
    capsys.readouterr()


def test_setup_warns_when_two_icloud_services_disagree(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """An ambiguous service falls back to ``drive`` with a warning."""
    set_registry(
        repo,
        {
            "primaryUser": "tester",
            "tester": {
                "cloudDrives": {
                    "mounts": [
                        {
                            "id": "One",
                            "localPath": "clouds/One",
                            "remoteName": "iCloud",
                            "provider": "iCloud",
                            "iCloudService": "documents",
                        }
                    ],
                    "replicas": [
                        {
                            "id": "Two",
                            "enable": True,
                            "localPath": "clouds/Two",
                            "provider": "iCloud",
                            "remoteName": "iCloud",
                            "iCloudService": "drive",
                        }
                    ],
                }
            },
        },
    )
    runner.queue(
        ("rclone", "listremotes"),
        [(0, "GoogleDrive:\nOneDrive:\n", ""), (0, _ALL_REMOTES, "")],
    )
    runner.rule(("rclone", "lsd"), out="")
    runner.rule(("rclone", "config", "dump"), out='{"GoogleDrive": {}}')
    runner.rule(("rclone", "config", "create"), out="")
    runner.rule(("rclone", "config", "update"), out="")
    assert _run("setup", "--no-apply") == 0
    captured = capsys.readouterr()
    assert (
        "cloud: warning: multiple iCloud services are configured for remote "
        "'iCloud'; defaulting remote setup to 'drive' and letting mount commands "
        "override per entry.\n" in captured.err
    )
    assert runner.ran(
        "rclone", "config", "create", "iCloud", "iclouddrive", "service", "drive"
    )


def test_setup_reports_an_unreadable_remote_list(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    binaries: None,
    runner: Runner,
) -> None:
    """An rclone that cannot list remotes is reported, not read as none."""
    runner.rule(("rclone", "listremotes"), code=1)
    assert _run("setup") == 1
    assert (
        "cloud: error: failed to read rclone remotes. "
        "Run 'rclone config' manually and retry.\n" in capsys.readouterr().err
    )


def test_cloud_setup_streams_long_wait(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Setup streams the apply child and keeps the config dump hidden."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    secret = "secret-passphrase"
    script = (
        "import pathlib, sys, time\n"
        'print("cloud-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("cloud-error", file=sys.stderr, flush=True)\n'
        "raise SystemExit(9)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = _REAL_RUN

    def fake_run(command, **options):
        """Run the apply child and answer the hidden config dump."""
        observed.append((tuple(command), dict(options)))
        if command[0] == "rclone":
            return process.Completed(
                argv=tuple(command),
                returncode=0,
                stdout=json.dumps({"GoogleDrive": {"pass": secret}}),
                stderr="",
            )
        return real_run(
            (sys.executable, "-c", script),
            display=options["display"],
            label=options["label"],
            check=False,
        )

    monkeypatch.setattr(setup.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    errors: list[BaseException] = []
    result: list[int] = []

    def apply() -> None:
        """Run the setup apply child and record its status."""
        try:
            result.append(setup._apply(tmp_path))
        except BaseException as error:  # noqa: BLE001 -- asserted below
            errors.append(error)

    thread = threading.Thread(target=apply)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "cloud-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "cloud-marker" in output
        assert "cloud: converging cloud mount services...\n" in output
        assert error == ""
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert errors == []
    assert result == [9]
    assert "cloud: cloud-marker" in output
    assert "cloud: cloud-error" in error
    assert "cloud: running" not in output
    assert "cloud: running" not in error
    dump = setup._config_dump(None)
    assert dump == {"GoogleDrive": {"pass": secret}}
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "cloud"
    assert observed[0][1]["stdio"] is stream.Stdio.INHERIT
    assert observed[1][1]["display"] is stream.Display.HIDDEN
    assert observed[1][1]["reason"] is stream.HiddenReason.SECRET
    assert secret not in output
    assert secret not in error
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error


def test_cloud_setup_inherited_child_writes_to_the_console(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """An inherited-stdio child is exercised with a real child and capfd."""
    script = (
        "import sys; sys.stdout.reconfigure(newline='\\n'); "
        "sys.stderr.reconfigure(newline='\\n'); "
        "sys.stdout.write('inherited-out\\n'); "
        "sys.stderr.write('inherited-err\\n')"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = _REAL_RUN

    def fake_run(command, **options):
        """Run the real child with the inherited stdio setup selected."""
        observed.append((tuple(command), dict(options)))
        if command[0] == "rclone":
            return process.Completed(
                argv=tuple(command),
                returncode=0,
                stdout=json.dumps({"GoogleDrive": {"pass": "secret-passphrase"}}),
                stderr="",
            )
        return real_run(
            (sys.executable, "-c", script),
            display=options["display"],
            label=options["label"],
            stdio=options["stdio"],
            check=options["check"],
        )

    monkeypatch.setattr(setup.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")

    assert setup._apply(tmp_path) == 0

    captured = capfd.readouterr()
    assert "inherited-out\n" in captured.out
    assert "inherited-err\n" in captured.err
    assert observed[0][1]["stdio"] is stream.Stdio.INHERIT
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "cloud"


def test_setup_restart_streams_are_labelled_and_sent_to_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Restart probes and actions keep output on stderr under the cloud label."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record each restart call and report it succeeded."""
        seen.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(setup.stream, "run", run)
    monkeypatch.setattr(setup.context, "uid", lambda: 501)
    monkeypatch.setattr(setup.sys, "platform", "darwin")
    setup._restart_launchd((("GoogleDrive", "GoogleDrive"),))
    assert [argv for argv, _options in seen] == [
        ("launchctl", "print", "gui/501/local.cloud-mount.GoogleDrive"),
        ("launchctl", "print", "gui/501/local.cloud-mount.GoogleDrive"),
        ("launchctl", "kickstart", "-k", "gui/501/local.cloud-mount.GoogleDrive"),
    ]
    monkeypatch.setattr(setup.sys, "platform", "linux")
    monkeypatch.setattr(setup.shutil, "which", lambda name: f"/usr/bin/{name}")
    setup._restart_systemd((("GoogleDrive", "GoogleDrive"),))
    assert [argv for argv, _options in seen[3:]] == [
        (
            "systemctl",
            "--user",
            "is-active",
            "--quiet",
            "cloud-mount-GoogleDrive.service",
        ),
        (
            "systemctl",
            "--user",
            "is-enabled",
            "--quiet",
            "cloud-mount-GoogleDrive.service",
        ),
        ("systemctl", "--user", "restart", "cloud-mount-GoogleDrive.service"),
    ]
    for argv, options in seen:
        assert options["display"] is stream.Display.LIVE, argv
        assert options["label"] == "cloud", argv
        assert options["check"] is False, argv
        assert options["out"] is sys.stderr, argv
        assert options["err"] is sys.stderr, argv
        env = options["env"]
        assert isinstance(env, Mapping), argv
        assert env[sudo.NONINTERACTIVE_ENV] == "1", argv
