"""Behavioural tests for the ntfs-3g source build and its fuse-t provider digest.

The digest is the only guard against provider drift: fuse-t is installed outside
the Nix store, so ``/usr/local/lib/libfuse-t.dylib`` can be replaced with no
repository change and no Nix change at all. Every case drives the checked-in
fixture tree (``tests/fixtures/fuse-provider/``) instead of the live installation,
which these tests must never touch. The stage cases replace the process runner, so
no compiler, patch, or make ever runs.
"""

import hashlib
import io
import json
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

from nucleus_macos import _support, build_ntfs3g

"""Public API of this test module (empty)."""
__all__ = ()

"""The macOS provider this suite builds against, which only macOS has.

WHY: the provider is a fuse-t dylib tree and the build produces the macOS
filesystem bundle, so the digest and the gate describe a macOS artifact.
"""
pytestmark = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the provider is a fuse-t dylib tree, so the build targets macOS",
)

"""The checked-in provider tree, copied per case so no case disturbs it."""
_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "fuse-provider"

"""A Nix fingerprint the record can carry."""
_FINGERPRINT = "3f1a9c1d0b7e4a5f8c2d6e9b0a1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f70819"

"""A fingerprint that differs from ``_FINGERPRINT``."""
_OTHER_FINGERPRINT = "0" * 64

"""A provider digest the record can carry."""
_DIGEST = "9c2f8b0a1d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c"

"""A digest that differs from ``_DIGEST``."""
_OTHER_DIGEST = "1" * 64

"""The provider identity line the record carries."""
_IDENTITY = "fuset 1.2.7 libfuse-t-1.2.7.dylib"

"""The link flags the build records in its environment."""
_LINK_FLAGS = "-framework CoreFoundation -Wl,-rpath,/usr/local/lib"

"""The source revision the build fingerprints."""
_SOURCE_REVISION = "f0e5cb0274e30334dd03aefb4fd5a14c239e6756"

"""The source content hash the build fingerprints."""
_SOURCE_HASH = "sha256-35c5H2q1/YsKiyFXC/nd5Ax3fngpcGL0J1TkX2Vk+5M="

"""The SDK identity string the build fingerprints."""
_SDK_IDENTITY = "apple-sdk-27.0"


@pytest.fixture(name="provider")
def provider_fixture(tmp_path: Path) -> Path:
    """Copy the fixture tree, symlinks and all, into a case's own directory."""
    root = tmp_path / "provider"
    shutil.copytree(_FIXTURE, root, symlinks=True)
    return root


@dataclass
class Stage:
    """The stages a run executed, with the environment each one saw."""

    calls: list[tuple[tuple[str, ...], Mapping[str, str], Path | None]] = field(
        default_factory=list
    )
    codes: list[int] = field(default_factory=list)

    def __call__(
        self,
        argv: Sequence[str],
        cwd: Path,
        environment: Mapping[str, str],
        log: object,
        *,
        stdin: Path | None = None,
        report: object = None,
        stage: str = "",
    ) -> int:
        """Record one stage and answer the next queued status, else success."""
        del report, stage
        self.calls.append((tuple(argv), dict(environment), stdin))
        return self.codes.pop(0) if self.codes else 0


def _is_root() -> bool:
    """Return whether this process bypasses file mode bits, as root does."""
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and cast("Callable[[], int]", geteuid)() == 0


def _binary(root: Path) -> Path:
    """Write an executable stand-in for the installed ntfs-3g."""
    path = root / "ntfs-3g"
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _record(path: Path, fingerprint: str, digest: str) -> Path:
    """Write a build record at ``path`` carrying the given fingerprint and digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{fingerprint}\n{digest}\n{_IDENTITY}\n", encoding="utf-8")
    return path


def _document(tmp_path: Path) -> dict[str, str]:
    """Return a complete build document whose paths all exist."""
    source = tmp_path / "ntfs3g-src"
    source.mkdir()
    (source / "configure.ac").write_text("", encoding="utf-8")
    configure = source / "configure"
    configure.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    configure.chmod(0o755)
    patches = {}
    for name in ("crypto", "rootbindir", "install-hook", "fuse-provider"):
        path = tmp_path / f"{name}.patch"
        path.write_text("", encoding="utf-8")
        patches[name] = str(path)
    return {
        "sourceRevision": _SOURCE_REVISION,
        "sourceHash": _SOURCE_HASH,
        "sdkIdentity": _SDK_IDENTITY,
        "buildToolsPath": "/nix/store/build-tools/bin",
        "aclocalPath": "/nix/store/aclocal",
        "ntfs3gSrc": str(source),
        "cc": "/nix/store/clang/bin/clang",
        "cxx": "/nix/store/clang/bin/clang++",
        "m4": "/nix/store/m4/bin/m4",
        "sed": "/nix/store/sed/bin/sed",
        "grep": "/nix/store/grep/bin/grep",
        "cppFlags": "-I/usr/local/include/fuse -D_FILE_OFFSET_BITS=64",
        "linkFlags": _LINK_FLAGS,
        "configureFlags": (
            "--with-fuse=external --prefix=/usr/local --disable-crypto"
            " --disable-plugins"
        ),
        "cryptoPatchPath": patches["crypto"],
        "rootbindirPatchPath": patches["rootbindir"],
        "installHookPatchPath": patches["install-hook"],
        "fuseProviderPatchPath": patches["fuse-provider"],
        "sdkRoot": "/nix/store/sdk/MacOSX.sdk",
        "cFlags": "-std=gnu17",
        "cxxFlags": "-std=gnu17",
        "sdkDevDir": "/nix/store/sdk",
    }


def _fingerprint(document: dict[str, str], digest: str) -> str:
    """Return the fingerprint the build computes for one document and digest."""
    return build_ntfs3g.build_fingerprint(
        build_ntfs3g._inputs(json.dumps(document)), digest
    )


def _state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: Path) -> Path:
    """Point the module's fixed paths at a temporary tree and return the record."""
    monkeypatch.setattr(build_ntfs3g, "NTFS3G_BIN", _binary(tmp_path))
    monkeypatch.setattr(build_ntfs3g, "_PROVIDER_LIB", provider / "lib/libfuse-t.dylib")
    monkeypatch.setattr(build_ntfs3g, "PROVIDER_ROOT", provider)
    monkeypatch.setattr(build_ntfs3g, "LOG_FILE", tmp_path / "logs/ntfs-3g-build.log")
    record = tmp_path / "record" / ".build-fingerprint"
    monkeypatch.setattr(build_ntfs3g, "FINGERPRINT_FILE", record)
    return record


def test_the_digest_is_a_sha256_that_is_stable_across_calls(provider: Path) -> None:
    """Two calls over the same content return the same lowercase digest."""
    first = build_ntfs3g.provider_digest(provider)
    assert first == build_ntfs3g.provider_digest(provider)
    assert len(first) == 64
    assert first == first.lower()


def test_the_digest_ignores_where_the_provider_root_lives(
    provider: Path, tmp_path: Path
) -> None:
    """Content addressing means a copied tree fingerprints identically."""
    other = tmp_path / "elsewhere/provider"
    shutil.copytree(provider, other, symlinks=True)
    assert build_ntfs3g.provider_digest(other) == build_ntfs3g.provider_digest(provider)


def test_the_digest_ignores_a_symlinked_root_spelling(
    provider: Path, tmp_path: Path
) -> None:
    """A root reached through ``/var`` to ``/private/var`` is the same provider."""
    link = tmp_path / "provider-link"
    link.symlink_to(provider.resolve())
    assert build_ntfs3g.provider_digest(link) == build_ntfs3g.provider_digest(
        provider.resolve()
    )


def test_the_digest_changes_when_any_header_changes(provider: Path) -> None:
    """Every header under ``include/fuse`` counts, not just the one checked for."""
    before = build_ntfs3g.provider_digest(provider)
    with (provider / "include/fuse/fuse_common.h").open("a", encoding="utf-8") as out:
        out.write("/* fixture drift */\n")
    assert build_ntfs3g.provider_digest(provider) != before


def test_the_digest_changes_when_the_library_symlink_is_repointed(
    provider: Path,
) -> None:
    """An ABI bump with identical bytes still changes the digest."""
    assert (provider / "lib/libfuse-t-1.2.7.dylib").read_bytes() == (
        provider / "lib/libfuse-t-1.3.0.dylib"
    ).read_bytes()
    before = build_ntfs3g.provider_digest(provider)
    link = provider / "lib/libfuse-t.dylib"
    link.unlink()
    link.symlink_to("libfuse-t-1.3.0.dylib")
    assert build_ntfs3g.provider_digest(provider) != before


def test_the_digest_follows_a_symlinked_include_directory(provider: Path) -> None:
    """fuse-t links ``include/fuse`` into its support tree; the names stay ours."""
    before = build_ntfs3g.provider_digest(provider)
    (provider / "fuse-t/include").mkdir(parents=True)
    (provider / "include/fuse").rename(provider / "fuse-t/include/fuse")
    (provider / "include/fuse").symlink_to("../fuse-t/include/fuse")
    assert build_ntfs3g.provider_digest(provider) == before
    with (provider / "fuse-t/include/fuse/fuse_common.h").open(
        "a", encoding="utf-8"
    ) as out:
        out.write("/* drift behind the link */\n")
    assert build_ntfs3g.provider_digest(provider) != before


def test_the_digest_rejects_a_dangling_include_symlink(provider: Path) -> None:
    """A half-removed provider cannot compile, so it must not fingerprint."""
    include = provider / "include/fuse"
    shutil.rmtree(include)
    include.symlink_to("../absent/include/fuse")
    with pytest.raises(build_ntfs3g.ProviderError, match="fuse-t headers not found"):
        build_ntfs3g.provider_digest(provider)


@pytest.mark.parametrize(
    ("relative", "message"),
    (
        ("include/fuse/fuse.h", "fuse-t headers not found"),
        ("lib/libfuse-t.dylib", "fuse-t library not found"),
        ("lib/pkgconfig/fuse-t.pc", "fuse-t pkg-config file not found"),
    ),
)
def test_the_digest_rejects_an_incomplete_provider(
    provider: Path, relative: str, message: str
) -> None:
    """A partial provider fails loudly rather than fingerprinting a truncated tree."""
    target = provider / relative
    if target.is_symlink() or target.is_file():
        target.unlink()
    else:
        shutil.rmtree(target)
    with pytest.raises(build_ntfs3g.ProviderError, match=message):
        build_ntfs3g.provider_digest(provider)


def test_the_digest_rejects_an_unreadable_provider_file(provider: Path) -> None:
    """An unreadable file must fail the digest, not hash as empty."""
    if _is_root():
        pytest.skip("root reads mode 000, so the precondition cannot be built")
    header = provider / "include/fuse/fuse_common.h"
    header.chmod(0o000)
    try:
        with pytest.raises(build_ntfs3g.ProviderError, match="could not fingerprint"):
            build_ntfs3g.provider_digest(provider)
    finally:
        header.chmod(0o644)


def test_the_identity_names_the_version_and_the_resolved_library(
    provider: Path,
) -> None:
    """The third record line follows the symlink to the ABI file."""
    assert build_ntfs3g.provider_identity(provider, "1.2.7") == _IDENTITY
    link = provider / "lib/libfuse-t.dylib"
    link.unlink()
    link.symlink_to("libfuse-t-1.3.0.dylib")
    assert build_ntfs3g.provider_identity(provider, "1.3.0") == (
        "fuset 1.3.0 libfuse-t-1.3.0.dylib"
    )


def test_the_version_comes_from_the_pkgconfig_file(provider: Path) -> None:
    """The pkg-config file the build reads is the version source."""
    assert build_ntfs3g.provider_version(provider) == "1.2.7"


def test_the_version_fails_without_a_version_line(provider: Path) -> None:
    """An unidentifiable provider is the state the record exists to expose."""
    (provider / "lib/pkgconfig/fuse-t.pc").write_text(
        "Name: fuse-t\n", encoding="utf-8"
    )
    with pytest.raises(build_ntfs3g.ProviderError, match="carries no Version line"):
        build_ntfs3g.provider_version(provider)


def test_the_version_fails_when_the_pkgconfig_file_is_missing(provider: Path) -> None:
    """A missing pkg-config file is reported, not read as an empty version."""
    (provider / "lib/pkgconfig/fuse-t.pc").unlink()
    with pytest.raises(build_ntfs3g.ProviderError, match="cannot be read"):
        build_ntfs3g.provider_version(provider)


def test_a_record_field_reads_the_requested_line(tmp_path: Path) -> None:
    """The three record lines are the fingerprint, the digest, and the identity."""
    record = _record(tmp_path / "record/.build-fingerprint", _FINGERPRINT, _DIGEST)
    assert build_ntfs3g.record_field(1, record) == _FINGERPRINT
    assert build_ntfs3g.record_field(2, record) == _DIGEST
    assert build_ntfs3g.record_field(3, record) == _IDENTITY


def test_a_legacy_one_line_record_reads_as_an_empty_field(tmp_path: Path) -> None:
    """A record predating the digest reads as a mismatch, not as an error."""
    record = tmp_path / ".build-fingerprint"
    record.write_text(f"{_FINGERPRINT}\n", encoding="utf-8")
    assert build_ntfs3g.record_field(2, record) == ""


def test_the_gate_names_every_rebuild_reason(tmp_path: Path) -> None:
    """A wrong comparison either churns rebuilds or keeps a stale binary."""
    binary = _binary(tmp_path)
    record = _record(tmp_path / "record/.build-fingerprint", _FINGERPRINT, _DIGEST)
    assert (
        build_ntfs3g.rebuild_reason(tmp_path / "absent", record, _FINGERPRINT, _DIGEST)
        == "binary missing"
    )
    assert (
        build_ntfs3g.rebuild_reason(
            binary, tmp_path / "absent-record", _FINGERPRINT, _DIGEST
        )
        == "build record missing"
    )
    assert (
        build_ntfs3g.rebuild_reason(binary, record, _OTHER_FINGERPRINT, _DIGEST)
        == "build configuration changed"
    )
    assert (
        build_ntfs3g.rebuild_reason(binary, record, _FINGERPRINT, _OTHER_DIGEST)
        == "fuse-t provider changed"
    )
    assert build_ntfs3g.rebuild_reason(binary, record, _FINGERPRINT, _DIGEST) is None


def test_the_gate_reads_a_non_executable_binary_as_missing(tmp_path: Path) -> None:
    """An installed file without the execute bit cannot be the current install."""
    binary = tmp_path / "ntfs-3g"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(0o644)
    record = _record(tmp_path / "record/.build-fingerprint", _FINGERPRINT, _DIGEST)
    assert (
        build_ntfs3g.rebuild_reason(binary, record, _FINGERPRINT, _DIGEST)
        == "binary missing"
    )


def test_the_gate_rebuilds_on_a_legacy_one_line_record(tmp_path: Path) -> None:
    """A missing provider field has to rebuild such an install exactly once."""
    binary = _binary(tmp_path)
    record = tmp_path / ".build-fingerprint"
    record.write_text(f"{_FINGERPRINT}\n", encoding="utf-8")
    assert (
        build_ntfs3g.rebuild_reason(binary, record, _FINGERPRINT, _DIGEST)
        == "fuse-t provider changed"
    )


def test_the_build_document_maps_every_input(tmp_path: Path) -> None:
    """The JSON boundary keeps the Nix-side names and the module's own field names."""
    document = _document(tmp_path)
    build = build_ntfs3g._inputs(json.dumps(document))
    assert build.source_revision == document["sourceRevision"]
    assert build.source_hash == document["sourceHash"]
    assert build.sdk_identity == document["sdkIdentity"]
    assert build.build_tools_path == document["buildToolsPath"]
    assert build.aclocal_path == document["aclocalPath"]
    assert build.source == Path(document["ntfs3gSrc"])
    assert (build.cc, build.cxx) == (document["cc"], document["cxx"])
    assert (build.m4, build.sed, build.grep) == (
        document["m4"],
        document["sed"],
        document["grep"],
    )
    assert build.cpp_flags == document["cppFlags"]
    assert build.link_flags == document["linkFlags"]
    assert build.configure_flags == document["configureFlags"]
    assert build.crypto_patch == Path(document["cryptoPatchPath"])
    assert build.rootbindir_patch == Path(document["rootbindirPatchPath"])
    assert build.install_hook_patch == Path(document["installHookPatchPath"])
    assert build.fuse_provider_patch == Path(document["fuseProviderPatchPath"])
    assert build.sdk_root == document["sdkRoot"]
    assert (build.c_flags, build.cxx_flags) == (
        document["cFlags"],
        document["cxxFlags"],
    )
    assert build.sdk_dev_dir == document["sdkDevDir"]


@pytest.mark.parametrize(
    ("document", "message"),
    (
        ("not json", "invalid build JSON"),
        ("[]", "expected a JSON object"),
        ('{"sourceRevision": 1}', "build input 'sourceRevision' must be a string"),
    ),
)
def test_the_build_document_rejects_anything_else(
    document: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed document fails the step instead of building from defaults."""
    status = _support.entry(lambda _argv: build_ntfs3g.run((document,)), ())
    assert status == 1
    assert f"ntfs-3g: error: {message}" in capsys.readouterr().err


def test_an_absent_provider_skips_the_build(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host that runs without fuse-t converges, and says why nothing happened."""
    monkeypatch.setattr(
        build_ntfs3g, "_PROVIDER_LIB", tmp_path / "absent/libfuse-t.dylib"
    )
    assert build_ntfs3g.run((json.dumps(_document(tmp_path)),)) == 0
    assert (
        "ntfs-3g: [notice] build skipped: fuse-t absent, install the Homebrew cask fuse-t"
    ) in capsys.readouterr().out


def test_a_current_install_runs_no_stage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: Path
) -> None:
    """A matching fingerprint and digest leave the installed binary alone."""
    record = _state(monkeypatch, tmp_path, provider)
    digest = build_ntfs3g.provider_digest(provider)
    document = _document(tmp_path)
    _record(record, _fingerprint(document, digest), digest)
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(document),)) == 0
    assert stages.calls == []
    assert not (tmp_path / "logs").exists()


def test_changing_only_nix_store_tool_paths_leaves_the_record_current(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Nix store path churn in build tools is not a semantic build input."""
    record = _state(monkeypatch, tmp_path, provider)
    digest = build_ntfs3g.provider_digest(provider)
    document = _document(tmp_path)
    fingerprint = _fingerprint(document, digest)
    _record(record, fingerprint, digest)
    changed = {
        **document,
        "aclocalPath": "/nix/store/other-aclocal",
        "buildToolsPath": "/nix/store/other-build-tools/bin",
        "cc": "/nix/store/other-clang/bin/clang",
        "cxx": "/nix/store/other-clang/bin/clang++",
        "grep": "/nix/store/other-gnugrep/bin/grep",
        "m4": "/nix/store/other-gnum4/bin/m4",
        "ntfs3gSrc": "/nix/store/other-ntfs-3g-source",
        "sdkDevDir": "/nix/store/other-sdk",
        "sdkRoot": "/nix/store/other-sdk/MacOSX.sdk",
        "sed": "/nix/store/other-gnused/bin/sed",
    }
    assert _fingerprint(changed, digest) == fingerprint
    assert (
        build_ntfs3g.rebuild_reason(
            build_ntfs3g.NTFS3G_BIN, record, fingerprint, digest
        )
        is None
    )
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(changed),)) == 0
    assert stages.calls == []
    assert "building from source" not in capsys.readouterr().out


def test_a_missing_record_still_rebuilds_for_build_record_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing build record stays a missing-record rebuild."""
    _state(monkeypatch, tmp_path, provider)
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(_document(tmp_path)),)) == 0
    assert "building from source: build record missing, log " in capsys.readouterr().out
    assert stages.calls


def test_a_missing_binary_still_rebuilds_for_binary_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing executable stays a missing-binary rebuild."""
    record = _state(monkeypatch, tmp_path, provider)
    digest = build_ntfs3g.provider_digest(provider)
    document = _document(tmp_path)
    _record(record, _fingerprint(document, digest), digest)
    build_ntfs3g.NTFS3G_BIN.unlink()
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(document),)) == 0
    assert "building from source: binary missing, log " in capsys.readouterr().out
    assert stages.calls


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("sourceRevision", "0" * 40),
        ("sourceHash", "sha256-changed"),
        ("cppFlags", "-I/usr/local/include/fuse"),
        ("linkFlags", "-framework CoreFoundation"),
        (
            "configureFlags",
            (
                "--with-fuse=external --prefix=/usr/local --disable-crypto"
                " --disable-plugins --with-extra"
            ),
        ),
        ("cFlags", "-std=gnu11"),
        ("cxxFlags", "-std=gnu11"),
        ("sdkIdentity", "apple-sdk-28.0"),
    ),
)
def test_a_semantic_input_change_reports_build_configuration_changed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
    field: str,
    value: str,
) -> None:
    """Source, flags, SDK identity, and digest changes rebuild as configuration."""
    record = _state(monkeypatch, tmp_path, provider)
    digest = build_ntfs3g.provider_digest(provider)
    document = _document(tmp_path)
    _record(record, _fingerprint(document, digest), digest)
    changed = {**document, field: value}
    assert _fingerprint(changed, digest) != _fingerprint(document, digest)
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(changed),)) == 0
    assert (
        "building from source: build configuration changed, log "
        in capsys.readouterr().out
    )
    assert stages.calls


@pytest.mark.parametrize(
    "key",
    (
        "cryptoPatchPath",
        "rootbindirPatchPath",
        "installHookPatchPath",
        "fuseProviderPatchPath",
    ),
)
def test_a_patch_content_change_reports_build_configuration_changed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
    key: str,
) -> None:
    """Every consumed patch content contributes to the fingerprint."""
    record = _state(monkeypatch, tmp_path, provider)
    digest = build_ntfs3g.provider_digest(provider)
    document = _document(tmp_path)
    _record(record, _fingerprint(document, digest), digest)
    with Path(document[key]).open("a", encoding="utf-8") as out:
        out.write("--- changed patch content\n")
    assert _fingerprint(document, digest) != build_ntfs3g.record_field(1, record)
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(document),)) == 0
    assert (
        "building from source: build configuration changed, log "
        in capsys.readouterr().out
    )
    assert stages.calls


def test_the_recipe_hash_is_the_module_file_content(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The build recipe input is content-addressed over this module's bytes."""
    original = Path(build_ntfs3g.__file__).read_bytes()
    assert build_ntfs3g._recipe_hash() == hashlib.sha256(original).hexdigest()
    changed = tmp_path / "build_ntfs3g.py"
    changed.write_text("# changed recipe\n", encoding="utf-8")
    monkeypatch.setattr(build_ntfs3g, "__file__", str(changed))
    assert (
        build_ntfs3g._recipe_hash() == hashlib.sha256(changed.read_bytes()).hexdigest()
    )
    assert build_ntfs3g._recipe_hash() != hashlib.sha256(original).hexdigest()


def test_a_recipe_change_reports_build_configuration_changed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An edit to the build recipe changes the fingerprint and rebuilds."""
    record = _state(monkeypatch, tmp_path, provider)
    digest = build_ntfs3g.provider_digest(provider)
    document = _document(tmp_path)
    _record(record, _fingerprint(document, digest), digest)
    recipe = tmp_path / "build_ntfs3g.py"
    recipe.write_text("# changed recipe\n", encoding="utf-8")
    monkeypatch.setattr(build_ntfs3g, "__file__", str(recipe))
    assert _fingerprint(document, digest) != build_ntfs3g.record_field(1, record)
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(document),)) == 0
    assert (
        "building from source: build configuration changed, log "
        in capsys.readouterr().out
    )
    assert stages.calls


def test_a_provider_digest_change_reports_build_configuration_changed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The observed fuse-t provider digest is part of the build fingerprint."""
    record = _state(monkeypatch, tmp_path, provider)
    digest = build_ntfs3g.provider_digest(provider)
    document = _document(tmp_path)
    _record(record, _fingerprint(document, digest), digest)
    with (provider / "include/fuse/fuse_common.h").open("a", encoding="utf-8") as out:
        out.write("/* provider drift */\n")
    assert build_ntfs3g.provider_digest(provider) != digest
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(document),)) == 0
    assert (
        "building from source: build configuration changed, log "
        in capsys.readouterr().out
    )
    assert stages.calls


def test_a_stale_install_runs_every_stage_and_records_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: Path
) -> None:
    """The stages, their order, and the LDFLAGS each one sees are the build."""
    record = _state(monkeypatch, tmp_path, provider)
    _record(record, _OTHER_FINGERPRINT, _DIGEST)
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    document = _document(tmp_path)
    assert build_ntfs3g.run((json.dumps(document),)) == 0
    digests = [call[0] for call in stages.calls]
    assert digests[:9] == [
        ("patch", "-p1"),
        ("patch", "-p1"),
        ("patch", "-p1"),
        ("patch", "-p1"),
        ("libtoolize", "--copy", "--force"),
        ("aclocal", "--force", "-I", "m4"),
        ("autoheader", "--force"),
        ("automake", "--add-missing", "--copy", "--force-missing"),
        ("autoconf", "--force"),
    ]
    configure = digests[9]
    assert Path(configure[0]).name == "configure"
    assert Path(configure[0]).is_absolute()
    assert configure[1:] == (
        "--with-fuse=external",
        "--prefix=/usr/local",
        "--disable-crypto",
        "--disable-plugins",
    )
    assert digests[10:] == [
        ("make", f"-j{os.cpu_count()}", f"LDFLAGS={_LINK_FLAGS}"),
        ("make", "install", f"LDFLAGS={_LINK_FLAGS}"),
    ]
    staged_from = [call[2] for call in stages.calls[:4]]
    assert staged_from == [
        Path(document[key])
        for key in (
            "cryptoPatchPath",
            "rootbindirPatchPath",
            "installHookPatchPath",
            "fuseProviderPatchPath",
        )
    ]
    assert stages.calls[9][1]["LDFLAGS"] == ""
    assert stages.calls[9][1]["CC"] == document["cc"]
    assert stages.calls[9][1]["M4"] == document["m4"]
    assert stages.calls[9][1]["SED"] == document["sed"]
    assert stages.calls[9][1]["GREP"] == document["grep"]
    assert stages.calls[9][1]["SDKROOT"] == document["sdkRoot"]
    assert (
        stages.calls[9][1]["DEVELOPER_DIR_arm64_apple_darwin"]
        == (document["sdkDevDir"])
    )
    assert "DEVELOPER_DIR" not in stages.calls[9][1]
    assert stages.calls[9][1]["PATH"].startswith(f"{document['buildToolsPath']}:")
    assert stages.calls[10][1]["LDFLAGS"] == _LINK_FLAGS
    digest = build_ntfs3g.provider_digest(provider)
    assert record.read_text(encoding="utf-8") == (
        f"{_fingerprint(document, digest)}\n{digest}\n{_IDENTITY}\n"
    )
    log = (tmp_path / "logs/ntfs-3g-build.log").read_text(encoding="utf-8")
    assert "ntfs-3g: patching..." in log
    assert "ntfs-3g: installing..." in log
    assert "ntfs-3g: build finished" in log
    assert log.rstrip().endswith("ntfs-3g: build finished")


def test_a_missing_configure_raises_a_concrete_build_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: Path
) -> None:
    """A source tree without an executable configure fails with its path and source."""
    record = _state(monkeypatch, tmp_path, provider)
    _record(record, _OTHER_FINGERPRINT, _DIGEST)
    document = _document(tmp_path)
    (Path(document["ntfs3gSrc"]) / "configure").unlink()
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    with pytest.raises(build_ntfs3g.BuildError, match="configure"):
        build_ntfs3g.run((json.dumps(document),))


def test_configure_is_invoked_by_its_absolute_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: Path
) -> None:
    """The configure stage never relies on a cwd-relative configure file."""
    record = _state(monkeypatch, tmp_path, provider)
    _record(record, _OTHER_FINGERPRINT, _DIGEST)
    document = _document(tmp_path)
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(document),)) == 0
    configure = stages.calls[9][0]
    assert Path(configure[0]).is_absolute()
    assert Path(configure[0]).name == "configure"


def test_the_start_and_completion_lines_name_one_log_path_spelling(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both lines resolve the log path the same way, so neither duplicates it."""
    record = _state(monkeypatch, tmp_path, provider)
    _record(record, _OTHER_FINGERPRINT, _DIGEST)
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    monkeypatch.setattr(build_ntfs3g, "LOG_FILE", alias / "logs" / "ntfs-3g-build.log")
    stages = Stage()
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)

    assert build_ntfs3g.run((json.dumps(_document(tmp_path)),)) == 0

    expected = str((real / "logs" / "ntfs-3g-build.log").resolve())
    out = capsys.readouterr().out
    assert f"building from source: build configuration changed, log {expected}" in out
    assert f"build complete, log at {expected}" in out
    assert str(alias) not in out


def test_a_failing_stage_stops_the_build_and_records_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A rejected patch must not install sources the fingerprint cannot describe."""
    record = _state(monkeypatch, tmp_path, provider)
    _record(record, _OTHER_FINGERPRINT, _DIGEST)
    before = record.read_text(encoding="utf-8")
    stages = Stage(codes=[0, 3])
    monkeypatch.setattr(build_ntfs3g, "_exec", stages)
    assert build_ntfs3g.run((json.dumps(_document(tmp_path)),)) == 3
    assert len(stages.calls) == 2
    assert record.read_text(encoding="utf-8") == before
    assert "ntfs-3g: error: BUILD FAILED, exit 3, see " in capsys.readouterr().err


def test_exec_drops_inherited_developer_dir_and_serves_eof_without_a_patch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A build stage drops inherited DEVELOPER_DIR, merges env, and owns stdin."""
    monkeypatch.setenv("DEVELOPER_DIR", "/wrong/sdk")
    environment = {
        name: value for name, value in os.environ.items() if name != "DEVELOPER_DIR"
    }
    environment["KEEP"] = "merged"
    log = tmp_path / "build.log"
    code = (
        "import os, sys\n"
        "print(os.environ.get('DEVELOPER_DIR', 'absent'))\n"
        "print(os.environ.get('KEEP', 'missing'))\n"
        "print(repr(sys.stdin.read()))\n"
    )
    assert (
        build_ntfs3g._exec((sys.executable, "-c", code), tmp_path, environment, log)
        == 0
    )
    expected = "ntfs-3g: absent\nntfs-3g: merged\nntfs-3g: ''\n"
    assert capsys.readouterr().out == expected
    assert log.read_text(encoding="utf-8") == expected


def test_exec_tees_ordered_output_into_the_log_while_the_child_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Output reaches the log and terminal live, in order, and survives failure."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    log = tmp_path / "build.log"
    code = (
        "import pathlib, sys, time\n"
        "sys.stdout.write('out-one\\n')\n"
        "sys.stdout.flush()\n"
        "sys.stderr.write('err-two\\n')\n"
        "sys.stderr.flush()\n"
        "sys.stdout.write('out-three\\n')\n"
        "sys.stdout.flush()\n"
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8')\n"
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
        "raise SystemExit(4)\n"
    )
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    results: list[int] = []
    thread = threading.Thread(
        target=lambda: results.append(
            build_ntfs3g._exec(
                (sys.executable, "-c", code), tmp_path, dict(os.environ), log
            )
        )
    )
    thread.start()
    expected = "ntfs-3g: out-one\nntfs-3g: err-two\nntfs-3g: out-three\n"
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (
                ready.exists()
                and log.exists()
                and log.read_text(encoding="utf-8") == expected
            ):
                break
            time.sleep(0.02)
        assert ready.exists()
        assert thread.is_alive()
        assert log.read_text(encoding="utf-8") == expected
        assert out.getvalue() == expected
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert results == [4]
    assert log.read_text(encoding="utf-8") == expected
