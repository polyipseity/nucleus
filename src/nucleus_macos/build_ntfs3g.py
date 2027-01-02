"""Build polyipseity/ext.ntfs-3g from source against fuse-t.

The build rebuilds when the installed binary or the build record is missing or
when the fingerprint of the stable semantic build inputs changed. The stable
inputs are the source revision and content hash, the build recipe hash, the
patch content hashes, the configure and compile flags, the SDK identity string,
and the observed fuse-t provider digest; Nix store paths of build tools are
build environment only and never gate a rebuild. ``CC``/``CXX``/``CPPFLAGS``/``CFLAGS``/``CXXFLAGS``/``LDFLAGS``
reach ``./configure`` and ``make`` through the environment, with ``LDFLAGS`` set
per stage.

WHY build from source in activation rather than from nixpkgs: the polyipseity fork
(commit f0e5cb0) links the fuse-t install under /usr/local/lib, an impure
dependency no sandbox build can resolve, and activation runs after Homebrew so
fuse-t is installed first. The fork's own Makefile already names ``-lfuse-t``, and
one local patch turns that into an absolute path. No mount backend is passed:
fuse-t mounts through its own NFSv4 server unless an ``-o backend`` option asks
for another.

WHY the provider digest: fuse-t is an impure build input living outside the Nix
store, so the library and headers can be replaced with no repository change and no
Nix change at all. The digest of the consumed provider files is therefore
observed on every activation and hashed into the build fingerprint with the other
semantic inputs; without it a fuse-t upgrade leaves the installed ntfs-3g built
against the previous library.
"""

import hashlib
import json
import os
import shlex
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from nucleus.core import stream
from nucleus_macos import _support

"""Public API of this module."""
__all__ = (
    "FINGERPRINT_FILE",
    "LOG_FILE",
    "NAME",
    "NTFS3G_BIN",
    "PROVIDER_ROOT",
    "Build",
    "BuildError",
    "ProviderError",
    "build_fingerprint",
    "provider_digest",
    "provider_identity",
    "provider_version",
    "rebuild_reason",
    "record_field",
    "run",
)

"""The activation step name."""
NAME = "macos-build-ntfs3g"

"""The label every line from this step carries."""
_LABEL = "ntfs-3g"

"""The build record, whose lines gate the next rebuild."""
FINGERPRINT_FILE = Path("/usr/local/share/ntfs-3g/.build-fingerprint")

"""The build log every stage appends to."""
LOG_FILE = Path("/Library/Application Support/nucleus/logs/ntfs-3g-build.log")

"""The fuse-t installation the build consumes."""
PROVIDER_ROOT = Path("/usr/local")

"""The installed binary the gate and the record belong to."""
NTFS3G_BIN = Path("/usr/local/bin/ntfs-3g")

"""WHY the absolute dylib path and not the fork's -lfuse-t: fuse-t installs
libfuse-t.dylib beside a static libfuse-t.a under /usr/local/lib, which is on no
default link search path, so patches/ntfs-3g-fuse-provider.patch rewrites the
Makefile's FUSE_LIBS to this absolute path, naming the dynamic library without a
-l flag and without the static archive in reach. The same path gates the build.
"""
_PROVIDER_LIB = PROVIDER_ROOT / "lib/libfuse-t.dylib"

"""The autotools regeneration sequence a git checkout needs before configure."""
_AUTOTOOLS: tuple[tuple[str, ...], ...] = (
    ("libtoolize", "--copy", "--force"),
    ("aclocal", "--force", "-I", "m4"),
    ("autoheader", "--force"),
    ("automake", "--add-missing", "--copy", "--force-missing"),
    ("autoconf", "--force"),
)

"""The build-document keys, in the order this module reads them."""
_KEYS = (
    "sourceRevision",
    "sourceHash",
    "sdkIdentity",
    "buildToolsPath",
    "aclocalPath",
    "ntfs3gSrc",
    "cc",
    "cxx",
    "m4",
    "sed",
    "grep",
    "cppFlags",
    "linkFlags",
    "configureFlags",
    "cryptoPatchPath",
    "rootbindirPatchPath",
    "installHookPatchPath",
    "fuseProviderPatchPath",
    "sdkRoot",
    "cFlags",
    "cxxFlags",
    "sdkDevDir",
)


class ProviderError(Exception):
    """A fuse-t installation the build cannot fingerprint or identify."""


class BuildError(Exception):
    """A build input file the stages need is missing or not executable."""


@dataclass(frozen=True, slots=True)
class Build:
    """The inputs one activation computed for the build."""

    source_revision: str
    source_hash: str
    sdk_identity: str
    build_tools_path: str
    aclocal_path: str
    source: Path
    cc: str
    cxx: str
    m4: str
    sed: str
    grep: str
    cpp_flags: str
    link_flags: str
    configure_flags: str
    crypto_patch: Path
    rootbindir_patch: Path
    install_hook_patch: Path
    fuse_provider_patch: Path
    sdk_root: str
    c_flags: str
    cxx_flags: str
    sdk_dev_dir: str


def run(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> int:
    """Build the fork when the installed copy no longer matches its inputs.

    ``argv`` carries one JSON document of build inputs.
    """
    if len(argv) != 1:
        _support.fail(
            _LABEL, "usage: nucleus apply internal macos build_ntfs3g '<build-json>'"
        )
    build = _inputs(argv[0])
    # WHY the absence gate: fuse-t is the feature toggle for this fork, since it
    # is the only provider the fork links (homebrew.nix installs the cask). Absent
    # skips with a notice and status 0 so apply converges on a host that
    # intentionally runs without it; present but unfingerprintable below still
    # hard-errors, because that is a broken install rather than a deliberate one.
    if not _PROVIDER_LIB.is_file():
        _support.notice(
            _LABEL, "build skipped: fuse-t absent, install the Homebrew cask fuse-t"
        )
        return 0
    try:
        digest = provider_digest(PROVIDER_ROOT)
    except ProviderError as cause:
        _support.fail(_LABEL, f"{cause}: reinstall the Homebrew cask fuse-t")
    fingerprint = build_fingerprint(build, digest)
    reason = rebuild_reason(NTFS3G_BIN, FINGERPRINT_FILE, fingerprint, digest)
    if reason is None:
        return 0
    try:
        identity = provider_identity(PROVIDER_ROOT, provider_version(PROVIDER_ROOT))
    except ProviderError as cause:
        _support.fail(_LABEL, str(cause))
    log_path = LOG_FILE.resolve()
    _support.say(_LABEL, f"building from source: {reason}, log {log_path}")
    code = _build(build, digest, identity, fingerprint, report=report, stage=stage)
    if code != 0:
        _support.error(_LABEL, f"BUILD FAILED, exit {code}, see {log_path}")
        return code
    _support.say(_LABEL, f"build complete, log at {log_path}")
    return 0


def build_fingerprint(build: Build, digest: str) -> str:
    """Return the content fingerprint of the build recipe, semantic inputs, and provider."""
    # WHY only semantic values: Nix store paths for build tools, the SDK, and the
    # source tree change on every nixpkgs update, so they are excluded to avoid a
    # rebuild on each update; toolchain upgrades are not gated.
    inputs = [
        f"source-revision {build.source_revision}",
        f"source-hash {build.source_hash}",
        f"recipe {_recipe_hash()}",
        *(f"patch-{name} {_patch_hash(path)}" for name, path in _patches(build)),
        f"cpp-flags {build.cpp_flags}",
        f"link-flags {build.link_flags}",
        f"configure-flags {build.configure_flags}",
        f"c-flags {build.c_flags}",
        f"cxx-flags {build.cxx_flags}",
        f"sdk-identity {build.sdk_identity}",
        f"provider-digest {digest}",
    ]
    return hashlib.sha256("\n".join(inputs).encode()).hexdigest()


def _recipe_hash() -> str:
    """Return the content SHA-256 of this build recipe module."""
    try:
        return _sha256(Path(__file__))
    except OSError as cause:
        raise BuildError(
            f"cannot fingerprint the build recipe {__file__}: {cause}"
        ) from cause


def _patches(build: Build) -> tuple[tuple[str, Path], ...]:
    """Return the named build patches in the order the stages apply them."""
    return (
        ("crypto", build.crypto_patch),
        ("rootbindir", build.rootbindir_patch),
        ("install-hook", build.install_hook_patch),
        ("fuse-provider", build.fuse_provider_patch),
    )


def _patch_hash(path: Path) -> str:
    """Return the content SHA-256 of one build patch."""
    try:
        return _sha256(path)
    except OSError as cause:
        raise BuildError(
            f"cannot fingerprint the build patch {path}: {cause}"
        ) from cause


def rebuild_reason(
    binary: Path, record: Path, fingerprint: str, digest: str
) -> str | None:
    """Return why the installed ntfs-3g must be rebuilt, or ``None`` while current.

    The observed state is passed in rather than read from the module constants, so
    the gate can be exercised against fixtures.
    """
    if not os.access(binary, os.X_OK):
        return "binary missing"
    if not record.is_file():
        return "build record missing"
    if record_field(1, record) != fingerprint:
        return "build configuration changed"
    if record_field(2, record) != digest:
        return "fuse-t provider changed"
    return None


def record_field(line: int, record: Path) -> str:
    """Return one line of the build record: 1 the fingerprint, 2 the digest, 3 the identity.

    WHY a short or missing record reads as an empty field rather than as an error:
    a record written before the provider digest existed carries one line, and its
    missing field has to read as a mismatch, so the rebuild decision stays a plain
    string comparison.
    """
    if not record.is_file():
        return ""
    lines = record.read_text(encoding="utf-8").splitlines()
    if line > len(lines):
        return ""
    return lines[line - 1]


def provider_digest(provider_root: Path) -> str:
    """Return the SHA-256 over the provider files the build consumes.

    Every regular file under ``include/fuse`` (following the directory when it is
    a symlink into the fuse-t application support tree), the resolved library the
    link step consumes, and the pkg-config file configure reads. Nothing else under
    the root is hashed, and a symlink inside ``include/fuse`` is not itself
    covered; ``lib/libfuse-t.dylib`` is, under the path it resolves to. The digest
    is content-addressed over a sorted "path hash" manifest, so it is independent
    of directory order, temp file name, and how the caller spells the root
    (canonicalized first).

    WHY record the library under its resolved relative path: a fuse-t ABI bump
    (libfuse-t-1.2.7 to libfuse-t-1.3.0) changes the digest even when the bytes are
    identical, which is the case a content-only hash misses.

    WHY canonicalize the root before deriving relative names: the library path
    comes from a realpath, so a root reached through a symlinked component (/var
    to /private/var, which is how ``$TMPDIR`` is spelled on macOS) would survive
    the prefix strip, leak an absolute path into the manifest, and rebuild on a
    spelling change.

    WHY every stage fails the whole digest rather than recording a partial
    provider: a truncated entry list would pass as a valid fingerprint, which is
    the drift the build record exists to detect.
    """
    if not (provider_root / "include/fuse/fuse.h").is_file():
        raise ProviderError(
            f"fuse-t headers not found under {provider_root}/include/fuse"
        )
    pkgconfig = provider_root / "lib/pkgconfig/fuse-t.pc"
    if not pkgconfig.is_file():
        raise ProviderError(f"fuse-t pkg-config file not found at {pkgconfig}")
    root = provider_root.resolve()
    try:
        library = provider_lib(root)
    except ProviderError as cause:
        raise ProviderError(
            f"fuse-t library not found at {root}/lib/libfuse-t.dylib"
        ) from cause
    try:
        entries = [
            f"{path.relative_to(root)} {_sha256(path)}"
            for path in _provider_files(root)
        ]
        entries.append(f"lib/pkgconfig/fuse-t.pc {_sha256(pkgconfig)}")
        entries.append(f"{str(library).removeprefix(f'{root}/')} {_sha256(library)}")
    except OSError as cause:
        raise ProviderError(
            f"could not fingerprint the fuse-t provider under {root}: {cause}"
        ) from cause
    manifest = "".join(f"{entry}\n" for entry in sorted(entries, key=str.encode))
    return hashlib.sha256(manifest.encode()).hexdigest()


def provider_lib(provider_root: Path) -> Path:
    """Return the provider library path, following its symlink to the ABI file."""
    link = provider_root / "lib/libfuse-t.dylib"
    if not link.exists():
        raise ProviderError(f"fuse-t library not found at {link}")
    return link.resolve()


def provider_identity(provider_root: Path, version: str) -> str:
    """Return the informational record line naming provider, version, and library.

    Never gates a rebuild: a version string must not churn rebuilds.
    """
    return f"fuset {version} {provider_lib(provider_root).name}"


def provider_version(provider_root: Path) -> str:
    """Return the fuse-t version from the pkg-config file the build reads.

    Fails loudly when the file or its version is absent: an unidentifiable
    provider is the state the build record exists to expose.
    """
    pkgconfig = provider_root / "lib/pkgconfig/fuse-t.pc"
    try:
        lines = pkgconfig.read_text(encoding="utf-8").splitlines()
    except OSError as cause:
        raise ProviderError(
            f"fuse-t pkg-config file cannot be read, {pkgconfig}: {cause}"
        ) from cause
    for line in lines:
        if line.startswith("Version:"):
            version = line.removeprefix("Version:").strip()
            if version:
                return version
    raise ProviderError(f"fuse-t pkg-config file carries no Version line, {pkgconfig}")


def _provider_files(root: Path) -> list[Path]:
    """Return every regular file under the provider's ``include/fuse`` directory.

    WHY the walk does not follow a nested link: only ``include/fuse`` itself is a
    symlink into the fuse-t application support tree, and following a link below it
    would follow a loop inside a tree the build cannot compile against either.
    """
    include = root / "include/fuse"
    files: list[Path] = []
    for directory, _subdirectories, names in os.walk(include):
        for name in names:
            path = Path(directory) / name
            if path.is_file():
                files.append(path)
    if not files:
        raise ProviderError(f"could not fingerprint the fuse-t provider under {root}")
    return files


def _sha256(path: Path) -> str:
    """Return the lowercase hex SHA-256 of ``path``'s bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inputs(document: str) -> Build:
    """Decode the build document, failing on anything but its string fields."""
    try:
        decoded = json.loads(document)
    except json.JSONDecodeError as cause:
        _support.fail(_LABEL, f"invalid build JSON: {cause}")
    if not isinstance(decoded, dict):
        _support.fail(_LABEL, "expected a JSON object of build inputs")
    fields: dict[str, str] = {}
    for key in _KEYS:
        value = decoded.get(key)
        if not isinstance(value, str):
            _support.fail(_LABEL, f"build input {key!r} must be a string")
        fields[key] = value
    return Build(
        source_revision=fields["sourceRevision"],
        source_hash=fields["sourceHash"],
        sdk_identity=fields["sdkIdentity"],
        build_tools_path=fields["buildToolsPath"],
        aclocal_path=fields["aclocalPath"],
        source=Path(fields["ntfs3gSrc"]),
        cc=fields["cc"],
        cxx=fields["cxx"],
        m4=fields["m4"],
        sed=fields["sed"],
        grep=fields["grep"],
        cpp_flags=fields["cppFlags"],
        link_flags=fields["linkFlags"],
        configure_flags=fields["configureFlags"],
        crypto_patch=Path(fields["cryptoPatchPath"]),
        rootbindir_patch=Path(fields["rootbindirPatchPath"]),
        install_hook_patch=Path(fields["installHookPatchPath"]),
        fuse_provider_patch=Path(fields["fuseProviderPatchPath"]),
        sdk_root=fields["sdkRoot"],
        c_flags=fields["cFlags"],
        cxx_flags=fields["cxxFlags"],
        sdk_dev_dir=fields["sdkDevDir"],
    )


def _build(
    build: Build,
    digest: str,
    identity: str,
    fingerprint: str,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> int:
    """Copy the sources, run every stage, then record the install.

    Returns the failing stage's status, or 0 when the build and its record are
    complete.
    """
    environment = _environment(build)
    with tempfile.TemporaryDirectory(prefix="nucleus-ntfs3g-") as work:
        tree = Path(work) / "ntfs-3g"
        try:
            shutil.copytree(build.source, tree, symlinks=True)
        except OSError as cause:
            _support.fail(_LABEL, f"cannot copy {build.source} into {tree}, {cause}.")
        _support.make_writable(tree, _LABEL, False)
        _support.create_directory(LOG_FILE.parent, _LABEL, False)
        code = _stages(
            build, tree, environment, digest, identity, report=report, stage=stage
        )
        if code != 0:
            return code
        _support.create_directory(FINGERPRINT_FILE.parent, _LABEL, False)
        # Line 1 is the semantic build fingerprint and includes the provider
        # digest. Line 2 is kept for older and hand-written records and for
        # diagnostics, not as the normal digest-drift gate. Line 3 names the
        # provider for diagnostics and never gates anything.
        FINGERPRINT_FILE.write_text(
            f"{fingerprint}\n{digest}\n{identity}\n", encoding="utf-8"
        )
    return 0


def _environment(build: Build) -> dict[str, str]:
    """Return the child environment every stage runs with.

    WHY DEVELOPER_DIR_arm64_apple_darwin and no DEVELOPER_DIR: the nix
    clang-wrapper's darwin-sdk-setup.bash overrides SDKROOT from
    DEVELOPER_DIR_arm64_apple_darwin (already set by xcode-select --switch) or a
    hardcoded apple-sdk-14.4 fallback, ignoring the SDKROOT we export, so pointing
    it at the enhanced SDK root makes the wrapper resolve the right SDK instead of
    erroring with "unable to find sdk: 'macosx'". Unsetting DEVELOPER_DIR keeps the
    wrapper from emitting "Multiple conflicting values" and falling back to a wrong
    SDK.

    WHY PATH is prepended and not replaced: nix gnumake must shadow BSD
    /usr/bin/make, which cannot parse the GNU Makefiles ./configure generates,
    while the activation's own tools (patch and the rest) stay reachable. WHY
    M4, SED, and GREP are exported: autotools reads those variables and would
    otherwise fall back to the host's BSD m4, sed, and grep, which lack the GNU
    behavior the fork's probes assume.
    """
    environment = dict(os.environ)
    environment.pop("DEVELOPER_DIR", None)
    environment.update(
        {
            "ACLOCAL_PATH": build.aclocal_path,
            "CC": build.cc,
            "CFLAGS": build.c_flags,
            "CPPFLAGS": build.cpp_flags,
            "CXX": build.cxx,
            "CXXFLAGS": build.cxx_flags,
            "DEVELOPER_DIR_arm64_apple_darwin": build.sdk_dev_dir,
            "GREP": build.grep,
            "LDFLAGS": build.link_flags,
            "M4": build.m4,
            "PATH": f"{build.build_tools_path}:{environment['PATH']}",
            "SDKROOT": build.sdk_root,
            "SED": build.sed,
        }
    )
    return environment


def _stages(
    build: Build,
    tree: Path,
    environment: Mapping[str, str],
    digest: str,
    identity: str,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> int:
    """Patch, regenerate autotools, configure, build, and install, logging each.

    WHY every stage stops the sequence: a rejected patch or a failed
    autotools/configure step leaves a tree that can still build, so the build would
    otherwise install sources the fingerprint does not describe and record them as
    the current install.

    WHY configure runs with LDFLAGS empty: its link probes must not have to load
    fuse-t under the nix clang wrappers. WHY make gets LDFLAGS on its command line
    as well as in the environment: ./configure writes "LDFLAGS =" (empty) into every
    Makefile, and a Makefile-defined LDFLAGS overrides the environment variable, so
    without the command-line form the libntfs-3g link loses -framework
    CoreFoundation and fails on the nfconv calls.
    """
    with LOG_FILE.open("a", encoding="utf-8") as log:
        _status(log, f"build started, provider {identity}, digest {digest}")
        _status(log, "patching...")
        for _name, patch in _patches(build):
            if code := _exec(
                ("patch", "-p1"),
                tree,
                environment,
                LOG_FILE,
                stdin=patch,
                report=report,
                stage=stage,
            ):
                return code
        _status(log, "autotools...")
        for argv in _AUTOTOOLS:
            if code := _exec(
                argv, tree, environment, LOG_FILE, report=report, stage=stage
            ):
                return code
        _status(log, "configuring...")
        configure_file = _configure(tree, build.source)
        configure = (str(configure_file), *shlex.split(build.configure_flags))
        if code := _exec(
            configure,
            tree,
            {**environment, "LDFLAGS": ""},
            LOG_FILE,
            report=report,
            stage=stage,
        ):
            return code
        _status(log, "building...")
        link_environment = {**environment, "LDFLAGS": build.link_flags}
        flags = f"LDFLAGS={build.link_flags}"
        if code := _exec(
            ("make", _jobs(), flags),
            tree,
            link_environment,
            LOG_FILE,
            report=report,
            stage=stage,
        ):
            return code
        _status(log, "installing...")
        code = _exec(
            ("make", "install", flags),
            tree,
            link_environment,
            LOG_FILE,
            report=report,
            stage=stage,
        )
        if not code:
            _status(log, "build finished")
        return code


def _configure(tree: Path, source: Path) -> Path:
    """Return the executable configure script in ``tree``, or raise :class:`BuildError`."""
    configure = tree / "configure"
    if not configure.is_file() or not os.access(configure, os.X_OK):
        raise BuildError(
            f"configure is missing or not executable at {configure}, "
            f"downloaded source {source}"
        )
    return configure


def _exec(
    argv: Sequence[str],
    cwd: Path,
    environment: Mapping[str, str],
    log: Path,
    *,
    stdin: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> int:
    """Run one stage live, teeing its ordered prefixed lines into ``log``."""
    if stdin is None:
        # WHY input="": every stage without a patch used DEVNULL stdin before
        # live streaming; an inherited activation tty would let patch/make wait
        # for input.
        input_text = ""
    else:
        input_text = stdin.read_text(encoding="utf-8")
    completed = stream.run(
        tuple(argv),
        display=stream.Display.LIVE,
        label=_LABEL,
        cwd=cwd,
        env=environment,
        unset_env=("DEVELOPER_DIR",),
        input=input_text,
        log=log,
        merge=True,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.returncode


def _status(log: TextIO, message: str) -> None:
    """Write one timestamped stage line to the build log."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log.write(f"[{stamp}] {_LABEL}: {message}\n")
    log.flush()


def _jobs() -> str:
    """Return the ``make -j`` argument for this machine's core count."""
    cpus = os.cpu_count()
    if cpus is None:
        _support.fail(_LABEL, "cannot determine this machine's CPU count")
    return f"-j{cpus}"
