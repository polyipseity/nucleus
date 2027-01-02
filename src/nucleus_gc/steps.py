"""The ordered ``nucleus gc`` steps, their flags, and the shared run context.

Every step is one :class:`GcStep` in :data:`GC_STEPS`, wrapped in a shared
:class:`nucleus.core.frames.Step` so its elapsed result and live progress row
name the step. A step with no work in this pass still closes its frame as a
no-op, failures are recorded, and the remaining steps still run.
:data:`APPLY_GC_STEPS` is the user-safe subset ``nucleus apply`` runs as
top-level post-apply steps.
"""

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from nucleus.core import frames, stream, sudo
from nucleus.core.command import command_argv
from nucleus.core.identity import GC, Identity
from nucleus.core.progress import Progress
from nucleus_gc import (
    artifacts,
    caches,
    console,
    context,
    gitcache,
    logs,
    nixgc,
    wallpapers,
)
from nucleus_gc.options import Options, Schedule
from nucleus_gc.options import schedule as resolve

"""Public API of this module."""
__all__ = (
    "APPLY_GC_STEPS",
    "FLAG_STEPS",
    "GC_STEPS",
    "GcStep",
    "StepContext",
    "run_steps",
)

"""The identity of the system generation expiry step."""
_SYSTEM_GENERATIONS = Identity("system-generations", "system generations")

"""The identity of the Home Manager generation expiry step."""
_HOME_GENERATIONS = Identity("home-generations", "home generations")

"""The identity of the nix artifact cleanup step."""
_NIX_ARTIFACTS = Identity("nix-artifacts", "Nix artifacts")

"""The identity of the Nix store garbage collection step."""
_STORE_GC = Identity("store-gc", "store GC")

"""The identity of the store deduplication step."""
_STORE_DEDUPE = Identity("store-dedupe", "store dedupe")

"""The identity of the user-scope dispatch step."""
_USER_PASS = Identity("user-pass", "user pass")

"""The identity of the wallpaper cleanup step."""
_WALLPAPERS = Identity("wallpapers", "wallpapers")

"""The identity of the tool cache cleanup step."""
_TOOL_CACHES = Identity("tool-caches", "tool caches")

"""The identity of the git cache cleanup step."""
_GIT_CACHE = Identity("git-cache", "git cache")

"""The identity of the AI model cleanup step."""
_AI_MODELS = Identity("ai-models", "AI models")

"""The identity of the sccache cleanup step."""
_SCCACHE = Identity("sccache", "sccache")

"""The identity of the VM artifact cleanup step."""
_VM_ARTIFACTS = Identity("vm-artifacts", "VM artifacts")

"""The identity of the log cleanup step."""
_LOGS = Identity("logs", "logs")

"""The identity of the journal cleanup step."""
_JOURNALD = Identity("journald", "journald")

"""The identity of the scoop cleanup step."""
_SCOOP = Identity("scoop", "Scoop")

"""The steps only the root scheduler runs."""
_ROOT_SCHEDULER_STEPS = frozenset({_STORE_DEDUPE.id, _USER_PASS.id})

"""The steps the root scheduler delegates to the dispatched user pass."""
_USER_SCOPE_STEPS = frozenset(
    {
        _WALLPAPERS.id,
        _TOOL_CACHES.id,
        _GIT_CACHE.id,
        _AI_MODELS.id,
        _SCCACHE.id,
        _VM_ARTIFACTS.id,
        _LOGS.id,
        _SCOOP.id,
    }
)


@dataclass(frozen=True, slots=True)
class StepContext:
    """The run-wide state every step body receives."""

    root: Path
    options: Options
    schedule: Schedule
    progress: Progress
    report: stream.Report
    arguments: tuple[str, ...] = ()
    sudo_prefix: tuple[str, ...] = sudo.SUDO_PREFIX
    root_scheduler: bool = False


@dataclass(frozen=True, slots=True)
class GcStep:
    """One ordered maintenance step: its identity, flags, and body."""

    identity: Identity
    flags: tuple[str, ...]
    run: Callable[[StepContext], int]

    @property
    def flag(self) -> str | None:
        """Return the boolean flag that enables the step, or ``None`` when always on."""
        return self.flags[0] if self.flags else None


def _expire_system(
    schedule: Schedule,
    *,
    dry_run: bool,
    sudo_prefix: Sequence[str],
) -> int:
    """Expire system generations, escalating through sudo on macOS."""
    profile = context.system_profile()
    if profile is None:
        console.say("no system profile is present, this step is a no-op")
        return 0
    return nixgc.expire_generations(
        profile,
        schedule.system_generations_keep,
        schedule.system_expiry,
        dry_run=dry_run,
        sudo_prefix=(
            sudo_prefix if context.is_darwin() and not context.is_root() else ()
        ),
    )


def _expire_home_manager(
    schedule: Schedule,
    *,
    dry_run: bool,
    root_scheduler: bool,
    sudo_prefix: Sequence[str],
) -> int:
    """Expire Home Manager generations, as the invoking user unless root schedules."""
    target = os.environ.get("NUCLEUS_USERNAME") if root_scheduler else None
    if target is None:
        home = Path.home()
        username = context.login_name()
    else:
        home = context.target_home(target)
        username = target
    profile = _hm_profile(home, username)
    if profile is None:
        console.say("no Home Manager profile is present, this step is a no-op")
        return 0
    return nixgc.expire_generations(
        profile,
        schedule.hm_generations_keep,
        schedule.hm_expiry,
        dry_run=dry_run,
        # WHY only the root scheduler target escalates: the invoking user's own
        # Home Manager profile is user-owned and must run bare nix-env.
        sudo_prefix=sudo_prefix if target is not None else (),
        as_user=target,
    )


def _hm_profile(home: Path, username: str) -> Path | None:
    """Return the Home Manager profile the checkout can reach, if any."""
    candidates = (
        home / ".local" / "state" / "nix" / "profiles" / "home-manager",
        Path("/nix/var/nix/profiles/per-user") / username / "home-manager",
    )
    return next((candidate for candidate in candidates if candidate.exists()), None)


def _dispatch_user(
    root: Path,
    arguments: Sequence[str],
    sudo_prefix: Sequence[str],
) -> int:
    """Run the user-scope pass as the recorded user after the root-only steps."""
    username = os.environ["NUCLEUS_USERNAME"]
    return context.child(
        (
            *sudo_prefix,
            "-u",
            username,
            "-H",
            "env",
            "NUCLEUS_GC_USER_ONLY=true",
            f"NUCLEUS_REPO_ROOT={root}",
            f"REPO_ROOT={root}",
            f"NIX_CONFIG={os.environ.get('NIX_CONFIG', '')}",
            f"{sudo.NONINTERACTIVE_ENV}=1",
            *command_argv(root / "src", "gc", *arguments),
        ),
        display=stream.Display.LIVE,
        label="",
        check=False,
    ).returncode


def _counted(count: int, noun: str) -> str:
    """Return ``count`` with ``noun`` pluralised for anything but one."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _system_generations(ctx: StepContext) -> int:
    """Expire system profile generations."""
    status = 0
    with frames.Step(_SYSTEM_GENERATIONS, ctx.progress, suppress=True) as step:
        status = (
            _expire_system(
                ctx.schedule, dry_run=ctx.options.dry_run, sudo_prefix=ctx.sudo_prefix
            )
            or 0
        )
        if status:
            step.fail(f"nix-env exited {status}")
    return status


def _home_generations(ctx: StepContext) -> int:
    """Expire Home Manager generations."""
    status = 0
    detail = "nix-env exited"
    with frames.Step(_HOME_GENERATIONS, ctx.progress, suppress=True) as step:
        try:
            status = (
                _expire_home_manager(
                    ctx.schedule,
                    dry_run=ctx.options.dry_run,
                    root_scheduler=ctx.root_scheduler,
                    sudo_prefix=ctx.sudo_prefix,
                )
                or 0
            )
        except console.GcError as error:
            if not error.reported:
                console.error_line(str(error))
            status = error.code or 1
            detail = "generation expiry failed"
        if status:
            step.fail(f"{detail} {status}")
    return status


def _nix_artifacts(ctx: StepContext) -> int:
    """Remove stale Nix build result symlinks."""
    status = 0
    with frames.Step(_NIX_ARTIFACTS, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would remove stale Nix build result symlinks")
        else:
            status = artifacts.nix_build_symlinks(ctx.root, dry_run=False) or 0
            if status:
                step.fail(
                    f"failed to remove {_counted(status, 'stale Nix build symlink')}"
                )
    return status


def _store_gc(ctx: StepContext) -> int:
    """Collect unreferenced Nix store paths."""
    status = 0
    with frames.Step(_STORE_GC, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run(
                "would run nix-collect-garbage --delete-older-than "
                f"{ctx.schedule.nix_expiry}"
            )
        else:
            status = nixgc.collect_garbage(ctx.schedule.nix_expiry) or 0
            if status:
                step.fail(
                    f"nix-collect-garbage exited {status}, "
                    f"expiry {ctx.schedule.nix_expiry}"
                )
    return status


def _store_dedupe(ctx: StepContext) -> int:
    """Deduplicate the store when the host can."""
    status = 0
    with frames.Step(_STORE_DEDUPE, ctx.progress, suppress=True) as step:
        status = nixgc.duperemove(dry_run=ctx.options.dry_run) or 0
        if status:
            step.fail(f"duperemove exited {status}")
    return status


def _user_pass(ctx: StepContext) -> int:
    """Dispatch the user-scope pass from the root scheduler."""
    status = 0
    with frames.Step(_USER_PASS, ctx.progress, suppress=True) as step:
        status = _dispatch_user(ctx.root, ctx.arguments, ctx.sudo_prefix) or 0
        if status:
            step.fail(f"user pass exited {status}")
    return status


def _wallpapers(ctx: StepContext) -> int:
    """Remove stale decrypted wallpapers."""
    status = 0
    with frames.Step(_WALLPAPERS, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would remove stale wallpapers")
        else:
            status = wallpapers.stale(ctx.root) or 0
            if status:
                step.fail(f"failed to remove {_counted(status, 'stale wallpaper')}")
    return status


def _tool_caches(ctx: StepContext) -> int:
    """Clear the tool caches."""
    status = 0
    with frames.Step(_TOOL_CACHES, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would clear tool caches")
        else:
            status = caches.tool_caches() or 0
            if status:
                step.fail(f"cache cleanup recorded {_counted(status, 'failure')}")
    return status


def _git_cache(ctx: StepContext) -> int:
    """Remove stale Git cache and state files under ``~/dev``."""
    status = 0
    with frames.Step(_GIT_CACHE, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would remove stale .git cache/state files in ~/dev")
        else:
            status = gitcache.sweep(Path.home(), dry_run=False) or 0
            if status:
                step.fail(f"failed to remove {_counted(status, 'stale Git file')}")
    return status


def _ai_models(ctx: StepContext) -> int:
    """Drop Ollama models the manifest no longer names."""
    status = 0
    with frames.Step(_AI_MODELS, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would gc stale Ollama models")
        else:
            status = caches.ollama(ctx.root) or 0
            if status:
                step.fail(f"ai sync exited {status}")
    return status


def _sccache(ctx: StepContext) -> int:
    """Clear the sccache cache."""
    status = 0
    with frames.Step(_SCCACHE, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would clear sccache cache")
        else:
            status = caches.sccache() or 0
            if status:
                step.fail(f"sccache gc exited {status}")
    return status


def _vm_artifacts(ctx: StepContext) -> int:
    """Remove stale VM build artifacts."""
    status = 0
    with frames.Step(_VM_ARTIFACTS, ctx.progress, suppress=True) as step:
        status = (
            artifacts.vm_artifacts(
                ctx.root, dry_run=ctx.options.dry_run, data=ctx.options.vm_data_gc
            )
            or 0
        )
        if status:
            step.fail(f"vm-artifacts exited {status}")
    return status


def _logs(ctx: StepContext) -> int:
    """Rotate and expire the managed logs."""
    status = 0
    with frames.Step(_LOGS, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would rotate managed logs")
        else:
            try:
                status = (
                    logs.rotate_and_expire(
                        ctx.root, ctx.options, sudo_prefix=ctx.sudo_prefix
                    )
                    or 0
                )
            except console.GcError as error:
                if not error.reported:
                    console.error_line(str(error))
                status = error.code or 1
            if status:
                step.fail(f"logs exited {status}")
    return status


def _journald(ctx: StepContext) -> int:
    """Vacuum the Linux journal."""
    status = 0
    with frames.Step(_JOURNALD, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run(
                f"would vacuum journald logs older than {ctx.schedule.system_expiry}"
            )
        else:
            status = caches.journald(ctx.schedule.system_expiry) or 0
            if status:
                step.fail(f"journalctl exited {status}")
    return status


def _scoop(ctx: StepContext) -> int:
    """Clear the Scoop cache on Windows."""
    status = 0
    with frames.Step(_SCOOP, ctx.progress, suppress=True) as step:
        if ctx.options.dry_run:
            console.dry_run("would run 'scoop cleanup *'")
        else:
            status = caches.scoop() or 0
            if status:
                step.fail(f"scoop cleanup exited with code {status}")
    return status


"""Every step in the order ``nucleus gc`` runs them."""
GC_STEPS: tuple[GcStep, ...] = (
    GcStep(_SYSTEM_GENERATIONS, ("system_gc",), _system_generations),
    GcStep(_HOME_GENERATIONS, ("hm_gc",), _home_generations),
    GcStep(_NIX_ARTIFACTS, ("nix_artifacts_gc",), _nix_artifacts),
    GcStep(_STORE_GC, ("nix_gc",), _store_gc),
    GcStep(_STORE_DEDUPE, ("duperemove_gc",), _store_dedupe),
    GcStep(_USER_PASS, (), _user_pass),
    GcStep(_WALLPAPERS, ("wallpaper_gc",), _wallpapers),
    GcStep(_TOOL_CACHES, ("tool_cache_gc",), _tool_caches),
    GcStep(_GIT_CACHE, ("git_cache_gc",), _git_cache),
    GcStep(_AI_MODELS, ("ollama_gc",), _ai_models),
    GcStep(_SCCACHE, ("sccache_gc",), _sccache),
    GcStep(_VM_ARTIFACTS, ("vm_gc", "vm_data_gc"), _vm_artifacts),
    GcStep(_LOGS, ("log_gc",), _logs),
    GcStep(_JOURNALD, ("journald_gc",), _journald),
    GcStep(_SCOOP, ("scoop_gc",), _scoop),
)

"""The boolean flag that names each step, keyed by flag token."""
FLAG_STEPS: Mapping[str, str] = MappingProxyType(
    {flag: step.identity.id for step in GC_STEPS for flag in step.flags}
)

"""The steps only the standalone pipeline runs: root-only, delegated, and host-bound."""
_STANDALONE_ONLY_STEPS = frozenset(
    {_STORE_GC.id, _STORE_DEDUPE.id, _USER_PASS.id, _JOURNALD.id, _SCOOP.id}
)

"""The user-safe steps ``nucleus apply`` runs as top-level post-apply steps."""
APPLY_GC_STEPS: tuple[GcStep, ...] = tuple(
    step for step in GC_STEPS if step.identity.id not in _STANDALONE_ONLY_STEPS
)


def _inapplicable(step: GcStep, ctx: StepContext) -> bool:
    """Return whether ``step`` has no work in this pass."""
    flag = step.flag
    if flag is not None and not bool(getattr(ctx.options, flag)):
        return True
    if step.identity.id in _ROOT_SCHEDULER_STEPS and not ctx.root_scheduler:
        return True
    if step.identity.id in _USER_SCOPE_STEPS and ctx.root_scheduler:
        return True
    if step.identity.id == _JOURNALD.id:
        return not caches.journald_available()
    if step.identity.id == _SCOOP.id:
        return not context.is_windows()
    return False


def _run_step(step: GcStep, ctx: StepContext, *, apply_pass: bool) -> int:
    """Run one step body, recording rather than raising a failure in an apply pass."""
    try:
        return step.run(ctx) or 0
    except console.GcError as error:
        # WHY only an apply pass records it: the standalone command unwinds to
        # its own exit-code boundary, which owns the error line and the code.
        if not apply_pass:
            raise
        if not error.reported:
            console.error_line(str(error))
        return error.code or 1
    except Exception as error:
        # WHY an apply pass catches it: a leaf's unexpected error must fail only
        # its own step so the steps after it and the manual phase still run.
        if not apply_pass:
            raise
        console.error_line(f"{type(error).__name__}: {error}")
        return 1


def run_steps(
    root: Path,
    options: Options,
    *,
    arguments: Sequence[str] = (),
    sudo_prefix: Sequence[str] = sudo.SUDO_PREFIX,
    apply_steps: Sequence[GcStep] | None = None,
    progress: Progress | None = None,
    report: stream.Report | None = None,
    stage: str = "",
    announce: bool = True,
) -> tuple[Identity, ...]:
    """Run a step roster in order, record every failure, and return its identities.

    Without ``apply_steps`` the whole :data:`GC_STEPS` roster runs as the
    standalone command, which owns its :class:`Progress` and closes with its one
    summary. A caller that passes ``apply_steps`` with its own ``progress``,
    ``report``, and ``stage`` runs those steps as top-level siblings of its
    phase, so it owns the closing summary and passes ``announce=False``.
    ``arguments`` are the flags as typed, forwarded unchanged to the user pass a
    root scheduler dispatches.
    """
    started = time.monotonic()
    apply_pass = apply_steps is not None
    roster = GC_STEPS if apply_steps is None else tuple(apply_steps)
    user_only = not apply_pass and os.environ.get("NUCLEUS_GC_USER_ONLY") == "true"
    if user_only:
        options = replace(
            options,
            system_gc=False,
            hm_gc=False,
            nix_artifacts_gc=False,
            nix_gc=False,
            duperemove_gc=False,
            journald_gc=False,
        )
    # WHY `not apply_pass`: only the standalone pipeline delegates to a dispatched
    # user pass, so an apply pass is never the root scheduler and never holds its
    # own user-scope steps back for one.
    root_scheduler = (
        not apply_pass
        and not user_only
        and context.is_root()
        and bool(os.environ.get("NUCLEUS_USERNAME"))
    )
    owns_progress = progress is None
    run_progress = Progress(GC, live=True) if progress is None else progress
    run_report = (
        report
        if report is not None
        else stream.Report(frozenset(step.identity.id for step in roster), None)
    )
    ctx = StepContext(
        root=root,
        options=options,
        schedule=resolve(options),
        progress=run_progress,
        report=run_report,
        arguments=tuple(arguments),
        sudo_prefix=tuple(sudo_prefix),
        root_scheduler=root_scheduler,
    )
    failed: list[Identity] = []
    try:
        for step in roster:
            with console.step(step.identity, run_progress, run_report, stage=stage):
                if _inapplicable(step, ctx):
                    with frames.Step(step.identity, run_progress, suppress=True):
                        status = 0
                else:
                    status = _run_step(step, ctx, apply_pass=apply_pass)
            if status:
                failed.append(step.identity)
    finally:
        if owns_progress:
            run_progress.close()
    if announce:
        if failed:
            console.error_line(
                f"failed steps: {', '.join(identity.name for identity in failed)}"
            )
        else:
            console.done(elapsed=time.monotonic() - started)
    return tuple(failed)
