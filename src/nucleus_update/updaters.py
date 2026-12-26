"""The per-section pin queries ``update lockfile`` runs before it writes.

Each function owns one lockfile section, takes the single in-memory document,
and records a change only when a query returns a pin different from the one in
the document. The queries keep their fixed order and per-section warnings;
nothing here writes the file, so a failed query cannot leave a partial update.
"""

import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, stream
from nucleus.core.jsonio import JSON
from nucleus_update import console, context, document

"""Public API of this module."""
__all__ = (
    "State",
    "bun",
    "cargo_binstall",
    "cursor_extensions",
    "nixos_iso",
    "ollama_models",
    "pi",
    "psgallery",
    "rustup",
    "scoop",
    "tart_images",
    "uv_tools",
    "vscode_extensions",
    "winget",
)

"""The label every update probe line carries."""
_LABEL = "update"

"""The User-Agent crates.io requires; without it the API answers 403."""
_CRATES_AGENT = "nucleus update lockfile"

"""The nupkg URL the psgallery hash pin downloads."""
_PSGALLERY_PACKAGE = "https://www.powershellgallery.com/api/v2/package/{name}/{version}"

"""The npm registry URL one package's release times come from."""
_NPM_PACKAGE = "https://registry.npmjs.org/{name}"

"""The crates.io API URL one crate's versions come from."""
_CRATES_PACKAGE = "https://crates.io/api/v1/crates/{name}"

"""The WinGet enable list that names the packages this host manages."""
_WINGET_ENABLE = (
    Path("src") / "nucleus_windows" / "host" / "system" / "winget-packages.json"
)

"""The GHCR manifest URL one image repository resolves a digest through."""
_GHCR_MANIFEST = "https://ghcr.io/v2/{repo}/manifests/latest"

"""The GHCR token URL for one repository."""
_GHCR_TOKEN = "https://ghcr.io/token?service=ghcr.io&scope=repository:{repo}:pull"

"""The channel URL whose redirect names the current NixOS minimal ISO."""
_ISO_LATEST = (
    "https://channels.nixos.org/nixos-unstable/latest-nixos-minimal-{arch}.iso"
)

"""The ISO manifest checksum file, beside the resolved image URL."""
_ISO_CHECKSUM = "{url}.sha256"

"""The Accept headers the GHCR manifest probe offers, in order."""
_GHCR_ACCEPTS = (
    "Accept: application/vnd.oci.image.index.v1+json",
    "Accept: application/vnd.oci.image.manifest.v1+json",
    "Accept: application/vnd.docker.distribution.manifest.v2+json",
)


@dataclass(slots=True)
class State:
    """The in-memory lockfile and whether any pin has changed."""

    document: document.Object
    changed: bool = False

    def record(self, section: str, key: str, old: str, new: str) -> None:
        """Print the change line and mark the document dirty."""
        console.say(f"updating {section}.{key} from {old} to {new}")
        self.changed = True


def winget(root: Path, state: State) -> None:
    """Refresh WinGet versions from microsoft/winget-pkgs, adding missing keys."""
    context.require_command("gh")
    enable = root / _WINGET_ENABLE
    if not enable.is_file():
        console.error(f"winget: enable list not found at {enable}")
    packages = _winget_packages(enable)
    # Canary: one package that must exist, so a per-id miss below is a data
    # miss in microsoft/winget-pkgs, not a broken gh or network.
    code, canary = _gh(
        (
            "api",
            "repos/microsoft/winget-pkgs/contents/manifests/7/7zip",
            "--jq",
            ".[].name",
        )
    )
    if code != 0 or not canary.strip():
        console.error("winget: cannot read microsoft/winget-pkgs through gh")
    section = document.section(state.document, "winget")
    for package in packages:
        namespace = package.split(".", 1)[0]
        package_dir = f"manifests/{namespace[0].lower()}/{package.replace('.', '/')}"
        manifest = _winget_manifest_path(package_dir, package)
        if manifest is None:
            console.warn(
                f"winget: {package}: no manifest in microsoft/winget-pkgs; "
                "left unpinned"
            )
            continue
        path = f"{package_dir}/{manifest}"
        code, raw = _gh(
            (
                "api",
                "-H",
                "Accept: application/vnd.github.raw+json",
                f"repos/microsoft/winget-pkgs/contents/{path}",
            )
        )
        if code != 0:
            raw = ""
        new = _package_version(raw)
        if not new:
            console.warn(
                f"winget: {package}: no PackageVersion in {path}; left unpinned"
            )
            continue
        old = document.as_text(section.get(package))
        if old == new:
            continue
        state.record("winget", package, old or "<absent>", new)
        section[package] = new


def _winget_packages(enable: Path) -> tuple[str, ...]:
    """Return the package ids the enable list names."""
    try:
        data = jsonio.read(enable)
    except (OSError, ValueError) as error:
        raise console.UpdateError(
            f"winget: enable list is unreadable: {error}"
        ) from error
    packages = document.member(data, "packages")
    if not isinstance(packages, list):
        raise console.UpdateError(f"winget: enable list has no packages: {enable}")
    return tuple(item for item in packages if isinstance(item, str) and item)


def _winget_manifest_path(package_dir: str, package: str) -> str | None:
    """Return the newest manifest path for ``package``, relative to its directory.

    A package may keep a variant or an architecture level above the version
    directories, so each level is listed and the newest entry descended into
    until a manifest file named for the id appears, at most four levels deep.
    """
    relative = ""
    escaped = re.escape(package)
    variant = re.compile(rf"^{escaped}\..*\.yaml$")
    for _ in range(4):
        directory = f"{package_dir}/{relative}" if relative else package_dir
        code, output = _gh(
            (
                "api",
                f"repos/microsoft/winget-pkgs/contents/{directory}",
                "--jq",
                ".[].name",
            )
        )
        names = [name for name in output.splitlines() if name] if code == 0 else []
        if not names:
            return None
        for candidate in (
            f"{package}.yaml",
            f"{package}.version.yaml",
            f"{package}.installer.yaml",
        ):
            if candidate in names:
                return f"{relative}/{candidate}" if relative else candidate
        variant_name = next((name for name in names if variant.match(name)), None)
        if variant_name is not None:
            return f"{relative}/{variant_name}" if relative else variant_name
        numbered = [name for name in names if name[0].isdigit()]
        newest = (
            _newest(numbered)
            if numbered
            else _newest([name for name in names if not name.startswith(".")])
        )
        if newest is None:
            return None
        relative = f"{relative}/{newest}" if relative else newest
    return None


def _newest(names: Sequence[str]) -> str | None:
    """Return the version-sorted last name."""
    if not names:
        return None
    return max(names, key=_version_key)


def _version_key(name: str) -> tuple[tuple[int, int | str], ...]:
    """Return a natural-sort key, so ``1.10`` sorts after ``1.9``."""
    key: list[tuple[int, int | str]] = []
    for part in re.split(r"(\d+)", name):
        if part:
            key.append((1, int(part)) if part.isdigit() else (0, part))
    return tuple(key)


def _package_version(raw: str) -> str:
    """Return the manifest's ``PackageVersion`` value with whitespace and quotes stripped."""
    for line in raw.splitlines():
        if not line.startswith("PackageVersion:"):
            continue
        fields = re.split(r": *", line, maxsplit=1)
        if len(fields) < 2:
            return ""
        return re.sub(r"[\s'\"]", "", fields[1])
    return ""


def scoop(state: State) -> None:
    """Refresh Scoop versions from ``scoop info`` when the command is installed."""
    if not context.available("scoop"):
        console.warn("scoop: command not found — skipping section")
        return
    section = document.section(state.document, "scoop")
    for key in tuple(section):
        old = document.as_text(section.get(key))
        if not old:
            continue
        completed = _run(("scoop", "info", key))
        new = _value_after(completed.stdout, "Version")
        if new and new != old:
            state.record("scoop", key, old, new)
            section[key] = new


def cargo_binstall(root: Path, state: State) -> None:
    """Refresh cargo-binstall pins from crates.io, falling back to ``cargo search``."""
    cutoff = _age_cutoff(root, (("cargo",),))
    section = document.section(state.document, "cargo-binstall")
    for key in tuple(section):
        value = section.get(key)
        if isinstance(value, Mapping):
            continue
        old = document.as_text(value)
        if not old:
            continue
        new = _crate_version(key, cutoff)
        if not new and context.available("cargo"):
            new = _cargo_search(key)
        if not new:
            console.warn(
                f"cargo-binstall.{key}: no version source (crates.io API and cargo "
                "search both failed, or none older than the minimum release age)"
            )
            continue
        if new != old:
            state.record("cargo-binstall", key, old, new)
            section[key] = new


def bun(root: Path, state: State) -> None:
    """Refresh bun global pins from the npm registry."""
    _npm(root, state, "bun", (("bun",),))


def pi(root: Path, state: State) -> None:
    """Refresh pi extension pins from the npm registry."""
    _npm(root, state, "pi", (("pi",), ("bun",)))


def _npm(
    root: Path,
    state: State,
    name: str,
    chains: Sequence[tuple[str, ...]],
) -> None:
    """Refresh one npm-backed section, warning when curl is unavailable."""
    if not context.available("curl"):
        console.warn(f"curl: command not found — skipping {name} section")
        return
    cutoff = _age_cutoff(root, chains)
    section = document.section(state.document, name)
    for key in tuple(section):
        value = section.get(key)
        if isinstance(value, Mapping):
            continue
        old = document.as_text(value)
        if not old:
            continue
        new = _npm_version(key, cutoff)
        if not new:
            console.warn(
                f"{name}.{key}: no version older than the minimum release age — "
                f"keeping {old}"
            )
        elif new != old:
            state.record(name, key, old, new)
            section[key] = new


def uv_tools(state: State) -> None:
    """Refresh uv tool pins from the versions ``uv tool list`` reports."""
    installed = _uv_installed() if context.available("uv") else {}
    section = document.section(state.document, "uv")
    for key in tuple(section):
        value = section.get(key)
        if isinstance(value, Mapping):
            continue
        old = document.as_text(value)
        if not old:
            continue
        new = installed.get(key, "")
        if new and new != old:
            state.record("uv", key, old, new)
            section[key] = new


def _uv_installed() -> dict[str, str]:
    """Return the installed uv tool versions, keyed by tool name."""
    installed: dict[str, str] = {}
    for line in _run(("uv", "tool", "list")).stdout.splitlines():
        if not line or line.startswith("-"):
            continue
        fields = line.split(" ", 1)
        package = fields[0]
        rest = fields[1] if len(fields) > 1 else line
        version = rest.split("@", 1)[1] if "@" in rest else rest.removeprefix("v")
        if package and version:
            installed[package] = version
    return installed


def rustup(state: State) -> None:
    """Refresh rustup pins from the installed toolchains' reported versions."""
    section = document.section(state.document, "rustup")
    if not section:
        return
    listed = (
        _run(("rustup", "toolchain", "list")).stdout
        if context.available("rustup")
        else ""
    )
    if not listed:
        return
    for key in tuple(section):
        old = document.as_text(section.get(key))
        if not old:
            continue
        if not any(line.startswith(key) for line in listed.splitlines()):
            continue
        source = (
            _run(("rustc", f"+{key}", "--version")).stdout
            if context.available("rustc")
            else ""
        )
        new = _nightly(source) if _is_nightly(key) else _semver(source)
        if new and new != old:
            state.record("rustup", key, old, new)
            section[key] = new


def _is_nightly(toolchain: str) -> bool:
    """Return whether ``toolchain`` names a nightly build."""
    return toolchain == "nightly" or bool(
        re.fullmatch(r"nightly-\d{4}-\d{2}-\d{2}", toolchain)
    )


def _nightly(text: str) -> str:
    """Return the first ``nightly-YYYY-MM-DD`` stamp in ``text``, or ``""``."""
    found = re.search(r"nightly-\d{4}-\d{2}-\d{2}", text)
    return found.group(0) if found else ""


def _semver(text: str) -> str:
    """Return the first ``major.minor.patch`` version in ``text``, or ``""``."""
    found = re.search(r"\d+\.\d+\.\d+", text)
    return found.group(0) if found else ""


def psgallery(state: State) -> None:
    """Refresh PowerShell Gallery pins, recomputing object-pin nupkg hashes."""
    section = document.section(state.document, "psgallery")
    if not section or not context.available("pwsh"):
        return
    for key in tuple(section):
        entry = section.get(key)
        pinned = document.as_object(entry)
        if pinned is not None:
            old = document.as_text(pinned.get("version"))
        else:
            old = document.as_text(entry)
        if not old:
            continue
        completed = _run(
            (
                "pwsh",
                "-NoProfile",
                "-Command",
                f"Find-Module -Name '{key}' | Select-Object -ExpandProperty Version",
            )
        )
        new = _first_token(completed.stdout)
        if re.search(r"[^0-9A-Za-z.+-]", new):
            console.warn(
                f"psgallery.{key}: could not resolve a version — leaving the "
                "entry unchanged"
            )
            continue
        if not new or new == old:
            continue
        if pinned is None:
            state.record("psgallery", key, old, new)
            section[key] = new
            continue
        if not context.available("nix"):
            console.warn(
                f"psgallery.{key}: nix is not installed; leaving the entry unchanged"
            )
            continue
        new_hash = _psgallery_hash(key, new)
        if not new_hash:
            console.warn(
                f"psgallery.{key}: could not fetch the nupkg hash for {new} — "
                "leaving the entry unchanged"
            )
            continue
        state.record("psgallery", key, old, new)
        section[key] = {"hash": new_hash, "version": new}


def _psgallery_hash(name: str, version: str) -> str:
    """Return the SRI SHA-256 of a nupkg, or ``""`` when it cannot be fetched."""
    completed = _run(
        (
            "nix",
            "store",
            "prefetch-file",
            "--json",
            "--hash-type",
            "sha256",
            _PSGALLERY_PACKAGE.format(name=name, version=version),
        )
    )
    if not completed.ok:
        return ""
    payload = _json(completed.stdout)
    value = document.member(payload, "hash")
    return value if isinstance(value, str) else ""


def cursor_extensions(state: State) -> None:
    """Refresh the Cursor suggestion pins from the installed extensions."""
    _extension_section(state, "cursor", "suggestions", "cursor")


def vscode_extensions(state: State) -> None:
    """Refresh the VS Code suggestion pins from the installed extensions."""
    _extension_section(state, "code", "suggestions", "vscode")


def _extension_section(state: State, command: str, parent: str, name: str) -> None:
    """Refresh one editor suggestion section from ``command``'s extension list."""
    installed = _extension_versions(command)
    if not installed:
        return
    section = document.deep(state.document, parent, name)
    if section is None:
        return
    for key in tuple(section):
        old = document.as_text(section.get(key))
        if not old:
            continue
        new = installed.get(key, "")
        if new and new != old:
            state.record(f"{parent}.{name}", key, old, new)
            section[key] = new


def _extension_versions(command: str) -> dict[str, str]:
    """Return the ``id = version`` pairs ``command`` reports, or none when absent."""
    if command == "code" and not context.available("code"):
        if not context.available("code-insiders"):
            return {}
        command = "code-insiders"
    elif not context.available(command):
        return {}
    installed: dict[str, str] = {}
    for line in _run(
        (command, "--list-extensions", "--show-versions")
    ).stdout.splitlines():
        if "@" not in line:
            continue
        package, _, version = line.partition("@")
        if package and version:
            installed[package] = version
    return installed


def ollama_models(root: Path, state: State) -> None:
    """Refresh the Ollama model digests the suggestion section pins."""
    section = document.deep(state.document, "suggestions", "ollama")
    if section is None or not context.available("ollama"):
        return
    endpoint = context.ollama_host(root)
    for host in tuple(section):
        value = section.get(host)
        if not isinstance(value, list):
            continue
        for entry in value:
            name = document.as_text(document.member(entry, "name"))
            tag = document.as_text(document.member(entry, "tag"))
            if not name or not tag:
                continue
            old_digest = document.as_text(document.member(entry, "digest"))
            completed = _run(
                ("ollama", "show", f"{name}:{tag}", "--format", "json"),
                env=context.environment(OLLAMA_HOST=endpoint),
            )
            info = _json(completed.stdout)
            new_digest = document.as_text(document.member(info, "digest"))
            if not new_digest or new_digest == old_digest:
                continue
            state.record(
                f"suggestions.ollama ({host})",
                f"{name}:{tag}",
                old_digest or "none",
                new_digest,
            )
            _set_digest(cast("Sequence[JSON]", value), name, tag, new_digest)


def _set_digest(entries: Sequence[JSON], name: str, tag: str, digest: str) -> None:
    """Set ``digest`` on every entry that names ``name`` and ``tag``."""
    for entry in entries:
        pinned = document.as_object(entry)
        if pinned is None:
            continue
        if (
            document.as_text(pinned.get("name")) == name
            and document.as_text(pinned.get("tag")) == tag
        ):
            pinned["digest"] = digest


def nixos_iso(state: State) -> None:
    """Refresh the pinned NixOS minimal ISO URLs and checksums per architecture."""
    section = document.deep(state.document, "vm-setup", "nixos-iso")
    if section is None:
        return
    for arch in tuple(section):
        entry = document.as_object(section.get(arch))
        if entry is None:
            continue
        old_url = document.as_text(entry.get("url"))
        old_digest = document.as_text(entry.get("digest"))
        if not old_url:
            continue
        latest = _ISO_LATEST.format(arch=arch)
        resolved = _last_location(_run(("curl", "-sIL", latest)).stdout)
        if not resolved:
            console.warn(f"could not resolve {latest} for {arch}")
            continue
        checksum_url = _ISO_CHECKSUM.format(url=resolved)
        checksum = _run(("curl", "-sL", checksum_url)).stdout
        new_sha = _checksum(checksum)
        if not new_sha:
            console.warn(f"could not fetch checksum for {arch} ({checksum_url})")
            continue
        new_digest = f"sha256:{new_sha}"
        if old_url == resolved and old_digest == new_digest:
            continue
        state.record(
            "vm-setup.nixos-iso",
            arch,
            old_digest.rsplit(":", 1)[-1],
            f"{new_sha[:12]}...",
        )
        section[arch] = {"url": resolved, "digest": new_digest}


def tart_images(state: State) -> None:
    """Refresh the pinned Tart image digests from GHCR."""
    section = document.deep(state.document, "vm-setup", "tart-images")
    if section is None:
        return
    for os_version in tuple(section):
        entry = document.as_object(section.get(os_version))
        if entry is None:
            continue
        old_image = document.as_text(entry.get("image"))
        old_digest = document.as_text(entry.get("digest"))
        if not old_image:
            continue
        repo = old_image.removeprefix("ghcr.io/")
        if not repo:
            console.warn(f"no image repo found for {os_version}, skipping")
            continue
        token = _ghcr_token(
            _run(
                ("curl", "-s", _GHCR_TOKEN.format(repo=repo)),
                hidden=stream.HiddenReason.SECRET,
            ).stdout
        )
        if not token:
            console.warn(f"could not get GHCR token for {old_image}, skipping")
            continue
        headers = _run(
            (
                "curl",
                "-sL",
                "-D",
                "-",
                "-o",
                os.devnull,
                "-H",
                f"Authorization: Bearer {token}",
                "-H",
                _GHCR_ACCEPTS[0],
                "-H",
                _GHCR_ACCEPTS[1],
                "-H",
                _GHCR_ACCEPTS[2],
                _GHCR_MANIFEST.format(repo=repo),
            ),
            shown_argv=(
                "curl",
                "-sL",
                "-D",
                "-",
                "-o",
                os.devnull,
                "-H",
                "Authorization: Bearer <redacted>",
                "-H",
                _GHCR_ACCEPTS[0],
                "-H",
                _GHCR_ACCEPTS[1],
                "-H",
                _GHCR_ACCEPTS[2],
                _GHCR_MANIFEST.format(repo=repo),
            ),
        ).stdout
        new_digest = _content_digest(headers)
        if not new_digest:
            console.warn(f"could not fetch digest for {old_image}, skipping")
            continue
        if old_digest == new_digest:
            continue
        state.record(
            "vm-setup.tart-images",
            os_version,
            f"{old_digest[:20]}...",
            f"{new_digest[:20]}...",
        )
        entry["digest"] = new_digest


def _age_cutoff(root: Path, chains: Sequence[Sequence[str]]) -> int:
    """Return the epoch before which a release must have appeared to be eligible."""
    override = os.environ.get("MINIMUM_RELEASE_AGE")
    if bool(override):
        try:
            seconds = int(override)
        except ValueError as error:
            raise console.UpdateError(
                f"MINIMUM_RELEASE_AGE is not a number: {override}"
            ) from error
        return context.now() - seconds
    return context.now() - context.release_age_any(root, chains)


def _crate_version(name: str, cutoff: int) -> str:
    """Return the newest eligible crates.io version, or ``""``."""
    text = _run(
        ("curl", "-fsSL", "-A", _CRATES_AGENT, _CRATES_PACKAGE.format(name=name))
    ).stdout
    payload = _json(text)
    versions = document.member(payload, "versions")
    if not isinstance(versions, list):
        return ""
    best: tuple[int, str] | None = None
    for entry in versions:
        if document.member(entry, "yanked") is not False:
            continue
        number = document.member(entry, "num")
        created = document.member(entry, "created_at")
        if not isinstance(number, str) or not isinstance(created, str):
            continue
        stamp = _iso_stamp(created)
        if stamp is None:
            # WHY: an unparsable fractional stamp aborts the whole query so the
            # caller falls back to ``cargo search``.
            return ""
        if stamp >= cutoff:
            continue
        if best is None or stamp > best[0]:
            best = (stamp, number)
    return best[1] if best is not None else ""


def _cargo_search(name: str) -> str:
    """Return the version ``cargo search`` reports for ``name``, or ``""``."""
    for line in _run(("cargo", "search", "--limit", "1", name)).stdout.splitlines():
        if " = " not in line:
            continue
        found, _, rest = line.partition(" = ")
        if found != name:
            continue
        value = rest.replace('"', "")
        fields = value.split(maxsplit=1)
        return fields[0] if fields else ""
    return ""


def _npm_version(name: str, cutoff: int) -> str:
    """Return the newest eligible npm version, or ``""``."""
    text = _run(("curl", "-fsSL", _NPM_PACKAGE.format(name=name))).stdout
    payload = _json(text)
    releases = document.member(payload, "time")
    if not isinstance(releases, Mapping):
        return ""
    best: tuple[int, str] | None = None
    for version, published in releases.items():
        if not isinstance(version, str) or not version[:1].isdigit():
            continue
        if not isinstance(published, str):
            continue
        stamp = _iso_stamp(_strip_fractional(published))
        if stamp is None:
            # WHY: one unparsable stamp aborts the whole query, so it yields
            # nothing rather than a partial answer.
            return ""
        if stamp >= cutoff:
            continue
        if best is None or stamp > best[0]:
            best = (stamp, version)
    return best[1] if best is not None else ""


def _strip_fractional(stamp: str) -> str:
    """Drop fractional seconds before parsing."""
    return re.sub(r"\.\d+Z$", "Z", stamp)


def _iso_stamp(stamp: str) -> int | None:
    """Return the epoch seconds of a strict RFC 3339 stamp, or ``None``."""
    try:
        parsed = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return int(parsed.replace(tzinfo=UTC).timestamp())


def _run(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    shown_argv: Sequence[str] | None = None,
    hidden: stream.HiddenReason | None = None,
) -> process.Completed:
    """Run one probe live and return its captured streams without raising."""
    return stream.run(
        argv,
        display=stream.Display.HIDDEN if hidden is not None else stream.Display.LIVE,
        label=_LABEL,
        reason=hidden,
        env=env,
        shown_argv=shown_argv,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )


def _gh(arguments: Sequence[str]) -> tuple[int, str]:
    """Run one ``gh`` query and return its status and stdout."""
    completed = _run(("gh", *arguments))
    return completed.returncode, completed.stdout


def _json(text: str) -> JSON | None:
    """Parse ``text`` as JSON, returning ``None`` for empty or malformed input."""
    if not text.strip():
        return None
    try:
        return jsonio.loads(text)
    except ValueError:
        return None


def _value_after(text: str, key: str) -> str:
    """Return the first value after ``key`` in a ``key: value`` listing, trimmed."""
    prefix = f"{key} "
    for line in text.splitlines():
        if not line.startswith(prefix):
            continue
        fields = re.split(r": *", line, maxsplit=1)
        if len(fields) < 2:
            return ""
        return "".join(fields[1].split())
    return ""


def _first_token(text: str) -> str:
    """Return the first line with every whitespace character removed."""
    lines = text.splitlines()
    return "".join(lines[0].split()) if lines else ""


def _last_location(headers: str) -> str:
    """Return the last ``Location`` header's value, with all whitespace removed."""
    resolved = ""
    for line in headers.splitlines():
        if not line.lower().startswith("location:"):
            continue
        fields = line.split(":", 1)
        if len(fields) == 2:
            resolved = "".join(fields[1].split())
    return resolved


def _checksum(text: str) -> str:
    """Return the first 64-hex checksum that starts a line, or ``""``."""
    for line in text.splitlines():
        found = re.match(r"^[0-9a-f]{64}", line)
        if found:
            return found.group(0)
    return ""


def _ghcr_token(text: str) -> str:
    """Return the GHCR bearer token in ``text``, or ``""``."""
    found = re.search(r'"token":"([^"]*)"', text)
    return cast("str", found.group(1)) if found else ""


def _content_digest(headers: str) -> str:
    """Return the first ``sha256`` digest on a ``Docker-Content-Digest`` header."""
    for line in headers.splitlines():
        if not line.lower().startswith("docker-content-digest:"):
            continue
        found = re.search(r"sha256:[a-f0-9]{64}", line)
        if found:
            return found.group(0)
    return ""
