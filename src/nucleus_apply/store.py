"""The ``audit-store`` subcommand: a read-only report of the Nix store baseline.

The report covers closures, the system generations and what GC could reclaim,
the GC roots by category, stale result symlinks in the checkout, and the
linux-builder store on macOS.
"""

import os
import platform
import re
import shutil
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import NoReturn, cast

from nucleus.core import jsonio, process, stream, sudo
from nucleus.core.command import command_argv
from nucleus_apply import console, env
from nucleus_apply.console import ApplyError

"""Public API of this module."""
__all__ = ("audit",)

"""How many closure rows the report lists."""
_TOP_CLOSURES = 20

"""How many linux-builder rows the report lists."""
_TOP_BUILDER_CLOSURES = 15

"""The prefix groups the closure summary buckets store paths into, longest first."""
_GROUPS = (
    "darwin-system",
    "home-manager-generation",
    "nixos-system",
    "home-manager-path",
    "home-manager",
)

"""The GC-root buckets, in printed order."""
_BUCKETS = ("direnv", "home-manager", "nix-profile", "flake-registry", "other")

"""The launchd label the linux-builder job registers under."""
_BUILDER_LABEL = "org.nixos.linux-builder"

"""The regex that extracts a store path's name, applied to its first match."""
_STORE_NAME = re.compile(r"/nix/store/[^-]+-(?P<name>[^/]+)")

"""The directories the stale-result scan ignores."""
_SCAN_IGNORED = frozenset({".git", ".direnv", "vendor"})

"""The label every store audit child and report line carries."""
_LABEL = "store"

"""The remote command that lists the builder store as JSON."""
_BUILDER_REMOTE = (
    'command -v nix >/dev/null 2>&1 || { printf "%s\\n" "linux-builder guest: '
    'nix not in PATH" >&2; exit 127; }; exec nix --option min-free 0 '
    "--extra-experimental-features nix-command path-info --json-format 1 --json "
    "--all --closure-size"
)


def audit(
    root: Path,
    *,
    prefix: Sequence[str],
    report: stream.Report | None = None,
    stage: str = "health",
) -> None:
    """Print the whole store baseline report, stopping at the first failed section."""
    _closures(report=report, stage=stage)
    _generations(prefix, report=report, stage=stage)
    _reclaim_hint(prefix, report=report, stage=stage)
    _gc_roots(report=report, stage=stage)
    _stale_results(root)
    _builder_store(root, prefix, report=report, stage=stage)


def _closures(*, report: stream.Report | None = None, stage: str = "health") -> None:
    """List the biggest closures overall and grouped by path prefix."""
    console.say("nix store closures (top 20 by closure size)")
    if shutil.which("nix") is None:
        console.error("nix unavailable; cannot audit store closures")
    listing = stream.run(
        ("nix", "path-info", "--json-format", "1", "--json", "--all", "--closure-size"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=sudo.with_noninteractive_env({}),
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )
    if not listing.ok:
        _fail_with_output(
            "nix path-info --json --all --closure-size failed; "
            "output was streamed above"
        )
    parsed = _parsed(listing.stdout)
    sizes = _sizes(parsed)
    for path, size in _top(sizes, _TOP_CLOSURES):
        console.say(f"{_human_size(size)}\t{path}")
    console.say("nix store closures (grouped by path prefix)")
    for prefix, total in _grouped(sizes):
        console.say(f"{_human_size(total)}\t{prefix}")


def _parsed(text: str) -> Mapping[str, jsonio.JSON]:
    """Return ``nix path-info`` output as a store-path keyed object."""
    try:
        parsed = jsonio.loads(text, source="nix path-info")
    except ValueError:
        console.error("failed to parse nix path-info JSON output")
    document = _object(parsed)
    if document is None:
        console.error("failed to parse nix path-info JSON output")
    return document


def _sizes(document: Mapping[str, jsonio.JSON]) -> dict[str, int]:
    """Return each store path's closure size, skipping rows without one."""
    sizes: dict[str, int] = {}
    for path, value in document.items():
        entry = _object(value)
        if entry is None:
            continue
        size = entry.get("closureSize")
        if isinstance(size, int):
            sizes[path] = size
    return sizes


def _top(sizes: dict[str, int], limit: int) -> list[tuple[str, int]]:
    """Return the ``limit`` largest closures, ties in reverse sorted order."""
    ordered = sorted(sizes.items(), key=lambda item: item[1])
    ordered.reverse()
    return ordered[:limit]


def _grouped(sizes: dict[str, int]) -> list[tuple[str, int]]:
    """Return the biggest prefix groups, largest total first."""
    totals: dict[str, int] = {}
    for path, size in sizes.items():
        prefix = _group_prefix(path)
        totals[prefix] = totals.get(prefix, 0) + size
    ordered = sorted(totals.items(), key=lambda item: item[1])
    ordered.reverse()
    return ordered[:15]


def _group_prefix(path: str) -> str:
    """Return the prefix bucket for ``path``."""
    match = _STORE_NAME.search(path)
    if match is None:
        return "other"
    name = cast("str", match.group("name"))
    for prefix in _GROUPS:
        if name.startswith(prefix):
            return prefix
    return name


def _human_size(size: int) -> str:
    """Render a byte count as B, kB, MB, or GB."""
    if size < 1000:
        return f"{size} B"
    if size < 1000000:
        return f"{size // 1000} kB"
    if size < 1000000000:
        return f"{size // 1000000} MB"
    return f"{size // 1000000000} GB"


def _generations(
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> None:
    """Print the system profile's generations and count them."""
    console.say("system profile generations")
    listing = _capture_generations(prefix, report=report, stage=stage)
    if listing is None:
        console.error(
            "no system profile listing command available for generation audit"
        )
    output, count = listing
    console.say(output.rstrip("\n"))
    console.say(f"generation count: {count}")


def _capture_generations(
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> tuple[str, int] | None:
    """Return the generation listing and its line count, or none when nothing can list it."""
    if shutil.which("darwin-rebuild") is not None:
        listing = stream.run(
            _privileged(
                ("darwin-rebuild", "--list-generations"),
                prefix,
                report=report,
                stage=stage,
            ),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            out=sys.stderr,
            err=sys.stderr,
            report=report,
            stage=stage,
        )
        if not listing.ok:
            _fail_with_output(
                "darwin-rebuild --list-generations failed; output was streamed above"
            )
        text = listing.stdout + listing.stderr
        return text, len(text.splitlines())
    if shutil.which("nix-env") is not None:
        for profile in ("/nix/var/nix/profiles/system", "/run/current-system"):
            if os.path.exists(profile):
                listing = stream.run(
                    ("nix-env", "-p", profile, "--list-generations"),
                    display=stream.Display.LIVE,
                    label=_LABEL,
                    env=sudo.with_noninteractive_env({}),
                    check=False,
                    out=sys.stderr,
                    err=sys.stderr,
                    report=report,
                    stage=stage,
                )
                text = listing.stdout
                return text, len(text.splitlines())
    return None


def _reclaim_hint(
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> None:
    """Print how many generations the intersection retention policy could reclaim."""
    console.say("generation reclaim hint (intersection retention)")
    keep = _whole(os.environ.get("NUCLEUS_GC_GENERATIONS_KEEP"), 7)
    age = os.environ.get("NUCLEUS_GC_EXPIRY") or "7d"
    captured = _capture_generations(prefix, report=report, stage=stage)
    if captured is None:
        console.error(
            "no system profile listing command available for generation audit"
        )
    output, _ = captured
    cutoff = _cutoff(age)
    parsed = _parse_generations(output)
    if not parsed:
        console.say("no parseable system generations found")
        return
    newest_first = sorted(parsed, key=lambda item: item[0], reverse=True)
    recent = [generation for generation, epoch in newest_first if epoch >= cutoff]
    kept = min(len(recent), keep)
    reclaimable = len(parsed) - kept
    console.say(f"policy: keep newest {keep} AND newer than {age} (intersection)")
    console.say(
        f"system generations: {len(parsed)} total, {kept} kept, {reclaimable} "
        "reclaimable via nucleus gc"
    )


def _whole(raw: str | None, fallback: int) -> int:
    """Return ``raw`` as an integer, or ``fallback`` when it is not one."""
    if raw is not None and raw.isdigit():
        return int(raw)
    return fallback


def _parse_generations(output: str) -> list[tuple[int, float]]:
    """Return the generation number and timestamp of every parseable listing line."""
    parsed: list[tuple[int, float]] = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 3 or not fields[0].isdigit():
            continue
        stamp = f"{fields[1]} {fields[2]}"
        epoch = _epoch(stamp)
        if epoch is None:
            continue
        parsed.append((int(fields[0]), epoch))
    return parsed


def _epoch(stamp: str) -> float | None:
    """Return ``YYYY-MM-DD HH:MM:SS`` as a POSIX timestamp, or none when it refuses."""
    try:
        moment = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return moment.timestamp()


def _cutoff(age: str) -> float:
    """Return the epoch ``age`` (days, weeks, or hours) reaches back to."""
    number = re.match(r"\d+", age)
    amount = int(number.group()) if number is not None else 0
    unit = age[-1:] if age[-1:].isalpha() else "d"
    factor = {"d": 86400, "w": 604800, "h": 3600}.get(unit, 86400)
    return time.time() - amount * factor


def _gc_roots(*, report: stream.Report | None = None, stage: str = "health") -> None:
    """Print the store's GC roots bucketed by what keeps them alive."""
    console.say("gc roots by category")
    if shutil.which("nix-store") is None:
        console.error("nix-store unavailable; cannot audit gc roots")
    listing = stream.run(
        ("nix-store", "--gc", "--print-roots"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=sudo.with_noninteractive_env({}),
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )
    if not listing.ok:
        _fail_with_output(
            "nix-store --gc --print-roots failed; output was streamed above"
        )
    roots = listing.stdout.splitlines()
    for bucket in _BUCKETS:
        matching = [line for line in roots if _bucket(line.split(" -> ")[0]) == bucket]
        console.say(f"{bucket}: {len(matching)}")
        for line in matching[:3]:
            console.say(f"  {line}")
    console.say(f"gc root count: {len(roots)}")


def _bucket(path: str) -> str:
    """Return the bucket one GC root belongs to, in test order."""
    if "direnv" in path or "flake-inputs" in path:
        return "direnv"
    if "flake-registry" in path or "/flakes/" in path:
        return "flake-registry"
    if (
        "profiles/per-user" in path
        or "profiles/home-manager" in path
        or "nix-profile" in path
    ):
        return "nix-profile"
    if "home-manager" in path:
        return "home-manager"
    return "other"


def _stale_results(root: Path) -> None:
    """Report every ``result`` symlink left in the checkout, and warn on non-symlinks."""
    console.say("stale result symlinks (repo scan)")
    stale = 0
    for path in _results(root):
        if path.is_symlink():
            stale += 1
            console.say(f"{path} -> {os.readlink(path)}")
        else:
            console.warn(f"non-symlink at {path} — not a Nix build artifact")
    if stale == 0:
        console.say("no stale result symlinks found")
    else:
        console.say(f"stale result symlink count: {stale}")


def _results(root: Path) -> list[Path]:
    """Return every entry named ``result`` or ``result-*`` outside the ignored trees."""
    found: list[Path] = []
    for directory, children, files in os.walk(root):
        children[:] = [child for child in children if child not in _SCAN_IGNORED]
        for name in (*children, *files):
            if name == "result" or name.startswith("result-"):
                found.append(Path(directory) / name)
    return found


def _builder_store(
    root: Path,
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> None:
    """Report the linux-builder's own store on macOS, starting the builder when needed."""
    console.say("linux-builder vm store (MacBook only)")
    if platform.system() != "Darwin":
        console.say("skipped (not macOS)")
        return
    if shutil.which("ssh") is None:
        console.error("ssh unavailable; cannot audit linux-builder store")
    started = _start_builder(root, report=report, stage=stage)
    try:
        if not _builder_ready(root, prefix, report=report, stage=stage):
            raise ApplyError("linux-builder is not ready for the store audit", 1)
        parsed = _parsed(_ssh_store(report=report, stage=stage))
        for path, size in _top(_sizes(parsed), _TOP_BUILDER_CLOSURES):
            console.say(f"{_human_size(size)}\t{path}")
    finally:
        if started:
            _builder(root, "stop", report=report, stage=stage)


def _start_builder(
    root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> bool:
    """Start the builder when it is idle, and report whether this run started it."""
    if _builder(root, "status", report=report, stage=stage).ok:
        return False
    console.notice(
        "starting linux-builder for store audit (takes ~30-60s)...",
        label="linux-builder",
    )
    if _builder(root, "start", report=report, stage=stage).ok:
        return True
    console.warn(
        "failed to start linux-builder; store audit may fail", label="linux-builder"
    )
    return False


def _builder(
    root: Path,
    action: str,
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> process.Completed:
    """Run one ``svc`` action against the linux-builder instance unlabelled."""
    return stream.run(
        command_argv(root / "src", "svc", action, "linux-builder"),
        display=stream.Display.LIVE,
        label="",
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
    )


def _builder_ready(
    root: Path,
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> bool:
    """Return whether the launchd job is loaded, kickstarting it once when it is not."""
    if _builder(root, "status", report=report, stage=stage).ok:
        return True
    loaded = stream.run(
        ("launchctl", "print", f"system/{_BUILDER_LABEL}"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=sudo.with_noninteractive_env({}),
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )
    if loaded.ok:
        return True
    console.say(
        "linux-builder launchd job not running; attempting: sudo launchctl "
        f"kickstart -k system/{_BUILDER_LABEL}"
    )
    kicked = stream.run(
        _privileged(
            ("launchctl", "kickstart", "-k", f"system/{_BUILDER_LABEL}"),
            prefix,
            report=report,
            stage=stage,
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
    )
    if not kicked.ok:
        console.error(
            "failed to start linux-builder; run 'sudo launchctl kickstart -k "
            f"system/{_BUILDER_LABEL}' then retry"
        )
    return True


def _ssh_store(*, report: stream.Report | None = None, stage: str = "health") -> str:
    """Return the builder's store listing, making three attempts."""
    for attempt in range(1, 4):
        listing = stream.run(
            (
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=5",
                "builder@linux-builder",
                _BUILDER_REMOTE,
            ),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            out=sys.stderr,
            err=sys.stderr,
            report=report,
            stage=stage,
        )
        if listing.ok:
            return listing.stdout
        if attempt < 3:
            console.say(f"linux-builder ssh attempt {attempt} failed; retrying in 5s")
            time.sleep(5)
    _fail_with_output(
        "linux-builder store audit failed after 3 attempts; output was streamed above"
    )
    return ""


def _privileged(
    argv: tuple[str, ...],
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> tuple[str, ...]:
    """Return ``argv`` prefixed with ``prefix`` unless already root."""
    if env.is_root(report=report, stage=stage):
        return argv
    return (*prefix, *argv)


def _fail_with_output(message: str) -> NoReturn:
    """Report the failure once and abandon the run.

    WHY no output parameter: every child here streams live or logs already, so
    replaying captured output would duplicate every line.

    Raises:
        ValueError: When ``message`` is empty or whitespace only, so no failure
            summary can format a bare ``: ;``.
    """
    if not message.strip():
        raise ValueError("store failure message must not be empty")
    console.error(message)


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, jsonio.JSON]", value)
