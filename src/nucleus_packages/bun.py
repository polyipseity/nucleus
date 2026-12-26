"""Converging the declarative bun global package set."""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, stream
from nucleus.core.jsonio import JSON
from nucleus_packages import console, locks, tools

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "bun"

"""The lockfile section holding the global package pins."""
_SECTION = "bun"

"""The argument list every caller must satisfy."""
_USAGE = (
    "usage: install-bun-packages <jq> <bun> <awk> <node-gyp> <python3> <make> "
    "<desired-json>"
)


def run(argv: Sequence[str]) -> int:
    """Install the desired global packages and remove everything else.

    Positional contract: ``<jq> <bun> <awk> <node-gyp> <python3> <make>
    <desired-json>``. ``jq`` and ``awk`` stay in the list so Nix keeps passing the
    same argv; the JSON documents are read here.

    WHY the node-gyp toolchain arguments: allowlisted packages run lifecycle
    scripts, and bun synthesises a ``node-gyp rebuild`` for a native dependency
    whose prebuild metadata it ignores. Activation's PATH carries neither a Python
    interpreter nor make, so gyp's find-python step would abort the whole run.
    """
    if len(argv) != 7:
        console.error(_USAGE, label=_LABEL)
    bun, node_gyp, python3, make = argv[1], argv[3], argv[4], argv[5]
    environment = _environment(bun, node_gyp, python3, make)
    _require(bun, "cannot install bun global packages")
    _require(node_gyp, "cannot rebuild native dependencies of allowlisted bun packages")
    _require(python3, "node-gyp requires a Python interpreter")
    _require(make, "node-gyp requires make")
    # WHY both variables: node-gyp is pointed at the store wrapper rather than
    # letting bun fetch its own, and at the store's Python rather than searching
    # PATH where an interpreter may be stdlib-less or absent. The nixpkgs wrapper
    # already exports npm_config_nodedir, so no headers are downloaded.
    environment["npm_config_node_gyp"] = node_gyp
    environment["npm_config_python"] = python3
    paths = locks.discover()
    document = locks.read(paths.lockfile)
    allowlist = locks.read(paths.allowlist)
    wanted = _desired(argv[6])
    binaries = dict(wanted)
    recorded = _recorded()
    to_remove = [name for name in recorded if name not in binaries]
    to_install = [
        name
        for name in binaries
        if _needs_install(name, binaries[name], recorded, document)
    ]
    _remove(bun, environment, to_remove)
    _install(bun, environment, to_install, binaries, document, allowlist)
    return 0


def _environment(bun: str, node_gyp: str, python3: str, make: str) -> dict[str, str]:
    """Return the child environment with every tool's directory on ``PATH``.

    WHY: bun must be callable, and the lifecycle-script children resolve
    ``python3`` and ``make`` through ``PATH`` rather than through the variables
    below.
    """
    directories = (bun, node_gyp, python3, make)
    path = os.pathsep.join(
        [*(str(Path(tool).parent) for tool in directories), os.environ["PATH"]]
    )
    return {**os.environ, "PATH": path}


def _require(path: str, reason: str) -> None:
    """Report ``path`` as missing unless it is an executable file."""
    if not tools.executable(path):
        console.error(f"{path} not found in nix store; {reason}", label=_LABEL)


def _desired(document: str) -> list[tuple[str, str]]:
    """Return the desired packages with the binary each one installs.

    The binary is the entry's ``binary`` when it names one and the unscoped
    package basename otherwise, because a global install links an unscoped binary
    into ``~/.bun/bin``.
    """
    try:
        entries = locks.desired_entries(document)
    except (TypeError, ValueError) as error:
        console.error(
            f"could not parse the desired bun package list: {error}", label=_LABEL
        )
    wanted: list[tuple[str, str]] = []
    for entry in entries:
        name = locks.text(entry, "name")
        if not name:
            console.error(
                "the desired bun package list names a package without a name",
                label=_LABEL,
            )
        binary = locks.text(entry, "binary") or name.rsplit("/", 1)[-1]
        wanted.append((name, binary))
    return wanted


def _recorded() -> dict[str, str]:
    """Return the global packages bun records, keyed to their recorded version.

    WHY a malformed record reads as empty: a partially written ``package.json``
    then re-installs the desired set on this run, which is safe, and the install
    rewrites the file anyway.
    """
    record = Path.home() / ".bun" / "install" / "global" / "package.json"
    if not record.is_file():
        return {}
    try:
        document = locks.object_of(jsonio.read(record))
    except OSError, ValueError:
        return {}
    if document is None:
        return {}
    dependencies = locks.object_of(document.get("dependencies")) or {}
    return {
        name: value if isinstance(value, str) else ""
        for name, value in dependencies.items()
    }


def _needs_install(
    name: str, binary: str, recorded: Mapping[str, str], document: JSON | None
) -> bool:
    """Return whether ``name`` is missing, has no binary, or drifts from the pin."""
    if name not in recorded:
        return True
    if not _binary_present(binary):
        return True
    version, _, rev = locks.pin_fields(locks.pin(document, _SECTION, name))
    pin = version or rev
    return bool(pin) and recorded[name] != pin


def _bin_dir() -> Path:
    """Return the directory bun links a global package's binaries into."""
    return Path.home() / ".bun" / "bin"


def _binary_present(binary: str) -> bool:
    """Return whether ``binary`` is linked into bun's global binary directory.

    WHY the ``.cmd`` shim: a Windows install links the command shim beside the
    bare name, and only one of the two exists there.
    """
    return (_bin_dir() / binary).is_file() or (_bin_dir() / f"{binary}.cmd").is_file()


def _remove(bun: str, environment: Mapping[str, str], packages: Sequence[str]) -> None:
    """Uninstall every package the desired set no longer names."""
    for name in packages:
        console.say(f"removing {name}", label=_LABEL)
        completed = stream.run(
            (bun, "remove", "-g", name),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=environment,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'{bun} remove -g {name}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )


def _install(
    bun: str,
    environment: Mapping[str, str],
    packages: Sequence[str],
    binaries: Mapping[str, str],
    document: JSON | None,
    allowlist: JSON | None,
) -> None:
    """Install every package the desired set names but the host lacks."""
    for name in packages:
        spec = _spec(name, document)
        console.say(f"installing {spec}", label=_LABEL)
        # WHY the linker flag: the machine-wide bunfig.toml sets
        # `install.linker = "isolated"`, and bun then links a global package's
        # binaries only into the global node_modules/.bin, leaving
        # $BUN_INSTALL/bin empty so the CLI never reaches PATH
        # (oven-sh/bun#30450). Global installs are pinned back to the hoisted
        # linker, which is where the binary check below expects them.
        arguments = [bun, "install", "-g", "--linker", "hoisted"]
        if _allows(allowlist, name):
            console.say(
                f"{name}: lifecycle scripts allowed (in lifecycle-allowlist)",
                label=_LABEL,
            )
        else:
            arguments.append("--ignore-scripts")
        arguments.append(spec)
        completed = stream.run(
            arguments,
            display=stream.Display.LIVE,
            label=_LABEL,
            env=environment,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'{' '.join(arguments)}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )
        binary = binaries[name]
        if not _binary_present(binary):
            console.error(
                f"{name} installed but binary '{binary}' not found in '{_bin_dir()}'",
                label=_LABEL,
            )
        console.say(f"{name} installed successfully", label=_LABEL)


def _allows(allowlist: JSON | None, name: str) -> bool:
    """Return whether ``name`` may run its install lifecycle scripts.

    WHY a malformed allowlist allows nothing: an unparsed allowlist must not turn
    on script execution.
    """
    return isinstance(allowlist, Mapping) and name in allowlist


def _spec(name: str, document: JSON | None) -> str:
    """Return the bun install spec for ``name``, pinned when the lockfile says so."""
    version, source, rev = locks.pin_fields(locks.pin(document, _SECTION, name))
    if version:
        return f"{name}@{version}"
    if source and rev:
        return f"git+{source}#{rev}"
    return name
