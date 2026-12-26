"""QtPass's settings, written into each managed user's own registry hive.

The settings are read from ``qtpass.json`` in the user's overlay, with
``gpgExecutable`` pinned to the managed GnuPG install, then written into
``Software\\IJHack\\QtPass`` below that user's hive. The hive is resolved by
SID, loading ``NTUSER.DAT`` only when the profile is not already loaded, and
unloaded again in a ``finally``.

A boolean or integer becomes a DWORD and a string becomes a string, and anything
else is an error rather than a coerced value. The registry itself is the
boundary.
"""

import shutil
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import jsonio, output, process, stream, user_overlay
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("QtPassError", "RegistryValue", "converge", "settings")

"""The command every reported line carries."""
_LABEL = "qtpass"

"""The overlay config name the settings are resolved from."""
_CONFIG = "qtpass"

"""The file below that config the settings live in."""
_RELATIVE = "qtpass.json"

"""The registry key QtPass reads, below the user's hive."""
_KEY = "Software\\IJHack\\QtPass"

"""The key the desired settings pin, which the shared file cannot carry.

The shared ``qtpass.json`` is also deployed on POSIX, where a store path is the
right answer, so the Windows executable is resolved here instead.
"""
_GPG_SETTING = "gpgExecutable"


class QtPassError(RuntimeError):
    """A setting could not be written, so the apply step stops."""


@dataclass(frozen=True, slots=True)
class RegistryValue:
    """One setting, with the registry type it becomes."""

    name: str
    """The value name QtPass reads."""

    value: str | int
    """The value itself: a string, or an integer for a DWORD."""

    kind: str
    """``dword`` or ``string``, the registry type the value is written as."""


def settings(
    user: str, repo_root: Path, *, gpg_executable: str
) -> tuple[RegistryValue, ...]:
    """Return the settings to write for ``user``, ordered by name.

    ``gpgExecutable`` is overwritten rather than trusted from the overlay.

    Raises:
        QtPassError: When the settings file is not an object, or a value is of a
            type the registry cannot carry, because a coerced value would silently
            differ from what the overlay declares.
    """
    path = user_overlay.resolve_user_config_file(user, _CONFIG, _RELATIVE, repo_root)
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        raise QtPassError(f"QtPass settings are not an object: {path}")
    declared = dict(document)
    declared[_GPG_SETTING] = gpg_executable
    values: list[RegistryValue] = []
    for name in sorted(declared):
        values.append(_value(name, declared[name]))
    return tuple(values)


def _value(name: str, raw: JSON) -> RegistryValue:
    """Return one setting as the registry type its value demands.

    Raises:
        QtPassError: When ``raw`` is a type the registry cannot carry. A boolean
            becomes a DWORD.
    """
    if isinstance(raw, bool):
        return RegistryValue(name=name, value=int(raw), kind="dword")
    if isinstance(raw, int):
        return RegistryValue(name=name, value=raw, kind="dword")
    if isinstance(raw, str):
        return RegistryValue(name=name, value=raw, kind="string")
    raise QtPassError(
        f"QtPass setting {name!r} has unsupported type {type(raw).__name__}"
    )


def converge(
    users: Iterable[Mapping[str, JSON]],
    repo_root: Path,
    *,
    enabled: bool,
    gpg_executable: Callable[[], str] | None = None,
    write: Callable[[str, Sequence[RegistryValue]], None] | None = None,
    remove: Callable[[str, Sequence[str]], None] | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write or remove each user's QtPass settings.

    ``write`` and ``remove`` take the username and the values, so the registry
    plumbing stays at the boundary and the shape stays testable.

    Raises:
        QtPassError: When a user record carries no home directory or name, because
            its hive could not be located.
    """
    applied_gpg = _gpg_executable if gpg_executable is None else gpg_executable
    applied_write = (
        (lambda user, values: _write(user, values, report=report, stage=stage))
        if write is None
        else write
    )
    applied_remove = (
        (lambda user, names: _remove(user, names, report=report, stage=stage))
        if remove is None
        else remove
    )
    if not enabled:
        for record in users:
            user = _required(record, "name")
            declared = settings(user, repo_root, gpg_executable=applied_gpg())
            applied_remove(user, [value.name for value in declared])
            _report(Level.NOTICE, f"QtPass settings cleanup complete for {user}.")
        return
    for record in users:
        user = _required(record, "name")
        _required(record, "homeDirectory")
        declared = settings(user, repo_root, gpg_executable=applied_gpg())
        applied_write(user, declared)
        _report(Level.NOTICE, f"QtPass settings synced for {user}.")


def _required(record: Mapping[str, JSON], key: str) -> str:
    """Return ``record[key]`` as a non-empty string.

    Raises:
        QtPassError: When the key is absent, not a string, or blank, because the
            registry hive cannot be located without it.
    """
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise QtPassError(f"a user record carries no {key}")
    return value


def _gpg_executable() -> str:
    """Return the managed GnuPG executable, or the conventional install path.

    A host without GnuPG on PATH still gets the path QtPass expects, and QtPass
    reports a genuinely missing binary itself.
    """
    for name in ("gpg.exe", "gpg"):
        found = _which(name)
        if found is not None:
            return found
    return "C:\\Program Files\\GnuPG\\bin\\gpg.exe"


def _which(name: str) -> str | None:
    """Return the first PATH entry holding ``name``, or ``None``."""
    return shutil.which(name)


def _write(
    user: str,
    values: Sequence[RegistryValue],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write every value below the user's QtPass key."""
    _powershell(_write_script(user, values), report=report, stage=stage)


def _remove(
    user: str,
    names: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Remove the named values, and the key itself once it holds nothing else."""
    _powershell(_remove_script(user, names), report=report, stage=stage)


def _write_script(user: str, values: Sequence[RegistryValue]) -> str:
    """Return the program that writes ``values`` into ``user``'s key."""
    statements = [
        "New-Item -Path $key -Force > $null",
    ]
    for value in values:
        kind = "DWord" if value.kind == "dword" else "String"
        rendered = (
            str(value.value)
            if value.kind == "dword"
            else "'" + str(value.value).replace("'", "''") + "'"
        )
        statements.append(
            f"New-ItemProperty -LiteralPath $key -Name '{value.name}' "
            f"-PropertyType {kind} -Value {rendered} -Force > $null"
        )
    return _hive_program(user, statements)


def _remove_script(user: str, names: Sequence[str]) -> str:
    """Return the program that removes ``names`` from ``user``'s key."""
    statements = ["if (Test-Path -LiteralPath $key) {"]
    for name in names:
        statements.append(
            f"Remove-ItemProperty -LiteralPath $key -Name '{name}' "
            "-ErrorAction SilentlyContinue"
        )
    statements.append(
        "if (@((Get-Item -LiteralPath $key).Property).Count -eq 0) "
        "{ Remove-Item -LiteralPath $key -Force } }"
    )
    return _hive_program(user, statements)


def _hive_program(user: str, body: Sequence[str]) -> str:
    """Return a program that runs ``body`` against ``user``'s hive, then unloads.

    A hive this step loaded is unloaded in a ``finally``, so a failed write never
    leaves ``NTUSER.DAT`` locked. A hive the profile already had loaded is left
    loaded.
    """
    return "; ".join(
        [
            "$ErrorActionPreference = 'Stop'",
            (
                "$profile = Get-CimInstance -ClassName Win32_UserProfile | "
                f"Where-Object {{ $_.LocalPath -like '*{user}' }} | Select-Object -First 1"
            ),
            (
                "if ($null -eq $profile -or -not $profile.SID) "
                "{ throw 'Unable to resolve a user profile SID' }"
            ),
            '$root = "Registry::HKEY_USERS\\$($profile.SID)"',
            "$loaded = $false",
            "if (-not (Test-Path -LiteralPath $root)) {",
            "$path = Join-Path -Path $profile.LocalPath -ChildPath 'NTUSER.DAT'",
            (
                "if (-not (Test-Path -LiteralPath $path -PathType Leaf)) "
                '{ throw "user hive file not found at $path" }'
            ),
            f"$temp = 'NUCLEUS_QTPASS_{user}_' + $PID",
            '& reg.exe load "HKU\\$temp" "$path" > $null',
            "if ($LASTEXITCODE -ne 0) { throw 'Failed to load the registry hive' }",
            "$loaded = $true",
            '$root = "Registry::HKEY_USERS\\$temp"',
            "}",
            f'$key = "$root\\{_KEY}"',
            "try {",
            *body,
            "} finally {",
            (
                'if ($loaded) { & reg.exe unload "HKU\\$temp" > $null; '
                "if ($LASTEXITCODE -ne 0) "
                "{ throw 'Failed to unload the temporary registry hive' } }"
            ),
            "}",
        ]
    )


def _powershell(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Run one PowerShell program and fail loudly on a non-zero exit."""
    completed = stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise QtPassError(
            f"registry update failed (exit {completed.returncode}): {completed.stderr}"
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
