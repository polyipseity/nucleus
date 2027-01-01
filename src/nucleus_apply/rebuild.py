"""The pre-rebuild phases: health check, pre-build, pins, and the rebuild itself.

Each function is one phase of the rebuild ordering, and each reports through
the same labels so an operator's log reads the same.
"""

import os
import platform
from pathlib import Path

from nucleus.core import process, stream, sudo
from nucleus.core.progress import Progress
from nucleus_apply import console, env, nix, stages
from nucleus_apply.nix import expired

"""Public API of this module."""
__all__ = (
    "install_repo_root",
    "pin_devshell",
    "pin_flake_inputs",
    "pre_build",
    "rebuild",
    "run_health_check",
    "switch",
)

"""The profile that keeps the flake-input sources alive across GC."""
_FLAKE_INPUTS_PROFILE = Path("/nix/var/nix/profiles/flake-inputs")

"""The profile that keeps the devShell closure alive across GC."""
_DEVSHELL_PROFILE = Path("/nix/var/nix/profiles/nucleus-devshell")

"""The marker text whose appearance means Nix is waiting for the store lock."""
_STORE_LOCK_MARKER = "waiting for the big garbage collector lock"

"""The default store-lock deadline, in seconds."""
_DEFAULT_STORE_LOCK_DEADLINE = 600

"""The default progress heartbeat interval, in seconds."""
_DEFAULT_PROGRESS_INTERVAL = 30

"""The system root whose ``repo-root`` file activation reads."""
_SYSTEM_ROOT = {
    "MacBook": Path("/Library/Application Support/nucleus"),
    "NixOS": Path("/var/lib/nucleus"),
}


def run_health_check(
    root: Path,
    *,
    enabled: bool,
    store_audit: bool,
    min_free_bytes: str,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "preflight",
    progress: Progress | None = None,
) -> None:
    """Run the pre-build health check through the app this command provides."""
    if not enabled:
        return
    arguments = ["health-check"]
    if store_audit:
        arguments.append("--store-audit")
    if min_free_bytes:
        arguments.extend(("--min-free-bytes", min_free_bytes))
    _require(
        nix.run(
            root,
            ("run", f"{root}/src#nucleus", "--", "apply", *arguments),
            as_root=False,
            prefix=prefix,
            label="",
            report=report,
            stage=stage,
            progress=progress,
        )
    )


def pre_build(
    root: Path,
    host: str,
    target_user: str,
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "preflight",
    progress: Progress | None = None,
) -> None:
    """Build the closure the activation will build, and stop when it cannot.

    WHY the hard error: the activation builds the same derivation and would
    fail with the same error, so continuing only doubles the failure output.
    """
    match host:
        case "MacBook":
            console.say(
                "pre-building system derivation closure...", label=stages.PRE_BUILD.name
            )
            completed = nix.run(
                root,
                (
                    "build",
                    "--no-link",
                    f"{root}/src#darwinConfigurations.MacBook.system",
                ),
                as_root=False,
                prefix=prefix,
                label=stages.PRE_BUILD.name,
                report=report,
                stage=stage,
                progress=progress,
            )
        case "NixOS":
            console.say(
                "pre-building system derivation closure...", label=stages.PRE_BUILD.name
            )
            completed = nix.run(
                root,
                ("build", "--no-link", f"{root}/src#nixosConfigurations.NixOS.system"),
                as_root=True,
                prefix=prefix,
                label=stages.PRE_BUILD.name,
                report=report,
                stage=stage,
                progress=progress,
            )
        case _:
            user = (
                target_user
                or os.environ.get("NUCLEUS_USERNAME")
                or env.login_name(report=report, stage=stage)
            )
            console.say(
                f"pre-building home-manager derivation closure for {user}...",
                label=stages.PRE_BUILD.name,
            )
            completed = nix.run(
                root,
                (
                    "build",
                    "--no-link",
                    f"{root}/src#homeConfigurations.{user}.activationPackage",
                ),
                as_root=False,
                prefix=prefix,
                label=stages.PRE_BUILD.name,
                report=report,
                stage=stage,
                progress=progress,
            )
    _require(completed)


def pin_flake_inputs(
    root: Path,
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "preflight",
    progress: Progress | None = None,
) -> None:
    """Pin the flake-input sources into a profile so daily GC keeps them alive."""
    console.say(
        f"pinning flake inputs to {_FLAKE_INPUTS_PROFILE}...",
        label=stages.FLAKE_INPUTS.name,
    )
    completed = nix.run(
        root,
        ("build", "--profile", str(_FLAKE_INPUTS_PROFILE), f"{root}/src#flakeInputs"),
        as_root=True,
        prefix=prefix,
        label=stages.FLAKE_INPUTS.name,
        report=report,
        stage=stage,
        progress=progress,
    )
    if completed.returncode != 0:
        # WHY a warning: the inputs re-fetch next apply, so the pin really is a
        # GC optimisation rather than something activation needs.
        console.warn(
            "flakeInputs build failed, inputs may re-fetch next apply",
            label=stages.FLAKE_INPUTS.name,
        )
        return
    locked = _FLAKE_INPUTS_PROFILE / "nixpkgs"
    if locked.is_dir():
        os.environ[env.PIN_ENV] = str(locked)


def pin_devshell(
    root: Path,
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "preflight",
    progress: Progress | None = None,
) -> None:
    """Pin the devShell closure into a profile so daily GC keeps the toolchain alive."""
    name = f"{platform.system()}-{platform.machine()}"
    match name:
        case "Darwin-arm64":
            system = "aarch64-darwin"
        case "Linux-x86_64":
            system = "x86_64-linux"
        case _:
            console.warn(
                f"unsupported host '{name}', skipping devShell pin",
                label=stages.DEVSHELL.name,
            )
            return
    console.say(
        f"pinning devShell closure to {_DEVSHELL_PROFILE}...",
        label=stages.DEVSHELL.name,
    )
    _require(
        nix.run(
            root,
            (
                "build",
                "--profile",
                str(_DEVSHELL_PROFILE),
                f"{root}/src#devShells.{system}.default",
            ),
            as_root=True,
            prefix=prefix,
            label=stages.DEVSHELL.name,
            report=report,
            stage=stage,
            progress=progress,
        )
    )


def install_repo_root(
    root: Path,
    host: str,
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "preflight",
    progress: Progress | None = None,
) -> None:
    """Record the live checkout where activation's ``derive_repo_root`` finds it.

    Activation scripts run under ``env -i`` and cannot read ``NUCLEUS_REPO_ROOT``,
    so the path is written to the SYSTEM root instead.
    """
    directory = _SYSTEM_ROOT.get(host)
    if directory is None:
        return
    _require(
        stream.run(
            (*prefix, "-H", "install", "-d", "-m", "0755", str(directory)),
            display=stream.Display.LIVE,
            label=stages.identity_for(stage).name,
            env=sudo.with_noninteractive_env({}),
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
    )
    _require(
        stream.run(
            (*prefix, "-H", "tee", str(directory / "repo-root")),
            display=stream.Display.LIVE,
            label=stages.identity_for(stage).name,
            env=sudo.with_noninteractive_env({}),
            input=f"{root}\n",
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
    )


def switch(
    root: Path,
    *,
    as_root: bool,
    app: str,
    flake: str,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "rebuild",
    progress: Progress | None = None,
) -> None:
    """Switch the host to ``flake`` through ``app``, without the store-lock bound."""
    _require(
        nix.run(
            root,
            (
                "run",
                f"{root}/src#{app}",
                "--",
                "switch",
                "--flake",
                f"{root}/src#{flake}",
            ),
            as_root=as_root,
            prefix=prefix,
            label=stages.REBUILD.name,
            report=report,
            stage=stage,
            progress=progress,
        )
    )


def rebuild(
    root: Path,
    *,
    as_root: bool,
    app: str,
    flake: str,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "rebuild",
    progress: Progress | None = None,
) -> None:
    """Switch the host to ``flake`` through ``app`` under the marker-watched store lock wait.

    ``app`` is the flake output activation runs (``darwin-rebuild``,
    ``nixos-rebuild``), and ``flake`` is the host output it switches to.
    """
    deadline = _whole_seconds(
        "NUCLEUS_STORE_LOCK_DEADLINE", _DEFAULT_STORE_LOCK_DEADLINE
    )
    interval = _whole_seconds(
        "NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", _DEFAULT_PROGRESS_INTERVAL
    )

    def waiting(elapsed: int) -> None:
        """Report an observed lock wait once at the start and every interval."""
        deadline_text = f"deadline {deadline}s" if deadline > 0 else "no deadline"
        console.notice(
            f"waiting for the Nix store lock, elapsed {elapsed}s, {deadline_text}"
        )

    def acquired(elapsed: int) -> None:
        """Report that an observed lock wait ended."""
        console.say(f"Nix store lock acquired after {elapsed}s")

    watch = stream.LockWatch(
        start_marker=_STORE_LOCK_MARKER,
        end_marker=None,
        deadline=deadline,
        interval=interval,
        on_wait=waiting,
        on_expire=expired,
        on_end=acquired,
    )
    completed = nix.run(
        root,
        (
            "run",
            f"{root}/src#{app}",
            "--",
            "switch",
            "--flake",
            f"{root}/src#{flake}",
        ),
        as_root=as_root,
        prefix=prefix,
        label=stages.REBUILD.name,
        watch=watch,
        report=report,
        stage=stage,
        progress=progress,
    )
    _require(completed)


def _whole_seconds(name: str, default: int) -> int:
    """Return ``name`` as whole seconds, refusing non-digit input."""
    raw = os.environ.get(name) or str(default)
    if not raw.isdigit():
        # WHY status 2: a configuration mistake aborts with status 2.
        console.error(f"store lock deadline must be whole seconds, got '{raw}'", code=2)
    return int(raw)


def _require(completed: process.Completed) -> None:
    """Abandon the run with a command failure when the child failed, printing nothing more."""
    if not completed.ok:
        raise process.CommandFailed(completed)
