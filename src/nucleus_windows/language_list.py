"""The Windows-only input language list, converged from an argv pin.

The desired list is built with ``New-WinUserLanguageList`` so the objects carry
the type ``Set-WinUserLanguageList`` accepts, and the list is rewritten only
when the current one differs. The list itself is two languages: ``en-US`` and
``zh-Hant-HK`` narrowed to the ChangJie IME tip.

The comparison decides whether a rewrite happens at all, so it is pure and
tested. The two Windows calls are the boundary.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("Language", "converge", "matches")

"""The command every reported line carries."""
_LABEL = "input-language"

"""The locale the list starts with."""
_EN_US = "en-US"

"""The locale the list narrows to the ChangJie tip."""
_ZH_HANT_HK = "zh-Hant-HK"

"""The ChangJie IME tip for ``zh-Hant-HK``.

The alternate Quick tip (``{6024B45F-...}``) is not selected.
"""
_CANGJIE_TIP = (
    "0C04:{531FDEBF-9B4C-4A43-A2AA-960E8FCDC732}{4BDF9F03-C7D3-11D4-B2AB-0080C882687E}"
)

"""The Windows call that writes the list, so the boundary is one line."""
_SET_SCRIPT = (
    "$list = New-WinUserLanguageList -Language 'en-US'; "
    "$zh = (New-WinUserLanguageList -Language 'zh-Hant-HK')[0]; "
    "$zh.InputMethodTips.Clear(); "
    f"$null = $zh.InputMethodTips.Add('{_CANGJIE_TIP}'); "
    f"$null = $list.Add($zh); "
    "Set-WinUserLanguageList -LanguageList $list -Force"
)

"""The Windows call that reads the list back as JSON."""
_READ_SCRIPT = "ConvertTo-Json -Depth 4 -InputObject @(Get-WinUserLanguageList)"


@dataclass(frozen=True, slots=True)
class Language:
    """One language entry: its tag and its ordered input method tips."""

    tag: str
    """The language tag, such as ``en-US``."""

    tips: tuple[str, ...] = ()
    """The input method tips, in the order Windows keeps them."""


"""The list this host should carry, in order."""
DESIRED: tuple[Language, ...] = (
    Language(tag=_EN_US),
    Language(tag=_ZH_HANT_HK, tips=(_CANGJIE_TIP,)),
)


def matches(current: Sequence[Language], desired: Sequence[Language]) -> bool:
    """Answer whether ``current`` equals ``desired``, order included.

    The comparison is order-sensitive for both the languages and their tips, so
    "already correct" means the list needs no rewrite.
    """
    if len(current) != len(desired):
        return False
    return all(
        left.tag == right.tag and left.tips == right.tips
        for left, right in zip(current, desired, strict=True)
    )


def converge(
    *,
    enabled: bool,
    read: Callable[[], tuple[Language, ...]] | None = None,
    write: Callable[[], process.Completed] | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Rewrite the language list when it differs from :data:`DESIRED`.

    Both boundaries are injected so the decision is testable off Windows.
    """
    if not enabled:
        return
    applied_read = (lambda: _read(report=report, stage=stage)) if read is None else read
    applied_write = (
        (lambda: _write(report=report, stage=stage)) if write is None else write
    )
    current = applied_read()
    if matches(current, DESIRED):
        _report(
            Level.NOTICE,
            "WinUserLanguageList already matches en-US + zh-Hant-HK Cangjie",
        )
        return
    completed = applied_write()
    if not completed.ok:
        raise RuntimeError(
            f"Set-WinUserLanguageList failed (exit {completed.returncode})"
        )
    _report(Level.NOTICE, "set WinUserLanguageList to en-US + zh-Hant-HK Cangjie")


def parse(document: JSON) -> tuple[Language, ...]:
    """Return the languages ``document`` describes.

    ``Get-WinUserLanguageList`` piped through ``ConvertTo-Json`` answers one
    object for a single entry and a list for several, so both shapes are read.

    Raises:
        TypeError: When an entry is not an object.
        ValueError: When an entry carries no language tag, so a malformed answer
            never reads as an empty list.
    """
    entries: Sequence[JSON] = (
        cast("Sequence[JSON]", document) if isinstance(document, list) else (document,)
    )
    languages: list[Language] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise TypeError(f"language entry is not an object: {entry!r}")
        record = dict(entry)
        tag = record.get("LanguageTag")
        if not isinstance(tag, str) or not tag:
            raise ValueError(f"language entry carries no LanguageTag: {entry!r}")
        raw_tips = record.get("InputMethodTips")
        tips: tuple[str, ...] = ()
        if isinstance(raw_tips, list):
            tips = tuple(item for item in raw_tips if isinstance(item, str))
        languages.append(Language(tag=tag, tips=tips))
    return tuple(languages)


def _read(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> tuple[Language, ...]:
    """Read the current list through PowerShell and parse it."""
    completed = _powershell(_READ_SCRIPT, report=report, stage=stage)
    if not completed.ok:
        raise RuntimeError(
            f"Get-WinUserLanguageList failed (exit {completed.returncode}): {completed.stderr}"
        )
    return parse(jsonio.loads(completed.stdout, source="Get-WinUserLanguageList"))


def _write(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> process.Completed:
    """Write the desired list through PowerShell."""
    return _powershell(_SET_SCRIPT, report=report, stage=stage)


def _powershell(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> process.Completed:
    """Run one PowerShell program and return its captured result."""
    return stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label=_LABEL,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
