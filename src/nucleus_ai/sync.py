"""The ``sync`` subcommand: converge installed Ollama models with the manifest.

The shell diffed the manifest against ``ollama list`` and removed every model
the manifest no longer names. A re-run after a partial failure completes only the
remaining work, and a missing client or an unreachable server is a skip with
status zero so a later apply converges instead of failing the run.
"""

import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from nucleus_ai import console, context, document, ollama

"""Public API of this module."""
__all__ = ("Options", "run")


@dataclass(frozen=True, slots=True)
class Options:
    """The ``sync`` flags, with the shell's defaults."""

    dry_run: bool = False
    gc_only: bool = False
    profile: str = ""
    as_json: bool = False


def run(
    arguments: Sequence[str],
    *,
    settings: context.Paths,
    environment: context.Environment,
) -> int:
    """Run one sync pass and return its exit code."""
    options = _parse(arguments)
    profile = options.profile or environment.sync_profile or environment.host
    pulled: list[str] = []
    removed: list[str] = []

    if not ollama.available():
        _skip(
            profile,
            options,
            reason="ollama-not-found",
            message="ollama not found; skipping sync",
        )
        return 0
    if not _ready(environment):
        _skip(
            profile,
            options,
            reason="ollama-unavailable",
            message=(
                "ollama server unavailable after waiting "
                f"{environment.timeout_text}s; skipping sync"
            ),
        )
        return 0

    desired = _desired(settings.manifest, profile)
    installed = ollama.installed(environment)
    digests = document.read_digests(settings.lockfile, profile)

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
            if model not in ollama.installed(environment):
                raise console.AiError(f"{model} was pulled but is not in 'ollama list'")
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


def _parse(arguments: Sequence[str]) -> Options:
    """Return the options ``arguments`` name, refusing what the shell refused."""
    options = Options()
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token == "--dry-run":
            options = replace(options, dry_run=True)
        elif token in ("--ollama-profile", "--ai-profile"):
            if index + 1 >= len(arguments):
                raise console.AiError(f"{token} requires a value")
            index += 1
            options = replace(options, profile=arguments[index])
        elif token == "--gc-only":
            options = replace(options, gc_only=True)
        elif token == "--no-gc-only":
            options = replace(options, gc_only=False)
        elif token == "--json":
            options = replace(options, as_json=True)
        else:
            raise console.AiError(f"sync: unsupported argument '{token}'", usage=True)
        index += 1
    return options


def _desired(manifest: Path, profile: str) -> tuple[str, ...]:
    """Return the models ``profile`` declares, or raise naming the manifest."""
    declared = document.read_models(manifest).get(profile)
    if declared is None:
        raise console.AiError(f"profile '{profile}' is not declared in {manifest}")
    return declared


def _ready(environment: context.Environment) -> bool:
    """Wait up to the configured timeout for the server to answer, as the shell did."""
    if ollama.responding(environment):
        return True
    if environment.timeout == 0:
        return False
    # WHY: a zero or negative poll never advances the shell's counter, so the
    # readiness loop there never ends; refuse the value instead of hanging.
    if environment.poll <= 0:
        raise console.AiError("NUCLEUS_AI_SYNC_POLL must be a positive integer")
    console.say(
        f"waiting up to {environment.timeout_text}s for ollama server readiness..."
    )
    waited = 0
    while waited < environment.timeout:
        time.sleep(environment.poll)
        waited += environment.poll
        if ollama.responding(environment):
            return True
    return False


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
        console.warn(f"digest mismatch for {model} (expected {expected}, got {actual})")
    elif not as_json:
        console.say(f"digest verified for {model}")


def _skip(profile: str, options: Options, *, reason: str, message: str) -> None:
    """Report a skipped sync, as one line or as the documented JSON document."""
    if options.as_json:
        sys.stdout.write(
            document.pretty(
                {
                    "profile": profile,
                    "dry_run": options.dry_run,
                    "gc_only": options.gc_only,
                    "status": "skipped",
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
        flags = f"{flags}, gc-only mode (no pulls)"
    console.say(f"sync completed (profile={profile}{flags})")
