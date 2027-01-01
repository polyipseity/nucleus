"""Tests for the pre-rebuild phases: health check, pre-build, pins, and repo root."""

import io
import os
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream, sudo
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress
from nucleus_apply import env, nix, rebuild, stages
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(
    status: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr=stderr)


class _Calls:
    """Records the arguments each stubbed Nix invocation received."""

    def __init__(self, statuses: list[int] | None = None) -> None:
        """Hold the statuses to hand out, in call order."""
        self.entries: list[tuple[tuple[str, ...], dict[str, object]]] = []
        self.statuses = [0] if statuses is None else list(statuses)

    def __call__(
        self, root: Path, arguments: tuple[str, ...], **options: object
    ) -> process.Completed:
        """Record one call and return the next completed child."""
        self.entries.append((arguments, {"root": root, **options}))
        status = self.statuses.pop(0) if self.statuses else 0
        return process.Completed(
            argv=("nix", *arguments), returncode=status, stdout="", stderr=""
        )


def test_health_check_forwards_the_default_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default pre-flight is ``nix run <root>/src#nucleus -- apply health-check``."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.run_health_check(
        tmp_path,
        enabled=True,
        store_audit=False,
        min_free_bytes="",
        prefix=sudo.SUDO_PREFIX,
    )
    arguments, _ = calls.entries[0]
    assert arguments == (
        "run",
        f"{tmp_path}/src#nucleus",
        "--",
        "apply",
        "health-check",
    )


def test_health_check_appends_the_requested_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audit and the free-space floor are forwarded in the declared order."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.run_health_check(
        tmp_path,
        enabled=True,
        store_audit=True,
        min_free_bytes="1234",
        prefix=sudo.SUDO_PREFIX,
    )
    arguments, _ = calls.entries[0]
    assert arguments[-3:] == ("--store-audit", "--min-free-bytes", "1234")


def test_health_check_passes_the_session_prefix_without_a_forwarded_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The nested health check receives the session prefix and no forwarded flag."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.run_health_check(
        tmp_path,
        enabled=True,
        store_audit=True,
        min_free_bytes="",
        prefix=("priv", "-n"),
    )
    arguments, options = calls.entries[0]
    assert "--sudo-prefix" not in arguments
    assert options["prefix"] == ("priv", "-n")


def test_health_check_can_be_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--no-health-check`` runs nothing at all."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.run_health_check(
        tmp_path,
        enabled=False,
        store_audit=True,
        min_free_bytes="1",
        prefix=sudo.SUDO_PREFIX,
    )
    assert calls.entries == []


def test_health_check_before_pin_evaluates_explicit_checkout_flake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-pin health check resolves the checkout flake from root, spaces included."""
    root = tmp_path / "checkout with spaces"
    monkeypatch.delenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", raising=False)
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record each child and answer the pin eval with a store path."""
        calls.append((tuple(argv), options))
        if tuple(argv[:2]) == ("nix", "eval"):
            return _completed(0, stdout="/nix/store/evaluated-nixpkgs\n")
        return _completed()

    monkeypatch.setattr(rebuild.stream, "run", fake)
    rebuild.run_health_check(
        root,
        enabled=True,
        store_audit=False,
        min_free_bytes="",
        prefix=sudo.SUDO_PREFIX,
    )
    eval_argv, eval_options = calls[0]
    assert eval_argv == (
        "nix",
        "eval",
        "--raw",
        "--impure",
        f"{root / 'src'}#flakeInputs.nixpkgs.outPath",
    )
    assert "cwd" not in eval_options
    eval_env = eval_options["env"]
    assert isinstance(eval_env, Mapping)
    assert eval_env[sudo.NONINTERACTIVE_ENV] == "1"
    assert calls[1][0] == (
        "nix",
        "--option",
        "warn-dirty",
        "false",
        "run",
        f"{root}/src#nucleus",
        "--",
        "apply",
        "health-check",
    )
    child_env = calls[1][1]["env"]
    assert isinstance(child_env, Mapping)
    assert child_env[sudo.NONINTERACTIVE_ENV] == "1"


@pytest.mark.parametrize(
    ("host", "as_root", "attribute"),
    (
        ("MacBook", False, "darwinConfigurations.MacBook.system"),
        ("NixOS", True, "nixosConfigurations.NixOS.system"),
    ),
)
def test_pre_build_uses_the_host_system_derivation(
    host: str,
    as_root: bool,
    attribute: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each system host pre-builds the closure activation will build."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    stage_progress = Progress(Identity("preflight", "preflight"), interval=60.0)
    rebuild.pre_build(
        tmp_path, host, "", prefix=sudo.SUDO_PREFIX, progress=stage_progress
    )
    arguments, options = calls.entries[0]
    assert arguments == ("build", "--no-link", f"{tmp_path}/src#{attribute}")
    assert options["as_root"] is as_root
    assert options["progress"] is stage_progress
    assert options["label"] == stages.PRE_BUILD.name
    assert "pre-building system derivation closure" in capsys.readouterr().out


def test_pre_build_uses_the_target_user_for_home_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-system host pre-builds the target user's activation package."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    stage_progress = Progress(Identity("preflight", "preflight"), interval=60.0)
    rebuild.pre_build(
        tmp_path, "Unknown", "guest", prefix=sudo.SUDO_PREFIX, progress=stage_progress
    )
    arguments, options = calls.entries[0]
    assert arguments[-1] == f"{tmp_path}/src#homeConfigurations.guest.activationPackage"
    assert options["progress"] is stage_progress
    assert "for guest" in capsys.readouterr().out


def test_pre_build_failure_propagates_command_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed pre-build raises the child's CommandFailed for the CLI summary."""
    calls = _Calls([1])
    monkeypatch.setattr(rebuild.nix, "run", calls)
    with pytest.raises(process.CommandFailed) as raised:
        rebuild.pre_build(tmp_path, "MacBook", "", prefix=sudo.SUDO_PREFIX)
    assert raised.value.completed.returncode == 1
    assert raised.value.completed.argv == ("nix", *calls.entries[0][0])


def test_flake_inputs_pin_exports_the_lock_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful pin exports the locked nixpkgs for the phases that follow."""
    profile = tmp_path / "flake-inputs"
    (profile / "nixpkgs").mkdir(parents=True)
    monkeypatch.setattr(rebuild, "_FLAKE_INPUTS_PROFILE", profile)
    monkeypatch.setattr(rebuild.nix, "run", _Calls())
    monkeypatch.delenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", raising=False)
    rebuild.pin_flake_inputs(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert os.environ["NUCLEUS_FLAKE_INPUTS_NIXPKGS"] == str(profile / "nixpkgs")


def test_flake_inputs_failure_warns_and_keeps_going(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed pin is a warning, because the inputs re-fetch next time."""
    monkeypatch.setattr(rebuild, "_FLAKE_INPUTS_PROFILE", tmp_path / "p")
    monkeypatch.setattr(rebuild.nix, "run", _Calls([1]))
    rebuild.pin_flake_inputs(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert "flake inputs: warning: flakeInputs build failed" in capsys.readouterr().err


def test_devshell_pin_refuses_an_unknown_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unsupported host skips the pin with a warning."""
    monkeypatch.setattr(rebuild.platform, "system", lambda: "FreeBSD")
    monkeypatch.setattr(rebuild.platform, "machine", lambda: "mips")
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.pin_devshell(tmp_path, prefix=sudo.SUDO_PREFIX)
    assert calls.entries == []
    assert "unsupported host 'FreeBSD-mips'" in capsys.readouterr().err


def test_rebuild_passes_the_store_lock_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The switch runs through the marker watch with the loaded bound."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "900")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "45")
    stage_progress = Progress(Identity("rebuild", "rebuild"), interval=60.0)
    rebuild.rebuild(
        tmp_path,
        as_root=True,
        app="darwin-rebuild",
        flake="MacBook",
        prefix=sudo.SUDO_PREFIX,
        progress=stage_progress,
    )
    arguments, options = calls.entries[0]
    assert arguments == (
        "run",
        f"{tmp_path}/src#darwin-rebuild",
        "--",
        "switch",
        "--flake",
        f"{tmp_path}/src#MacBook",
    )
    watch = options["watch"]
    assert isinstance(watch, stream.LockWatch)
    assert watch.start_marker == "waiting for the big garbage collector lock"
    assert watch.end_marker is None
    assert watch.deadline == 900
    assert watch.interval == 45
    assert watch.on_expire is nix.expired
    assert watch.on_end is not None
    assert options["progress"] is stage_progress
    assert options["label"] == stages.SWITCH.name


def test_the_rebuild_child_wears_the_stage_display_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The switch child carries its display name and the apply phase id."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.rebuild(
        tmp_path,
        as_root=True,
        app="darwin-rebuild",
        flake="MacBook",
        prefix=sudo.SUDO_PREFIX,
    )
    _, options = calls.entries[0]
    assert options["label"] == stages.SWITCH.name
    assert options["stage"] == stages.APPLY.id


def test_the_flake_inputs_pin_child_wears_the_display_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flake inputs pin child carries the spaced display name."""
    monkeypatch.setattr(rebuild, "_FLAKE_INPUTS_PROFILE", tmp_path / "p")
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.pin_flake_inputs(tmp_path, prefix=sudo.SUDO_PREFIX)
    _, options = calls.entries[0]
    assert options["label"] == stages.FLAKE_INPUTS.name == "flake inputs"


def test_no_marker_never_triggers_the_lock_watch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silent child keeps running past the bound when it never prints the marker."""
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "1")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")

    def fake_run(
        root: Path, arguments: tuple[str, ...], **options: object
    ) -> process.Completed:
        """Drive the real runner with the constructed watch and a silent child."""
        watch = options["watch"]
        assert isinstance(watch, stream.LockWatch)
        return stream.run(
            (sys.executable, "-c", "import time; time.sleep(1.3)"),
            display=stream.Display.HIDDEN,
            label="test",
            reason=stream.HiddenReason.BACKGROUND,
            watch=watch,
            out=io.StringIO(),
            err=io.StringIO(),
        )

    monkeypatch.setattr(rebuild.nix, "run", fake_run)
    rebuild.rebuild(
        tmp_path,
        as_root=True,
        app="darwin-rebuild",
        flake="MacBook",
        prefix=sudo.SUDO_PREFIX,
    )


def test_lock_wait_reports_immediate_notice_and_acquired_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The watch reports elapsed zero at the marker and the acquired line after."""
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "900")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "45")

    def fake_run(
        root: Path, arguments: tuple[str, ...], **options: object
    ) -> process.Completed:
        """Drive the real runner with a child that prints the marker then a line."""
        watch = options["watch"]
        assert isinstance(watch, stream.LockWatch)
        return stream.run(
            (
                sys.executable,
                "-c",
                (
                    "import sys; "
                    "sys.stdout.write('waiting for the big garbage collector lock\\n'); "
                    "sys.stdout.flush(); "
                    "sys.stdout.write('building\\n'); sys.stdout.flush()"
                ),
            ),
            display=stream.Display.LIVE,
            label="test",
            watch=watch,
            out=io.StringIO(),
            err=io.StringIO(),
        )

    monkeypatch.setattr(rebuild.nix, "run", fake_run)
    rebuild.rebuild(
        tmp_path,
        as_root=True,
        app="darwin-rebuild",
        flake="MacBook",
        prefix=sudo.SUDO_PREFIX,
    )
    out = capsys.readouterr().out
    assert (
        "apply: [notice] waiting for the Nix store lock, elapsed 0s, deadline 900s"
        in out
    )
    assert "apply: Nix store lock acquired after " in out


def test_rebuild_refuses_a_non_numeric_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed deadline ends the run with status 2."""
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "soon")
    with pytest.raises(ApplyError) as raised:
        rebuild.rebuild(
            tmp_path,
            as_root=True,
            app="darwin-rebuild",
            flake="MacBook",
            prefix=sudo.SUDO_PREFIX,
        )
    assert raised.value.code == 2
    assert "store lock deadline must be whole seconds" in capsys.readouterr().err


def test_switch_does_not_bound_the_standalone_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The standalone Home Manager switch runs without a deadline."""
    calls = _Calls()
    monkeypatch.setattr(rebuild.nix, "run", calls)
    rebuild.switch(
        tmp_path,
        as_root=False,
        app="home-manager",
        flake="admin",
        prefix=sudo.SUDO_PREFIX,
    )
    _, options = calls.entries[0]
    assert "deadline" not in options or options["deadline"] == 0


@pytest.mark.parametrize(
    ("host", "directory"),
    (
        ("MacBook", "/Library/Application Support/nucleus"),
        ("NixOS", "/var/lib/nucleus"),
    ),
)
def test_repo_root_is_recorded_at_the_system_root(
    host: str, directory: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live checkout is written where activation's ``derive_repo_root`` reads it.

    WHY the ``Path`` form: the expected path is built the same way the module's
    own root is, so the separator is the host's.
    """
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
    system_root = Path(directory)

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the argv the installation ran."""
        calls.append((argv, options))
        return _completed()

    monkeypatch.setattr(rebuild.stream, "run", fake)
    rebuild.install_repo_root(tmp_path, host, prefix=sudo.SUDO_PREFIX)
    assert calls[0][0] == (
        *sudo.SUDO_PREFIX,
        "-H",
        "install",
        "-d",
        "-m",
        "0755",
        str(system_root),
    )
    assert calls[1][0] == (
        *sudo.SUDO_PREFIX,
        "-H",
        "tee",
        str(system_root / "repo-root"),
    )
    for _, options in calls:
        env = options["env"]
        assert isinstance(env, Mapping)
        assert env[sudo.NONINTERACTIVE_ENV] == "1"
        assert options["label"] == stages.PRE_APPLY.name


def test_install_repo_root_passes_only_repo_path_to_tee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tee input carries only the repo path, not the environment."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the options each installation child received."""
        calls.append((argv, options))
        return _completed()

    monkeypatch.setattr(rebuild.stream, "run", fake)
    rebuild.install_repo_root(tmp_path, "MacBook", prefix=sudo.SUDO_PREFIX)
    system_root = Path("/Library/Application Support/nucleus")
    install_argv, install_options = calls[0]
    tee_argv, tee_options = calls[1]
    assert install_argv == (
        *sudo.SUDO_PREFIX,
        "-H",
        "install",
        "-d",
        "-m",
        "0755",
        str(system_root),
    )
    assert install_options["display"] is stream.Display.LIVE
    assert install_options["label"] == stages.PRE_APPLY.name
    assert install_options["check"] is False
    assert tee_argv == (
        *sudo.SUDO_PREFIX,
        "-H",
        "tee",
        str(system_root / "repo-root"),
    )
    assert tee_options["display"] is stream.Display.LIVE
    assert tee_options["label"] == stages.PRE_APPLY.name
    assert tee_options["check"] is False
    assert tee_options["input"] == f"{tmp_path}\n"
    assert "shown_input" not in tee_options
    for options in (install_options, tee_options):
        env = options["env"]
        assert isinstance(env, Mapping)
        assert env[sudo.NONINTERACTIVE_ENV] == "1"


def test_login_probe_reads_the_name_without_printing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The login-name probe reads the name as a hidden protocol probe."""
    calls: list[dict[str, object]] = []
    report = stream.Report(frozenset(), None)

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer a login name."""
        del argv
        calls.append(options)
        return _completed(0, "admin\n")

    monkeypatch.setattr(env.stream, "run", fake)
    assert env.login_name(report=report, stage="rebuild") == "admin"
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert calls[0]["label"] == "env"
    assert calls[0]["check"] is True
    assert "out" not in calls[0] and "err" not in calls[0]
    assert calls[0]["report"] is report
    assert calls[0]["stage"] == "rebuild"
