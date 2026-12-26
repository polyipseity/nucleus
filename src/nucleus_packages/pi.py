"""Converging the declarative pi package set, and patching pi-subagents for Nix."""

import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, process, stream
from nucleus.core.jsonio import JSON
from nucleus_packages import console, locks, tools

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "pi"

"""The lockfile section holding the package pins."""
_SECTION = "pi"

"""The argument list every caller must satisfy."""
_USAGE = "usage: install-pi-packages <jq> <pi> <awk> <sed> <desired-json> <bun-bin-dir>"

"""Pi's settings file, below the home directory."""
_SETTINGS = Path(".pi", "agent", "settings.json")

"""The record of what pi installed, below the home directory."""
_RECORD = Path(".pi", "agent", "npm", "package.json")

"""The installed pi-subagents extension, below the home directory."""
_EXTENSION = Path(".pi", "agent", "npm", "node_modules", "pi-subagents")

"""The trailing version of a pinned spec, which an ``@`` inside a scope keeps out of."""
_VERSION = re.compile(r"@[^/@]*$")

"""The aliases file the first pi-subagents patch rewrites."""
_ALIASES = _EXTENSION / "src" / "runs" / "background" / "runner-aliases.ts"

"""The header the first patch replaces.

WHY the dots are regex wildcards: the upstream sentence marks its possessive with
an apostrophe, and ``.`` matches any character, so the pattern matches either
apostrophe form.
"""
_ALIASES_HEADER = re.compile(
    r"Only Pi 0.85.0.s missing server exports may come from this extension."
)

"""The header the first patch writes in its place."""
_ALIASES_HEADER_NEW = (
    "Supplement any missing host peer from the extension own node_modules "
    "(bun-hoisted packages invisible from the Nix store path)."
)

"""The version gate whose presence marks the aliases file the first patch knows."""
_ALIASES_MARKER = 'readManifest(piPackageRoot)?.version === "0.85.0"'

"""The first line, counting from one, the first patch deletes."""
_ALIASES_FIRST_DELETED = 133

"""The last line, counting from one, the first patch deletes."""
_ALIASES_LAST_DELETED = 147

"""The supplement fallback the first patch writes, tab-indented to match the file."""
_SUPPLEMENT_BLOCK = (
    "\t\t// Supplement missing host peers from the extension own node_modules.\n"
    "\t\t// Covers packages hoisted by bun that are invisible from the Nix store"
    " path.\n"
    "\t\tif (!target || !fs.existsSync(target)) {\n"
    "\t\t\tconst localDir = findHostPeerPackageDir(extensionRoot, pkg);\n"
    "\t\t\tif (localDir) {\n"
    "\t\t\t\tconst localTarget = resolvePackageSubpath(localDir, subpath);\n"
    "\t\t\t\tif (localTarget && fs.existsSync(localTarget)) {\n"
    "\t\t\t\t\ttarget = localTarget;\n"
    "\t\t\t\t\tsupplemental.push(specifier);\n"
    "\t\t\t\t}\n"
    "\t\t\t}\n"
    "\t\t}\n"
)

"""The preload file the second pi-subagents patch rewrites."""
_PRELOAD = _EXTENSION / "runner-server-preload.mjs"

"""The condition whose presence marks the preload file the second patch knows."""
_PRELOAD_MARKER = 'specifier === "@earendil-works/pi-server"'

"""The pi-server-only interceptor the second patch replaces."""
_PRELOAD_GUARD_OLD = (
    'if (specifier === "@earendil-works/pi-server" || '
    'specifier === "@earendil-works/pi-server/unix") {'
)

"""The interceptor the second patch writes in its place."""
_PRELOAD_GUARD_NEW = "if (aliases[specifier]) {"

"""The preload header the second patch replaces, with the same wildcard dots."""
_PRELOAD_HEADER = re.compile(
    r"Only loaded when the parent supplies Pi 0.85.0.s missing server exports."
)

"""The preload header the second patch writes in its place."""
_PRELOAD_HEADER_NEW = (
    "Intercept all supplemented host peer specifiers via the JITI_ALIAS map."
)


def run(argv: Sequence[str]) -> int:
    """Install the desired packages, remove the rest, and patch pi-subagents.

    Positional contract: ``<jq> <pi> <awk> <sed> <desired-json> <bun-bin-dir>``.
    ``jq`` and ``awk`` stay in the list so Nix keeps passing the same argv; the
    JSON documents are read here.
    """
    if len(argv) != 6:
        console.error(_USAGE, label=_LABEL)
    pi_binary, bun_dir = argv[1], argv[5]
    environment = _environment(pi_binary, bun_dir, argv[3])
    if not tools.executable(pi_binary):
        console.error(
            f"{pi_binary} not found in nix store; cannot install pi packages",
            label=_LABEL,
        )
    _require_bun(bun_dir, environment)
    document = locks.read(locks.discover().lockfile)
    wanted = _desired(argv[4])
    present, versions = _installed()
    to_remove = [name for name in present if name not in wanted]
    to_install = [
        name for name in wanted if _needs_install(name, present, versions, document)
    ]
    _remove(pi_binary, environment, to_remove)
    _install(pi_binary, environment, to_install, document)
    _patch_subagents()
    return 0


def _environment(pi_binary: str, bun_dir: str, sed: str) -> dict[str, str]:
    """Return the child environment pi runs with.

    WHY bun's directory rather than the binary: pi spawns the bare command ``bun``
    for every ``npm:`` install (``npmCommand`` in ``src/users/default/pi/
    settings.json``), so bun has to be resolvable through ``PATH``.

    WHY sed's directory: the activation PATH does not provide a bare ``sed``; the
    argument stays in the contract for the callers that pass it.
    """
    path = os.pathsep.join(
        (
            str(Path(pi_binary).parent),
            bun_dir,
            str(Path(sed).parent),
            os.environ["PATH"],
        )
    )
    return {**os.environ, "PATH": path}


def _require_bun(bun_dir: str, environment: Mapping[str, str]) -> None:
    """Report a bun that cannot run, which every ``npm:`` install needs."""
    completed: process.Completed | None
    try:
        completed = stream.run(
            (str(Path(bun_dir) / "bun"), "--version"),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=environment,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        )
    except OSError:
        completed = None
    if completed is None or not completed.ok:
        console.error(
            f"{bun_dir}/bun is not runnable; pi spawns 'bun' for npm-installs",
            label=_LABEL,
        )


def _desired(document: str) -> list[str]:
    """Return the packages the desired list names."""
    try:
        entries = locks.desired_entries(document)
    except (TypeError, ValueError) as error:
        console.error(
            f"could not parse the desired pi package list: {error}", label=_LABEL
        )
    wanted: list[str] = []
    for entry in entries:
        name = locks.text(entry, "name")
        if not name:
            console.error(
                "the desired pi package list names a package without a name",
                label=_LABEL,
            )
        wanted.append(name)
    return wanted


def _installed() -> tuple[list[str], dict[str, str]]:
    """Return the packages pi records, in install order, and their versions.

    The sources are ``settings.json``, whose specs read ``npm:@scope/pkg@1.2.3``,
    and the install record in ``npm/package.json``. A directory listing is not a
    source, because the npm tree also holds ``node_modules``.
    """
    home = Path.home()
    names: list[str] = []
    settings = home / _SETTINGS
    if settings.is_file():
        document = locks.object_of(
            _read(settings, "could not parse the pi package registry")
        )
        packages = document.get("packages") if document is not None else None
        if isinstance(packages, list):
            names.extend(_bare(spec) for spec in packages if isinstance(spec, str))
    versions: dict[str, str] = {}
    record = home / _RECORD
    if record.is_file():
        document = locks.object_of(
            _read(record, "could not parse the pi install record")
        )
        dependencies = document.get("dependencies") if document is not None else None
        for name, value in (locks.object_of(dependencies) or {}).items():
            names.append(name)
            versions[name] = value if isinstance(value, str) else ""
    # WHY the deduplication: a package can appear in both records.
    return (list(dict.fromkeys(names)), versions)


def _read(path: Path, failure: str) -> JSON:
    """Return the parsed JSON at ``path``, or report ``failure`` naming it."""
    try:
        return jsonio.read(path)
    except (OSError, ValueError) as error:
        console.error(f"{failure}: {path}: {error}", label=_LABEL)


def _bare(spec: str) -> str:
    """Return the package name a pi spec names, without the npm scheme or version.

    A scoped name keeps its leading ``@``, because the version suffix only matches
    an ``@`` that no ``/`` follows.
    """
    return _VERSION.sub("", spec.removeprefix("npm:"))


def _needs_install(
    name: str,
    present: Sequence[str],
    versions: Mapping[str, str],
    document: JSON | None,
) -> bool:
    """Return whether ``name`` is missing or drifts from its lockfile pin."""
    if name not in present:
        return True
    version, source, rev = locks.pin_fields(locks.pin(document, _SECTION, name))
    recorded = versions.get(name)
    if version:
        return recorded != version
    if source and rev:
        # WHY a substring: a git install records no comparable version, so the
        # pinned revision only has to appear in the recorded value.
        return recorded is None or rev not in recorded
    return False


def _remove(
    pi_binary: str, environment: Mapping[str, str], names: Sequence[str]
) -> None:
    """Remove every package the desired list no longer names.

    Removal is zap-style, mirroring Homebrew: anything installed but absent from
    the desired set goes, however it was installed.
    """
    for name in names:
        console.say(f"removing {name}", label=_LABEL)
        completed = stream.run(
            (pi_binary, "remove", f"npm:{name}"),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=environment,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'{pi_binary} remove npm:{name}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )


def _install(
    pi_binary: str,
    environment: Mapping[str, str],
    names: Sequence[str],
    document: JSON | None,
) -> None:
    """Install every package that is absent or drifts from its pin."""
    for name in names:
        spec = _spec(name, document)
        console.say(f"installing {spec}", label=_LABEL)
        completed = stream.run(
            (pi_binary, "install", spec, "--no-approve"),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=environment,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'{pi_binary} install {spec}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )
        console.say(f"{name} installed successfully", label=_LABEL)


def _spec(name: str, document: JSON | None) -> str:
    """Return the pi install spec for ``name``, pinned when the lockfile says so.

    A revision pin takes pi's git source form ``git:<url>#<rev>``. WHY the
    prefix is stripped: pi rejects ``git+<url>``, and the lockfile records the
    pip-style spelling other installers use.
    """
    version, source, rev = locks.pin_fields(locks.pin(document, _SECTION, name))
    if version:
        return f"npm:{name}@{version}"
    if source and rev:
        return f"git:{source.removeprefix('git+')}#{rev}"
    return f"npm:{name}"


def _patch_subagents() -> None:
    """Patch pi-subagents for Nix-store compatibility.

    A Nix package root lives in the read-only /nix/store, where bun's hoisted peer
    dependencies (@earendil-works/chord, @earendil-works/pi-server) are invisible
    to the extension's findHostPeerPackageDir upward walk. Two patches widen the
    supplement fallback and the ESM hook from the pi-server-only form they shipped
    in to any missing specifier. Each is idempotent: a marker is checked before
    the rewrite, so a second activation changes nothing.
    """
    _patch_aliases()
    _patch_preload()


def _patch_aliases() -> None:
    """Widen the supplement fallback in ``runner-aliases.ts``, once."""
    path = Path.home() / _ALIASES
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    if _ALIASES_MARKER not in text:
        return
    lines = text.splitlines(keepends=True)
    # WHY the length guard: the replacement targets a fixed line range, which
    # exists only in the 0.85.0 layout the marker above identifies. A file that
    # has the marker but not the range must be left alone rather than rewritten
    # around whatever now sits at those lines.
    if len(lines) < _ALIASES_LAST_DELETED:
        return
    patched = (
        "".join(lines[: _ALIASES_FIRST_DELETED - 1])
        + _SUPPLEMENT_BLOCK
        + "".join(lines[_ALIASES_LAST_DELETED:])
    )
    path.write_text(_ALIASES_HEADER.sub(_ALIASES_HEADER_NEW, patched), encoding="utf-8")
    console.say("patched runner-aliases.ts — widened supplement fallback", label=_LABEL)


def _patch_preload() -> None:
    """Generalise the interceptor in ``runner-server-preload.mjs``, once."""
    path = Path.home() / _PRELOAD
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    if _PRELOAD_MARKER not in text:
        return
    patched = text.replace(_PRELOAD_GUARD_OLD, _PRELOAD_GUARD_NEW)
    patched = _PRELOAD_HEADER.sub(_PRELOAD_HEADER_NEW, patched)
    path.write_text(patched, encoding="utf-8")
    console.say(
        "patched runner-server-preload.mjs — generalised interceptor", label=_LABEL
    )
