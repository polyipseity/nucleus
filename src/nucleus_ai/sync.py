"""The ``sync`` subcommand: converge installed Ollama models with the manifest.

The command diffs the manifest against ``ollama list`` and removes every model
the manifest no longer names. One ``ollama list`` answers readiness and the
installed set, and a pass that pulled reads the list once more to confirm the pull
landed. A re-run after a partial failure completes only the remaining work, and a
missing client or an unreachable server leaves the sync disabled with status zero
so a later apply converges instead of failing the run.
"""

import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core.cli import Parsed
from nucleus_ai import console, context, document, ollama

"""Public API of this module."""
__all__ = ("Options", "run")


@dataclass(frozen=True, slots=True)
class Options:
    """The ``sync`` flags, with the defaults."""

    dry_run: bool = False
    gc_only: bool = False
    profile: str = ""
    as_json: bool = False


def run(
    parsed: Parsed,
    *,
    settings: context.Paths,
    environment: context.Environment,
) -> int:
    """Run one sync pass and return its exit code."""
    options = Options(
        dry_run=core_cli.flag(parsed, "dry_run"),
        gc_only=core_cli.flag(parsed, "gc_only"),
        profile=core_cli.value(parsed, "profile") if "profile" in parsed.values else "",
        as_json=core_cli.flag(parsed, "json"),
    )
    profile = options.profile or environment.sync_profile or environment.host
    pulled: list[str] = []
    removed: list[str] = []

    if not ollama.available():
        _disabled(
            profile,
            options,
            reason="ollama-not-found",
            message="ollama not found, so model sync is disabled",
        )
        return 0

    installed = _await_installed(environment)
    if installed is None:
        _disabled(
            profile,
            options,
            reason="ollama-unavailable",
            message=(
                "ollama server unavailable after waiting "
                f"{environment.timeout_text}s, so model sync is disabled"
            ),
        )
        return 0

    desired = _desired(settings.manifest, profile)
    digests = document.read_digests(settings.lockfile, profile)
    if not options.as_json:
        console.say(_installed_line(len(installed)))

    if not options.gc_only:
        for model in desired:
            if model in installed:
                continue
            if options.dry_run:
                pulled.append(model)
                if not options.as_json:
                    console.dry_run(f"would pull {model}")
                continue
            if not options.as_json:
                console.say(f"pulling {model}")
            status = ollama.stream(("ollama", "pull", model), environment)
            if status != 0:
                raise console.AiError(
                    f"ollama pull {model} exited with status {status}", code=status
                )
            pulled.append(model)
        _confirm_pulled(() if options.dry_run else pulled, environment)
        if not options.dry_run:
            for model in pulled:
                if not options.as_json:
                    console.say(f"pulled {model}")
                _verify(model, digests, environment, as_json=options.as_json)

    for model in installed:
        if model in desired:
            continue
        removed.append(model)
        if options.dry_run:
            if not options.as_json:
                console.dry_run(f"would remove {model}")
            continue
        if not options.as_json:
            console.say(f"removing {model}")
        status = ollama.stream(("ollama", "rm", model), environment)
        if status != 0:
            raise console.AiError(
                f"ollama rm {model} exited with status {status}", code=status
            )

    _report(profile, options, pulled, removed)
    return 0


def _desired(manifest: Path, profile: str) -> tuple[str, ...]:
    """Return the models ``profile`` declares, or raise naming the manifest."""
    declared = document.read_models(manifest).get(profile)
    if declared is None:
        raise console.AiError(f"profile '{profile}' is not declared in {manifest}")
    return declared


def _await_installed(environment: context.Environment) -> tuple[str, ...] | None:
    """Return the installed models once ``ollama list`` answers, or ``None``.

    ``None`` means every probe during the wait failed, so the server is unavailable.
    """
    installed = _installed_or_none(environment)
    if installed is not None:
        return installed
    if environment.timeout == 0:
        return None
    # WHY: a zero or negative poll never advances the counter, so the
    # readiness loop never ends; refuse the value instead of hanging.
    if environment.poll <= 0:
        raise console.AiError("NUCLEUS_AI_SYNC_POLL must be a positive integer")
    console.say(
        f"waiting up to {environment.timeout_text}s for ollama server readiness..."
    )
    waited = 0
    while waited < environment.timeout:
        time.sleep(environment.poll)
        waited += environment.poll
        installed = _installed_or_none(environment)
        if installed is not None:
            return installed
    return None


def _installed_or_none(environment: context.Environment) -> tuple[str, ...] | None:
    """Return the models ``ollama list`` reports, or ``None`` when that probe failed.

    WHY the failure is not an error here: an unreachable server is the answer the
    readiness loop polls for, and :func:`run` reports the exhausted wait as a
    disabled sync.
    """
    try:
        return ollama.installed(environment)
    except console.AiError:
        return None


def _confirm_pulled(models: Sequence[str], environment: context.Environment) -> None:
    """Read the list once more and fail naming a pulled model it does not hold.

    An unreadable list holds nothing, so a pull nobody can confirm still fails.
    """
    if not models:
        return
    listed = _installed_or_none(environment)
    for model in models:
        if listed is None or model not in listed:
            raise console.AiError(f"{model} was pulled but is not in 'ollama list'")


def _installed_line(count: int) -> str:
    """Return the count line, with the plural the count asks for."""
    return f"{count} model installed" if count == 1 else f"{count} models installed"


def _verify(
    model: str,
    digests: Sequence[document.Digest],
    environment: context.Environment,
    *,
    as_json: bool,
) -> None:
    """Compare the pulled model's digest with the lockfile, when the lockfile pins one."""
    expected = document.digest_for(digests, model)
    if expected is None:
        return
    actual = ollama.show_digest(model, environment)
    if actual is None:
        return
    if actual != expected:
        console.warn(f"digest mismatch for {model}, expected {expected}, got {actual}")
    elif not as_json:
        console.say(f"digest verified for {model}")


def _disabled(profile: str, options: Options, *, reason: str, message: str) -> None:
    """Report a disabled sync, as one line or as the documented JSON document."""
    if options.as_json:
        sys.stdout.write(
            document.pretty(
                {
                    "profile": profile,
                    "dry_run": options.dry_run,
                    "gc_only": options.gc_only,
                    "status": "disabled",
                    "reason": reason,
                    "pulled": [],
                    "removed": [],
                }
            )
        )
        return
    console.say(message)


def _report(
    profile: str, options: Options, pulled: Sequence[str], removed: Sequence[str]
) -> None:
    """Report the completed sync, naming dry-run and gc-only modes explicitly."""
    if options.as_json:
        sys.stdout.write(
            document.pretty(
                {
                    "profile": profile,
                    "dry_run": options.dry_run,
                    "gc_only": options.gc_only,
                    "status": "completed",
                    "pulled": list(pulled),
                    "removed": list(removed),
                }
            )
        )
        return
    flags = ""
    if options.dry_run:
        flags = ", not actually running due to --dry-run"
    if options.gc_only:
        flags = f"{flags}, gc-only mode, no pulls"
    console.say(f"sync completed for {profile}{flags}")
