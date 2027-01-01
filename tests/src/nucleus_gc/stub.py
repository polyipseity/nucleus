"""Shared test doubles for the gc suites."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from nucleus_gc import options

"""Public API of this test helper module."""
__all__ = ("Recorder", "only")

"""Every capability flag off, the base for a step-selecting test."""
_DISABLED = options.Options(
    tool_cache_gc=False,
    git_cache_gc=False,
    hm_gc=False,
    system_gc=False,
    nix_artifacts_gc=False,
    nix_gc=False,
    duperemove_gc=False,
    ollama_gc=False,
    sccache_gc=False,
    wallpaper_gc=False,
    vm_gc=False,
    vm_data_gc=False,
    scoop_gc=False,
    log_gc=False,
    journald_gc=False,
)


def only(**enabled: bool) -> options.Options:
    """Return options with every capability flag off except ``enabled``."""
    return replace(_DISABLED, **enabled)


@dataclass
class Recorder:
    """Records every deletion the command attempts, and answers for it."""

    calls: list[tuple[Path, bool]] = field(default_factory=list)
    result: bool = True

    def __call__(self, path: Path, *, recursive: bool = False) -> bool:
        """Record one attempt and return the configured answer."""
        self.calls.append((path, recursive))
        return self.result

    def remove_entries(self, paths: Sequence[Path]) -> tuple[int, tuple[Path, ...]]:
        """Record every entry and report the configured removal outcome."""
        entries = tuple(paths)
        self.calls.extend((path, True) for path in entries)
        if self.result:
            return (len(entries), ())
        return (0, entries)

    @property
    def paths(self) -> list[Path]:
        """Return just the attempted paths."""
        return [path for path, _recursive in self.calls]
