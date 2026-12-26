"""The installed-version probes behind ``update lockfile --verify-installed``.

Each probe compares one pinned section against what this host actually has
installed, scoped to the packages ``src/nucleus_packages/desired.json`` says the
host manages, so a Windows-only pin never reports drift on macOS. Hard pins
fail the run; suggestion sections, VCS pins, and editor extensions only warn.
Nothing here writes.
"""

import base64
import binascii
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, process, stream
from nucleus_update import console, context, document

"""Public API of this module."""
__all__ = ("run",)

"""The label every installed-version probe line carries."""
_LABEL = "update"

"""The package registry that scopes every probe to this host."""
_DESIRED = Path("src") / "nucleus_packages" / "desired.json"

"""The lockfile the probes read, relative to the checkout."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The bun global package file one probe reads."""
_BUN_GLOBAL = Path(".bun") / "install" / "global" / "package.json"

"""The deployed models every model probe hashes."""
_MODELS = Path("models")

"""The superpowers plugin symlink one probe checks."""
_SUPERPOWERS = Path("plugins") / "superpowers"

"""The suggestions section name every warn-only probe reads."""
_SUGGESTIONS = "suggestions"


def run(root: Path, host: str) -> int:
    """Probe every pinned section and return the verdict."""
    try:
        document_data = jsonio.read(root / _LOCKFILE)
    except OSError, ValueError:
        console.error_line("lockfile.json could not be read")
        return 1
    lockfile = document.as_object(document_data)
    if lockfile is None:
        console.error_line("lockfile.json could not be read")
        return 1
    desired = _desired(root, host)
    failures = 0
    failures += _bun(lockfile, desired)
    failures += _uv(lockfile, desired)
    failures += _cargo_binstall(lockfile, desired)
    failures += _rustup(lockfile)
    failures += _psgallery(lockfile)
    failures += _superpowers(lockfile)
    failures += _model(lockfile, "deepfilternet", "deepfilternet")
    failures += _model(lockfile, "whisper", "whisper")
    _opencode(lockfile)
    _extensions(lockfile, "vscode")
    _extensions(lockfile, "cursor")
    _suggestions(lockfile)
    if failures > 0:
        console.error_line(
            f"lockfile verification found {failures} pinned section(s) with version drift"
        )
        return 1
    console.say("lockfile verification: all applicable pinned sections match")
    return 0


def _desired(root: Path, host: str) -> Mapping[str, tuple[str, ...]]:
    """Return the package names ``desired.json`` declares for ``host``, per section."""
    path = root / _DESIRED
    if not path.is_file():
        console.error(f"desired package registry not found at {_DESIRED}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise console.UpdateError(
            f"desired package registry could not be read: {_DESIRED}: {error}"
        ) from error
    try:
        parsed = jsonio.loads(text, source=str(_DESIRED))
    except ValueError as error:
        raise console.UpdateError(
            f"desired package registry is malformed: {_DESIRED}"
        ) from error
    body = document.as_object(parsed)
    if body is None:
        raise console.UpdateError(f"desired package registry is malformed: {_DESIRED}")
    desired: dict[str, tuple[str, ...]] = {}
    for section, value in body.items():
        if section == "$schema":
            continue
        entries = document.member(value, host)
        names: list[str] = []
        if isinstance(entries, list):
            for entry in entries:
                name = document.member(entry, "name")
                if isinstance(name, str):
                    names.append(name)
        desired[section] = tuple(names)
    return desired


def _scoped(
    lockfile: document.Object,
    desired: Mapping[str, tuple[str, ...]],
    section: str,
) -> tuple[str, ...]:
    """Return the lockfile keys of ``section`` that this host manages."""
    pins = document.as_object(lockfile.get(section))
    if pins is None:
        return ()
    declared = desired.get(section, ())
    return tuple(key for key in pins if key in declared)


def _bun(lockfile: document.Object, desired: Mapping[str, tuple[str, ...]]) -> int:
    """Compare bun global pins against the global package file."""
    if not context.available("bun"):
        console.say("not installed; skipping enforcement", label="bun")
        return 0
    global_json = Path.home() / _BUN_GLOBAL
    if not global_json.is_file():
        console.say("no global package.json; skipping", label="bun")
        return 0
    dependencies: document.Object = {}
    try:
        installed = jsonio.read(global_json)
    except OSError, ValueError:
        installed = None
    found = document.as_object(document.member(installed, "dependencies"))
    if found is not None:
        dependencies = found
    pins = document.as_object(lockfile.get("bun"))
    if pins is None:
        return 0
    failures = 0
    for package in _scoped(lockfile, desired, "bun"):
        value = pins.get(package)
        pin = document.as_text(value)
        if not pin:
            continue
        if isinstance(value, Mapping):
            console.say(
                f"{package}: VCS-pinned (rev) — not version-verifiable, skipping",
                label="bun",
            )
            continue
        installed_version = document.as_text(dependencies.get(package))
        if not installed_version:
            console.error_line(f"bun.{package}: expected {pin}, not installed")
            failures += 1
        elif installed_version != pin:
            console.error_line(
                f"bun.{package}: expected {pin}, installed {installed_version}"
            )
            failures += 1
    return failures


def _uv(lockfile: document.Object, desired: Mapping[str, tuple[str, ...]]) -> int:
    """Compare uv tool pins against ``uv tool list`` and the PEP 610 records."""
    if not context.available("uv"):
        console.say("not installed; skipping enforcement", label="uv")
        return 0
    listed = _run(("uv", "tool", "list")).stdout
    if not listed:
        console.say("no tools installed; skipping", label="uv")
        return 0
    pins = document.as_object(lockfile.get("uv"))
    if pins is None:
        return 0
    failures = 0
    for tool in _scoped(lockfile, desired, "uv"):
        value = pins.get(tool)
        pin = document.as_text(value)
        if not pin:
            continue
        if isinstance(value, Mapping):
            revision = document.as_text(document.member(value, "rev"))
            if not revision:
                console.error_line(
                    f"uv.{tool}: pin has no rev; cannot verify the installed revision"
                )
                failures += 1
                continue
            commit = _uv_commit(tool)
            if not commit:
                console.error_line(
                    f"uv.{tool}: expected revision {revision}, no install record"
                )
                failures += 1
            elif commit != revision:
                console.error_line(
                    f"uv.{tool}: expected revision {revision}, installed {commit}"
                )
                failures += 1
            continue
        installed_version = _uv_version(listed, tool)
        if not installed_version:
            console.error_line(f"uv.{tool}: expected {pin}, not installed")
            failures += 1
        elif installed_version != pin:
            console.error_line(
                f"uv.{tool}: expected {pin}, installed {installed_version}"
            )
            failures += 1
    return failures


def _uv_version(listed: str, tool: str) -> str:
    """Return the version ``uv tool list`` printed for ``tool``, or ``""``."""
    for line in listed.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == tool:
            return fields[1].removeprefix("v")
    return ""


def _uv_commit(tool: str) -> str:
    """Return the commit uv recorded for ``tool``, or ``""`` when absent."""
    override = os.environ.get("UV_TOOL_DIR")
    if bool(override):
        root = Path(override) / tool
    else:
        data_home = os.environ.get("XDG_DATA_HOME")
        base = Path(data_home) if bool(data_home) else Path.home() / ".local" / "share"
        root = base / "uv" / "tools" / tool
    if not root.is_dir():
        return ""
    records = sorted(root.rglob("direct_url.json"))
    if not records:
        return ""
    try:
        record = jsonio.read(records[0])
    except OSError, ValueError:
        return ""
    commit = document.member(document.member(record, "vcs_info"), "commit_id")
    return commit if isinstance(commit, str) else ""


def _cargo_binstall(
    lockfile: document.Object, desired: Mapping[str, tuple[str, ...]]
) -> int:
    """Compare cargo-binstall pins against ``cargo install --list``."""
    if not context.available("cargo"):
        console.say("cargo not installed; skipping enforcement", label="cargo-binstall")
        return 0
    listed = _run(("cargo", "install", "--list")).stdout
    if not listed:
        console.say("no crates installed; skipping", label="cargo-binstall")
        return 0
    pins = document.as_object(lockfile.get("cargo-binstall"))
    if pins is None:
        return 0
    failures = 0
    for crate in _scoped(lockfile, desired, "cargo-binstall"):
        value = pins.get(crate)
        pin = document.as_text(value)
        if not pin:
            continue
        if isinstance(value, Mapping):
            console.say(
                f"{crate}: VCS-pinned (rev) — not version-verifiable, skipping",
                label="cargo-binstall",
            )
            continue
        installed_version = _cargo_version(listed, crate)
        if not installed_version:
            console.error_line(f"cargo-binstall.{crate}: expected {pin}, not installed")
            failures += 1
        elif installed_version != pin:
            console.error_line(
                f"cargo-binstall.{crate}: expected {pin}, installed {installed_version}"
            )
            failures += 1
    return failures


def _cargo_version(listed: str, crate: str) -> str:
    """Return the version ``cargo install --list`` printed for ``crate``, or ``""``."""
    for line in listed.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == crate:
            return fields[1].removesuffix(":").removeprefix("v")
    return ""


def _rustup(lockfile: document.Object) -> int:
    """Check the pinned stable toolchain is installed."""
    if not context.available("rustup"):
        console.say("not installed; skipping enforcement", label="rustup")
        return 0
    section = document.as_object(lockfile.get("rustup"))
    pin = document.as_text(document.member(section, "stable"))
    if not pin:
        console.say("no stable pin in lockfile; skipping", label="rustup")
        return 0
    spec = f"stable-{pin}"
    listed = _run(("rustup", "toolchain", "list")).stdout
    if any(line.startswith(spec) for line in listed.splitlines()):
        console.say(f"{spec} present", label="rustup")
        return 0
    console.error_line(f"rustup.stable: expected toolchain {spec} not installed")
    return 1


def _psgallery(lockfile: document.Object) -> int:
    """Compare PowerShell Gallery pins against the installed modules."""
    if not context.available("pwsh"):
        console.say("not installed; skipping enforcement", label="psgallery")
        return 0
    pins = document.as_object(lockfile.get("psgallery"))
    if pins is None:
        return 0
    failures = 0
    for module in tuple(pins):
        entry = pins.get(module)
        pinned = document.as_object(entry)
        pin = document.as_text(pinned.get("version") if pinned is not None else entry)
        if not pin:
            continue
        command = (
            f"Get-Module -ListAvailable -Name '{module}' | Select-Object -First 1 "
            "| ForEach-Object { $_.Version.ToString() }"
        )
        installed_version = _run(
            ("pwsh", "-NoProfile", "-NonInteractive", "-Command", command)
        ).stdout.rstrip("\n")
        if not installed_version:
            console.error_line(f"psgallery.{module}: expected {pin}, not installed")
            failures += 1
        elif installed_version != pin:
            console.error_line(
                f"psgallery.{module}: expected {pin}, installed {installed_version}"
            )
            failures += 1
    return failures


def _superpowers(lockfile: document.Object) -> int:
    """Check the superpowers plugin symlink resolves into the Nix store."""
    root = _user_root("locate the superpowers plugin")
    if root is None:
        return 1
    plugin = root / _SUPERPOWERS
    cursor = document.as_object(lockfile.get("cursor"))
    pin = document.as_object(document.member(cursor, "superpowers"))
    revision = document.as_text(document.member(pin, "rev"))
    if not revision:
        console.say("no superpowers pin in lockfile; skipping", label="superpowers")
        return 0
    if not plugin.is_symlink():
        console.error_line(
            f"superpowers.{revision}: plugin symlink not found at {plugin}"
        )
        return 1
    target = os.readlink(plugin)
    if not target.startswith("/nix/store/"):
        console.error_line(
            f"superpowers.{revision}: symlink target {target} is not a Nix store path"
        )
        return 1
    console.say(f"{revision} present (store path: {target})", label="superpowers")
    return 0


def _user_root(phrase: str) -> Path | None:
    """Return the exported USER root, reporting and returning none when unset."""
    value = os.environ.get("NUCLEUS_USER_ROOT")
    if not bool(value):
        console.error_line(
            f"NUCLEUS_USER_ROOT is unset; cannot {phrase} "
            "(set it first, or run this under nucleus apply)"
        )
        return None
    return Path(value)


def _model(lockfile: document.Object, section: str, noun: str) -> int:
    """Verify each pinned model is deployed under the USER root and still hashes."""
    root = _user_root(f"verify the {noun} model")
    if root is None:
        return 1
    pins = document.as_object(lockfile.get(section))
    if pins is None:
        return 0
    failures = 0
    for name in tuple(pins):
        entry = document.as_object(pins.get(name))
        if entry is None:
            continue
        sri = document.as_text(entry.get("hash"))
        if not sri:
            continue
        want = _sri_hex(sri)
        path = root / _MODELS / name
        if not path.is_file():
            console.error_line(f"{section}.{name}: not deployed at {path}")
            failures += 1
            continue
        got = context.sha256_of_file(path)
        if got != want:
            console.error_line(f"{section}.{name}: expected sha256:{want}, found {got}")
            failures += 1
        else:
            console.say(f"{name} present (sha256:{want})", label=section)
    return failures


def _sri_hex(sri: str) -> str:
    """Return the hex SHA-256 a ``sha256-`` SRI string carries, or ``""``."""
    try:
        decoded = base64.b64decode(sri.removeprefix("sha256-"), validate=True)
    except binascii.Error, ValueError:
        return ""
    return decoded.hex()


def _opencode(lockfile: document.Object) -> None:
    """Report every managed opencode entry as VCS-pinned, or skip without the CLI."""
    if not context.available("opencode"):
        console.say(
            "no opencode CLI; skipping suggestions.opencode verify",
            label="opencode",
        )
        return
    section = document.as_object(
        document.member(document.member(lockfile, _SUGGESTIONS), "opencode")
    )
    if section is None:
        return
    for package in tuple(section):
        console.say(
            f"{package}: VCS-pinned — not version-verifiable, skipping",
            label="opencode",
        )


def _extensions(lockfile: document.Object, editor: str) -> None:
    """Warn, never fail, for each editor extension whose installed version drifts."""
    command = "code" if editor == "vscode" else editor
    if command == "code" and not context.available("code"):
        if not context.available("code-insiders"):
            console.say(
                "no code CLI; skipping suggestions.vscode verify", label="vscode"
            )
            return
        command = "code-insiders"
    elif not context.available(command):
        console.say(
            f"no {editor} CLI; skipping suggestions.{editor} verify", label=editor
        )
        return
    installed = _run((command, "--list-extensions", "--show-versions")).stdout
    section = document.as_object(
        document.member(document.member(lockfile, _SUGGESTIONS), editor)
    )
    if section is None:
        return
    for package in tuple(section):
        pin = document.as_text(section.get(package))
        if not pin:
            continue
        version = _extension_version(installed, package)
        if not version:
            console.warn(
                f"{package}: expected {pin}, not installed (warn-only)",
                label=editor,
            )
        elif version != pin:
            console.warn(
                f"{package}: expected {pin}, installed {version} (warn-only)",
                label=editor,
            )


def _extension_version(listed: str, package: str) -> str:
    """Return the version ``--show-versions`` printed for ``package``, or ``""``."""
    for line in listed.splitlines():
        identifier, _, version = line.partition("@")
        if identifier == package:
            return version
    return ""


def _suggestions(lockfile: document.Object) -> None:
    """Warn for every suggestion sub-section, which is never authoritative."""
    section = document.as_object(document.member(lockfile, _SUGGESTIONS))
    if section is None:
        return
    for name in tuple(section):
        console.warn(
            f"{name}: non-authoritative suggestion — not enforced "
            "(warn-only per invariant)",
            label=_SUGGESTIONS,
        )


def _run(argv: Sequence[str]) -> process.Completed:
    """Run one probe live and return its captured streams without raising."""
    return stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
