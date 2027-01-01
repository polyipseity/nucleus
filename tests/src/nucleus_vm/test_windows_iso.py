"""Tests for ``windows_iso``: explicit paths, cache, URL, Mido, and Fido.

Every host tool runs through a scripted runner, and the platform is patched, so
no test downloads an installer or depends on the host it runs on.
"""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from nucleus.core import stream
from nucleus.core.jsonio import JSON
from nucleus.core.process import Completed
from nucleus_vm import console, context, manifest, windows_iso
from nucleus_vm.credentials import Credentials
from nucleus_vm.options import Options

from .conftest import Tree

"""Public API of this test module."""
__all__ = ()

"""The default Mido patch path inside a checkout-shaped tree."""
_PATCH = Path("src", "nucleus_vm", "Windows", "patches", "mido-iso-link.patch")

"""The default vendor Mido script path inside a checkout-shaped tree."""
_MIDO = Path("vendor", "qvm-create-windows-qube", "windows", "isos", "mido.sh")

"""The default vendor Fido script path inside a checkout-shaped tree."""
_FIDO = Path("vendor", "Fido", "Fido.ps1")


def _resolved(tree: Tree) -> context.Context:
    """Return the tree context with fixture credentials."""
    base = context.build(Options(repo_root=tree.repo.as_posix()))
    return replace(
        base,
        credentials=Credentials(
            owner="owner", username="user", password="secret", ssh_public_key=None
        ),
    )


def _windows_vm(iso_url: str | None) -> manifest.Vm:
    """Return a synthetic Windows manifest entry with ``iso_url``."""
    document: dict[str, JSON] = {
        "enabled": True,
        "type": "Windows",
        "name": "Windows",
        "hostname": "Windows",
        "portForwards": [],
        "macAddressPrefix": "52",
        "cpus": 4,
        "ram": "8GB",
        "diskSize": "128GB",
        "Windows": {"edition": "pro", "isoUrl": iso_url},
    }
    return manifest.Vm(id="Windows", type="Windows", document=document)


def _backends(
    tree: Tree,
    *,
    mido: str | None = "#!/bin/sh\n",
    fido: str | None = "# fido\n",
    patch: str = "--- mido.sh\n",
) -> tuple[Path, Path, Path]:
    """Write the backend fixtures under ``tree.repo`` and return their paths."""
    mido_path = tree.repo / _MIDO
    fido_path = tree.repo / _FIDO
    patch_path = tree.repo / _PATCH
    for path, content in (
        (mido_path, mido),
        (fido_path, fido),
        (patch_path, patch),
    ):
        if content is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    return mido_path, fido_path, patch_path


def _unexpected(argv: tuple[str, ...], cwd: Path | None) -> Completed:
    """Fail when a test expects no external command."""
    raise AssertionError(f"unexpected command: {argv} (cwd={cwd})")


def _completed(
    argv: tuple[str, ...],
    *,
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> Completed:
    """Return a completed child result for ``argv``."""
    return Completed(argv, returncode, stdout, stderr)


def _install_runner(
    monkeypatch: pytest.MonkeyPatch,
    respond: Callable[[tuple[str, ...], Path | None], Completed],
) -> list[tuple[tuple[str, ...], Path | None]]:
    """Replace ``windows_iso.stream.run`` with ``respond`` and record each call."""
    calls: list[tuple[tuple[str, ...], Path | None]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> Completed:
        """Record one command and return the scripted result."""
        cwd = options.get("cwd")
        if cwd is not None and not isinstance(cwd, Path):
            raise TypeError(f"unexpected cwd: {cwd!r}")
        calls.append((tuple(argv), cwd))
        return respond(tuple(argv), cwd)

    monkeypatch.setattr(
        windows_iso,
        "stream",
        SimpleNamespace(
            run=fake_run,
            Display=stream.Display,
            HiddenReason=stream.HiddenReason,
        ),
    )
    return calls


def _platform(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make ``windows_iso`` see the host platform ``name``."""
    monkeypatch.setattr(windows_iso, "platform", SimpleNamespace(system=lambda: name))


def _output_argument(argv: tuple[str, ...]) -> Path:
    """Return the path after ``-o`` in a curl argv."""
    return Path(argv[argv.index("-o") + 1])


def test_the_fido_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Fido URL answer feeds parsing, so it stays out of the console."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> Completed:
        """Record the probe options and answer with one installer URL."""
        calls.append(dict(options))
        return _completed(tuple(argv), stdout="https://example.invalid/installer.iso\n")

    monkeypatch.setattr(windows_iso.stream, "run", run)
    assert windows_iso._probe(["fido"]).stdout.startswith("https://")
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


@pytest.mark.parametrize("dry_run", [False, True])
def test_explicit_windows_iso_wins_and_is_returned_unchanged(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
) -> None:
    """An explicit path beats the cache and is returned unchanged, dry or not."""
    resolved = _resolved(tree)
    vm = _windows_vm("https://example.test/win11.iso")
    type_src = resolved.src_dir / "Windows"
    type_src.mkdir(parents=True, exist_ok=True)
    cached = type_src / "installer.iso"
    cached.write_bytes(b"cached")
    explicit = tmp_path / "custom.iso"
    explicit.write_bytes(b"explicit")
    calls = _install_runner(monkeypatch, _unexpected)

    result = windows_iso.resolve(
        resolved,
        Options(windows_iso=str(explicit), dry_run=dry_run),
        vm,
        type_src,
    )

    assert result == explicit
    assert cached.read_bytes() == b"cached"
    assert calls == []
    assert f"using Windows installer: {explicit}" in capsys.readouterr().out


def test_relative_explicit_windows_iso_is_returned_unchanged(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A relative explicit path is validated against the caller cwd and kept."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.chdir(caller)
    explicit = Path("Win11.iso")
    explicit.write_bytes(b"explicit")
    calls = _install_runner(monkeypatch, _unexpected)

    result = windows_iso.resolve(
        resolved, Options(windows_iso=str(explicit), dry_run=True), vm, type_src
    )

    assert result is not None
    assert result == explicit
    assert not result.is_absolute()
    assert calls == []
    assert f"using Windows installer: {explicit}" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["missing", "directory"])
def test_explicit_windows_iso_must_be_an_existing_regular_file(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """An absent path or a directory is refused even on a dry run."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    candidate = tmp_path / "candidate.iso"
    if kind == "directory":
        candidate.mkdir()
    calls = _install_runner(monkeypatch, _unexpected)

    with pytest.raises(console.VmError, match="regular file"):
        windows_iso.resolve(
            resolved,
            Options(windows_iso=str(candidate), dry_run=True),
            vm,
            type_src,
        )

    assert calls == []


def test_cached_installer_is_reused_next(
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A cached installer is used before any download or backend lookup."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    type_src.mkdir(parents=True, exist_ok=True)
    cached = type_src / "installer.iso"
    cached.write_bytes(b"cached")
    calls = _install_runner(monkeypatch, _unexpected)

    result = windows_iso.resolve(
        resolved, Options(windows_iso_source="mido"), vm, type_src
    )

    assert result == cached
    assert calls == []
    assert f"using cached Windows installer: {cached}" in capsys.readouterr().out


@pytest.mark.parametrize("source", ["url", "auto"])
def test_non_null_iso_url_downloads_directly(
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: str,
) -> None:
    """A configured URL downloads over curl for ``url`` and ``auto``."""
    resolved = _resolved(tree)
    url = "https://example.test/win11.iso"
    vm = _windows_vm(url)
    type_src = resolved.src_dir / "Windows"

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Simulate curl writing the installer to its output path."""
        _output_argument(argv).write_bytes(b"iso")
        return _completed(argv)

    calls = _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved, Options(windows_iso_source=source), vm, type_src
    )

    cached = type_src / "installer.iso"
    assert result == cached
    assert cached.read_bytes() == b"iso"
    assert len(calls) == 1
    argv, _cwd = calls[0]
    assert argv[0] == "curl"
    assert url in argv
    assert not (type_src / "installer.iso.part").exists()
    assert "downloading Windows installer" in capsys.readouterr().out


def test_dry_run_reports_the_url_download_without_downloading(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run names the curl download and leaves the cache absent."""
    resolved = _resolved(tree)
    url = "https://example.test/win11.iso"
    vm = _windows_vm(url)
    type_src = resolved.src_dir / "Windows"
    calls = _install_runner(monkeypatch, _unexpected)

    result = windows_iso.resolve(
        resolved, Options(windows_iso_source="url", dry_run=True), vm, type_src
    )

    out = capsys.readouterr().out
    assert result is None
    assert "curl -fL" in out
    assert url in out
    assert not (type_src / "installer.iso").exists()
    assert calls == []


def test_url_download_retries_and_removes_partial_files(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retries are extra attempts and each starts without a partial file."""
    resolved = _resolved(tree)
    url = "https://example.test/win11.iso"
    vm = _windows_vm(url)
    type_src = resolved.src_dir / "Windows"
    cached = type_src / "installer.iso"
    attempts: list[int] = []
    partial_seen: list[bool] = []
    cached_seen: list[bool] = []

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Fail twice with a partial file, then succeed on the third attempt."""
        attempts.append(len(attempts) + 1)
        staged = _output_argument(argv)
        partial_seen.append(staged.exists())
        cached_seen.append(cached.exists())
        if len(attempts) < 3:
            staged.write_bytes(b"partial")
            return _completed(argv, returncode=22, stderr="curl: (22) HTTP error\n")
        staged.write_bytes(b"full")
        return _completed(argv)

    calls = _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved,
        Options(windows_iso_source="url", windows_iso_retries=2),
        vm,
        type_src,
    )

    assert result == cached
    assert cached.read_bytes() == b"full"
    assert len(calls) == 3
    assert attempts == [1, 2, 3]
    assert partial_seen == [False, False, False]
    assert cached_seen == [False, False, False]
    assert not (type_src / "installer.iso.part").exists()


def test_url_download_reports_a_useful_error_after_the_final_attempt(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every attempt fails, the last error names the URL and attempt count."""
    resolved = _resolved(tree)
    url = "https://example.test/win11.iso"
    vm = _windows_vm(url)
    type_src = resolved.src_dir / "Windows"

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Leave a partial download and report an HTTP failure."""
        _output_argument(argv).write_bytes(b"partial")
        return _completed(argv, returncode=22, stderr="curl: (22) HTTP error\n")

    calls = _install_runner(monkeypatch, fake_run)

    with pytest.raises(console.VmError, match="after 3 attempts") as failure:
        windows_iso.resolve(
            resolved,
            Options(windows_iso_source="url", windows_iso_retries=2),
            vm,
            type_src,
        )

    message = str(failure.value)
    assert url in message
    assert "curl: (22) HTTP error" in message
    assert len(calls) == 3
    assert not (type_src / "installer.iso").exists()
    assert not (type_src / "installer.iso.part").exists()


def test_direct_download_verifies_a_non_empty_installer(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty curl result is not placed at the cache path."""
    resolved = _resolved(tree)
    vm = _windows_vm("https://example.test/win11.iso")
    type_src = resolved.src_dir / "Windows"

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Report success while writing an empty file."""
        _output_argument(argv).write_bytes(b"")
        return _completed(argv)

    calls = _install_runner(monkeypatch, fake_run)

    with pytest.raises(console.VmError, match="non-empty installer"):
        windows_iso.resolve(resolved, Options(windows_iso_source="url"), vm, type_src)

    assert len(calls) == 1
    assert not (type_src / "installer.iso").exists()
    assert not (type_src / "installer.iso.part").exists()


@pytest.mark.parametrize("iso_url", [None, ""])
def test_url_source_without_iso_url_fails(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, iso_url: str | None
) -> None:
    """``url`` with no configured URL is refused as a source error."""
    resolved = _resolved(tree)
    vm = _windows_vm(iso_url)
    type_src = resolved.src_dir / "Windows"
    calls = _install_runner(monkeypatch, _unexpected)

    with pytest.raises(console.VmError, match="Windows.isoUrl") as failure:
        windows_iso.resolve(resolved, Options(windows_iso_source="url"), vm, type_src)

    assert "url" in str(failure.value)
    assert calls == []


@pytest.mark.parametrize("source", ["auto", "mido"])
def test_posix_mido_resolves_and_patches_a_temp_copy(
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: str,
) -> None:
    """POSIX runs Mido from a patched temporary copy and caches its ISO."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    mido_path, _fido_path, patch_path = _backends(tree)
    vendor_mido = mido_path.read_text(encoding="utf-8")
    vendor_patch = patch_path.read_text(encoding="utf-8")
    observed: dict[str, Path] = {}
    _platform(monkeypatch, "Linux")

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Apply the patch to the temporary copy, then simulate Mido."""
        if argv[0] == "patch":
            assert str(patch_path) in argv
            assert "mido.sh" in argv
            assert cwd is not None
            observed["work"] = cwd
            assert cwd != mido_path.parent
            assert (cwd / "mido.sh").read_text(encoding="utf-8") == vendor_mido
            return _completed(argv)
        if argv[0] == "sh":
            assert len(argv) == 3
            assert Path(argv[1]).parent == observed["work"]
            assert argv[2] == "win11x64"
            assert cwd == observed["work"]
            (cwd / "win11x64.iso").write_bytes(b"mido iso")
            return _completed(argv)
        raise AssertionError(f"unexpected command: {argv}")

    calls = _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved, Options(windows_iso_source=source), vm, type_src
    )

    cached = type_src / "installer.iso"
    assert result == cached
    assert cached.read_bytes() == b"mido iso"
    assert len(calls) == 2
    assert mido_path.read_text(encoding="utf-8") == vendor_mido
    assert patch_path.read_text(encoding="utf-8") == vendor_patch
    assert not observed["work"].exists()
    assert f"Windows installer ready: {cached}" in capsys.readouterr().out


def test_mido_script_and_patch_overrides_are_used(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--mido-script`` and ``--mido-patch-file`` replace the vendor defaults."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    mido_path, _fido_path, patch_path = _backends(tree)
    custom_script = tmp_path / "custom-mido.sh"
    custom_script.write_text("CUSTOM Mido\n", encoding="utf-8")
    custom_patch = tmp_path / "custom.patch"
    custom_patch.write_text("CUSTOM PATCH\n", encoding="utf-8")
    _platform(monkeypatch, "Darwin")
    seen: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Check both overrides reach the temporary patched copy and Mido."""
        seen.append(argv)
        if argv[0] == "patch":
            assert str(custom_patch) in argv
            assert str(patch_path) not in argv
            assert cwd is not None
            assert (cwd / "mido.sh").read_text(encoding="utf-8") == "CUSTOM Mido\n"
            return _completed(argv)
        if argv[0] == "sh":
            assert cwd is not None
            (cwd / "win11x64.iso").write_bytes(b"custom iso")
            return _completed(argv)
        raise AssertionError(f"unexpected command: {argv}")

    _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved,
        Options(
            windows_iso_source="mido",
            mido_script=str(custom_script),
            mido_patch_file=str(custom_patch),
        ),
        vm,
        type_src,
    )

    cached = type_src / "installer.iso"
    assert result == cached
    assert cached.read_bytes() == b"custom iso"
    assert len(seen) == 2
    assert custom_script.read_text(encoding="utf-8") == "CUSTOM Mido\n"
    assert mido_path.read_text(encoding="utf-8") == "#!/bin/sh\n"


def test_relative_mido_patch_override_is_absolute_for_the_temp_cwd(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative ``--mido-patch-file`` still works when patch changes cwd."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    _backends(tree, fido=None)
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.chdir(caller)
    relative_patch = Path("overrides") / "mido.patch"
    (caller / relative_patch).parent.mkdir(parents=True)
    (caller / relative_patch).write_text("relative patch\n", encoding="utf-8")
    expected_patch = relative_patch.absolute()
    _platform(monkeypatch, "Linux")

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Check the patch path remains valid after the temporary cwd change."""
        if argv[0] == "patch":
            assert cwd is not None
            assert cwd != caller
            patch_argument = Path(argv[argv.index("-i") + 1])
            assert patch_argument.is_absolute()
            assert patch_argument == expected_patch
            assert patch_argument.is_file()
            assert patch_argument.read_text(encoding="utf-8") == "relative patch\n"
            return _completed(argv)
        if argv[0] == "sh":
            assert cwd is not None
            (cwd / "win11x64.iso").write_bytes(b"mido iso")
            return _completed(argv)
        raise AssertionError(f"unexpected command: {argv}")

    _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved,
        Options(
            windows_iso_source="mido",
            mido_patch_file=str(relative_patch),
        ),
        vm,
        type_src,
    )

    cached = type_src / "installer.iso"
    assert result == cached
    assert cached.read_bytes() == b"mido iso"


def test_forced_mido_source_ignores_a_configured_iso_url(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--windows-iso-source mido`` forces the Mido path over a URL."""
    resolved = _resolved(tree)
    vm = _windows_vm("https://example.test/win11.iso")
    type_src = resolved.src_dir / "Windows"
    _backends(tree)
    _platform(monkeypatch, "Linux")

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Run the patch and Mido, refusing any curl call."""
        if argv[0] == "patch":
            return _completed(argv)
        if argv[0] == "sh":
            assert cwd is not None
            (cwd / "win11x64.iso").write_bytes(b"mido iso")
            return _completed(argv)
        raise AssertionError(f"unexpected command: {argv}")

    calls = _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved, Options(windows_iso_source="mido"), vm, type_src
    )

    assert result == type_src / "installer.iso"
    assert not any(call[0][0] == "curl" for call in calls)


@pytest.mark.parametrize("source", ["auto", "mido"])
def test_posix_mido_failure_falls_back_to_fido(
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: str,
) -> None:
    """A failed Mido run tries Fido and downloads its returned URL."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    _mido_path, fido_path, _patch_path = _backends(tree)
    url = "https://download.example.test/Win11.iso"
    _platform(monkeypatch, "Linux")

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Fail Mido, print a Fido URL, then let curl fetch it."""
        if argv[0] == "patch":
            return _completed(argv)
        if argv[0] == "sh":
            return _completed(argv, returncode=3, stderr="Mido failed\n")
        if Path(argv[0]).name.startswith("pwsh"):
            assert str(fido_path) in argv
            assert "-GetUrl" in argv
            return _completed(argv, stdout=f"{url}\n")
        if argv[0] == "curl":
            _output_argument(argv).write_bytes(b"fido iso")
            return _completed(argv)
        raise AssertionError(f"unexpected command: {argv}")

    calls = _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved, Options(windows_iso_source=source), vm, type_src
    )

    cached = type_src / "installer.iso"
    assert result == cached
    assert cached.read_bytes() == b"fido iso"
    commands = [call[0][0] for call in calls]
    assert commands[:2] == ["patch", "sh"]
    assert Path(commands[2]).name.startswith("pwsh")
    assert commands[3] == "curl"
    captured = capsys.readouterr()
    assert "Mido" in captured.err
    assert "falling back to Fido" in captured.err


@pytest.mark.parametrize("source", ["auto", "mido"])
def test_windows_uses_fido_not_mido(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    """Windows resolves through Fido even when the Mido script exists."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    _mido_path, fido_path, _patch_path = _backends(tree)
    url = "https://download.example.test/Win11.iso"
    _platform(monkeypatch, "Windows")

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Return the Fido URL and let curl write the installer."""
        if Path(argv[0]).name.startswith("pwsh"):
            assert str(fido_path) in argv
            assert "-GetUrl" in argv
            assert "-Win" in argv
            assert "-Ed" in argv
            assert "-Arch" in argv
            return _completed(argv, stdout=f"{url}\n")
        if argv[0] == "curl":
            _output_argument(argv).write_bytes(b"fido iso")
            return _completed(argv)
        raise AssertionError(f"unexpected command: {argv}")

    calls = _install_runner(monkeypatch, fake_run)

    result = windows_iso.resolve(
        resolved, Options(windows_iso_source=source), vm, type_src
    )

    cached = type_src / "installer.iso"
    assert result == cached
    assert cached.read_bytes() == b"fido iso"
    assert len(calls) == 2
    assert not any(call[0][0] in ("patch", "sh") for call in calls)


def test_windows_without_fido_fails_even_with_mido(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mido is POSIX-only, so a Windows host with no Fido is a clear error."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    _backends(tree, fido=None)
    _platform(monkeypatch, "Windows")
    calls = _install_runner(monkeypatch, _unexpected)

    with pytest.raises(console.VmError, match="Fido") as failure:
        windows_iso.resolve(resolved, Options(windows_iso_source="auto"), vm, type_src)

    assert "--windows-iso" in str(failure.value)
    assert calls == []


def test_mido_without_any_backend_fails_clearly(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither Mido nor Fido available is a clear ``VmError``."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    _platform(monkeypatch, "Linux")
    calls = _install_runner(monkeypatch, _unexpected)

    with pytest.raises(console.VmError, match="Mido or Fido") as failure:
        windows_iso.resolve(resolved, Options(windows_iso_source="mido"), vm, type_src)

    assert "--windows-iso" in str(failure.value)
    assert calls == []


def test_mido_does_not_place_an_empty_or_unverified_installer(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mido's output is verified before it reaches the cache path."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    _backends(tree, fido=None)
    _platform(monkeypatch, "Linux")

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Claim success while producing only an empty or unverified file."""
        if argv[0] == "patch":
            return _completed(argv)
        if argv[0] == "sh":
            assert cwd is not None
            (cwd / "win11x64.iso").write_bytes(b"")
            (cwd / "win11x64.iso.UNVERIFIED").write_bytes(b"iso")
            return _completed(argv)
        raise AssertionError(f"unexpected command: {argv}")

    _install_runner(monkeypatch, fake_run)

    with pytest.raises(console.VmError, match="non-empty installer"):
        windows_iso.resolve(resolved, Options(windows_iso_source="mido"), vm, type_src)

    assert not (type_src / "installer.iso").exists()


def test_fido_without_a_url_fails(tree: Tree, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fido printing no download URL is an error, not a silent stop."""
    resolved = _resolved(tree)
    vm = _windows_vm(None)
    type_src = resolved.src_dir / "Windows"
    _backends(tree, mido=None)
    _platform(monkeypatch, "Windows")

    def fake_run(argv: tuple[str, ...], cwd: Path | None) -> Completed:
        """Report Fido success with no URL on stdout."""
        if Path(argv[0]).name.startswith("pwsh"):
            return _completed(argv, stdout="")
        raise AssertionError(f"unexpected command: {argv}")

    calls = _install_runner(monkeypatch, fake_run)

    with pytest.raises(console.VmError, match="Fido"):
        windows_iso.resolve(resolved, Options(windows_iso_source="auto"), vm, type_src)

    assert len(calls) == 1
