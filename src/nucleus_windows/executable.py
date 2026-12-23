"""Locating a managed executable among ordered candidate paths.

Resolve takes a name and ordered candidates: the first candidate that exists
wins, and an empty or absent list is a named error rather than a silently missing
tool. The SOPS, GnuPG, OpenSSH, and prek lookups below build the ordered
candidates from the WinGet packages and the standard Windows install locations,
then resolve them through :func:`resolve`.
"""

import shutil
from collections.abc import Mapping
from pathlib import Path

from nucleus_windows import tooling

"""Public API of this module."""
__all__ = ("ExecutableError", "gpg", "prek", "resolve", "sops", "ssh_keygen")

"""The WinGet package directory that carries SOPS."""
_SOPS_PACKAGE = "SecretsOPerationS.SOPS_*"

"""The WinGet package directory that carries prek."""
_PREK_PACKAGE = "j178.Prek_*"


class ExecutableError(LookupError):
    """No candidate path for a named executable exists on disk."""


def resolve(name: str, candidates: tuple[str, ...]) -> str:
    """Return the first candidate that exists, or raise for ``name``.

    A blank candidate is skipped, so a caller may pass a conditional path without
    filtering it first.
    """
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise ExecutableError(f"Unable to resolve managed executable path for '{name}'.")


def sops(environ: Mapping[str, str]) -> str:
    """Return the resolved ``sops.exe``, preferring the WinGet package.

    The package directory leads because DSC installs SOPS there, and the path
    probe follows so a copy the user installed still resolves.
    """
    return resolve("sops", _sops_candidates(environ))


def gpg(environ: Mapping[str, str]) -> str:
    """Return the resolved ``gpg.exe``, trying both GnuPG install locations."""
    return resolve("gpg", _gpg_candidates(environ))


def ssh_keygen(environ: Mapping[str, str]) -> str:
    """Return the resolved ``ssh-keygen.exe``, the inbox OpenSSH client first."""
    return resolve("ssh-keygen", _ssh_keygen_candidates(environ))


def prek(environ: Mapping[str, str]) -> str:
    """Return the resolved prek, or an empty string when none is installed.

    WHY absence is empty: prek is optional on a host, so a host without it still
    applies and the hook step receives no ``--prek-exe``.
    """
    candidates = _prek_candidates(environ)
    if not candidates:
        return ""
    try:
        return resolve("prek", candidates)
    except ExecutableError:
        # WHY empty: a candidates entry that vanished is the same documented
        # not-installed answer as an empty list, never a failed apply.
        return ""


def _sops_candidates(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return the SOPS locations, the WinGet install first."""
    return _existing(
        tooling.winget_package_file(_SOPS_PACKAGE, "sops.exe", environ),
        shutil.which("sops.exe"),
    )


def _ssh_keygen_candidates(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return the OpenSSH client locations, the inbox client first."""
    locations = (
        Path(_required_environment(environ, "SystemRoot"))
        / "System32"
        / "OpenSSH"
        / "ssh-keygen.exe",
        Path(_required_environment(environ, "ProgramFiles"))
        / "Git"
        / "usr"
        / "bin"
        / "ssh-keygen.exe",
        shutil.which("ssh-keygen.exe"),
    )
    return tuple(str(location) for location in locations if bool(location))


def _gpg_candidates(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return the GnuPG locations, the 32-bit install directory included.

    WHY a missing variable is skipped: each entry names a directory that may not
    exist on this host, so an absent ``ProgramFiles(x86)`` removes a location
    rather than a value the apply needs.
    """
    locations = (
        _under(environ, ("ProgramFiles",), "GnuPG", "bin", "gpg.exe"),
        _under(environ, ("ProgramFiles(x86)",), "GnuPG", "bin", "gpg.exe"),
        shutil.which("gpg.exe"),
    )
    return tuple(str(location) for location in locations if bool(location))


def _prek_candidates(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return the prek locations, a bundled WinGet executable first."""
    package = tooling.newest_winget_package(_PREK_PACKAGE, environ)
    bundled = sorted(package.rglob("prek*.exe")) if package is not None else []
    return _existing(
        str(bundled[0]) if bundled else "",
        shutil.which("prek.exe"),
        shutil.which("prek"),
    )


def _existing(*candidates: str | None) -> tuple[str, ...]:
    """Return the candidates that resolved to a non-empty path."""
    return tuple(candidate for candidate in candidates if bool(candidate))


def _under(
    environ: Mapping[str, str], variables: tuple[str, ...], *parts: str
) -> Path | None:
    """Return the path ``parts`` name below the first set ``variables`` entry."""
    for name in variables:
        value = environ.get(name, "")
        if value.strip():
            return Path(value).joinpath(*parts)
    return None


def _required_environment(environ: Mapping[str, str], name: str) -> str:
    """Return ``environ[name]``, refusing to invent a value."""
    value = environ.get(name, "")
    if not value.strip():
        raise ExecutableError(f"{name} is unset; the Windows apply needs it")
    return value
