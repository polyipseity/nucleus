"""Pin the CamillaDSP and camillagui-backend provisioning port."""

import zipfile
from pathlib import Path
from typing import Self

import pytest

from nucleus.core import process
from nucleus_windows import setup_camilla

"""Public API of this test module (empty)."""
__all__ = ()

"""The CamillaDSP release URL the tests expect for the default pin."""
_DSP_URL = (
    "https://github.com/HEnquist/camilladsp/releases/download/v4.1.3/"
    "camilladsp-windows-amd64.zip"
)

"""The camillagui-backend release URL the tests expect for the default pin."""
_GUI_URL = (
    "https://github.com/HEnquist/camillagui-backend/releases/download/v4.1.0/"
    "bundle_windows_amd64.zip"
)


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the user profile at ``tmp_path/home`` and return it."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _repo(tmp_path: Path, *, pins: dict[str, str] | None = None) -> Path:
    """Write a repository root with a lockfile and both config sources."""
    root = tmp_path / "repo"
    dsp_config = (
        root / "src" / "modules" / "configs" / "camilladsp" / "configs" / "Windows"
    )
    dsp_config.mkdir(parents=True)
    (dsp_config / "config.yml").write_text("devices: {}\n", encoding="utf-8")
    gui_config = root / "src" / "modules" / "configs" / "camillagui-backend"
    gui_config.mkdir(parents=True)
    (gui_config / "config-Windows.yml").write_text("devices: {}\n", encoding="utf-8")
    lockfile = root / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text(
        "{" + ", ".join(f'"{k}": "{v}"' for k, v in (pins or {}).items()) + "}",
        encoding="utf-8",
    )
    return root


def _archive(path: Path, members: dict[str, bytes]) -> Path:
    """Write a zip archive holding ``members`` and return its path."""
    with zipfile.ZipFile(path, "w") as bundle:
        for name, payload in members.items():
            bundle.writestr(name, payload)
    return path


def _serve_release(
    monkeypatch: pytest.MonkeyPatch, members: dict[str, bytes]
) -> list[str]:
    """Answer every download with an archive holding ``members``; return the URLs."""
    urls: list[str] = []

    def download(url: str, archive: Path) -> None:
        """Record the URL and write the canned archive."""
        urls.append(url)
        _archive(archive, members)

    monkeypatch.setattr(setup_camilla, "_download", download)
    return urls


def test_a_binary_at_the_pinned_version_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A converged host downloads nothing and reports the pin."""
    home = _home(tmp_path, monkeypatch)
    binary = home / ".local" / "bin" / "camilladsp.exe"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    probed: list[tuple[str, ...]] = []

    def run(argv, **_options) -> process.Completed:
        """Record the probe and report the pinned version."""
        probed.append(tuple(argv))
        return _completed(0, "CamillaDSP 4.1.3\n")

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(
        setup_camilla,
        "_download",
        lambda *_arguments: pytest.fail("a converged host must not download"),
    )
    setup_camilla.install_dsp(repo_root=_repo(tmp_path))
    assert probed == [(str(binary), "--version")]
    assert capsys.readouterr().out == (
        "camilladsp-setup: v4.1.3 already installed — skipping\n"
    )


def test_a_binary_reporting_another_version_is_reinstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An off-pin binary is replaced, and the config links to the repository file."""
    home = _home(tmp_path, monkeypatch)
    binary = home / ".local" / "bin" / "camilladsp.exe"
    binary.parent.mkdir(parents=True)
    binary.write_text("old", encoding="utf-8")
    repo = _repo(tmp_path)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: _completed(0, "CamillaDSP 4.0.0")
    )
    urls = _serve_release(monkeypatch, {"camilladsp.exe": b"new"})
    setup_camilla.install_dsp(repo_root=repo)
    assert urls == [_DSP_URL]
    assert binary.read_text(encoding="utf-8") == "new"
    config = home / ".config" / "camilladsp" / "configs" / "config.yml"
    assert config.is_symlink()
    assert (
        config.resolve()
        == (
            repo
            / "src"
            / "modules"
            / "configs"
            / "camilladsp"
            / "configs"
            / "Windows"
            / "config.yml"
        ).resolve()
    )
    assert capsys.readouterr().out == (
        "camilladsp-setup: downloading v4.1.3 from GitHub releases\n"
        "camilladsp-setup: extracting camilladsp.exe\n"
        f"camilladsp-setup: v4.1.3 installed to {binary}\n"
        f"camilladsp-setup: symlinked config to {config}\n"
    )


def test_the_lockfile_pin_wins_and_loses_its_v(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pin is the lockfile's, without the ``v`` the tag carries."""
    _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path, pins={"camilladsp": "v5.0.1"})
    urls = _serve_release(monkeypatch, {"camilladsp.exe": b"new"})
    setup_camilla.install_dsp(repo_root=repo)
    assert urls == [
        (
            "https://github.com/HEnquist/camilladsp/releases/download/v5.0.1/"
            "camilladsp-windows-amd64.zip"
        )
    ]


def test_a_lockfile_whose_pin_is_not_a_string_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-string entry is not a pin, as the original's type test decided."""
    _home(tmp_path, monkeypatch)
    repo = _repo(tmp_path)
    (repo / "src" / "lockfiles" / "lockfile.json").write_text(
        '{"camilladsp": {"version": "9.9.9"}}', encoding="utf-8"
    )
    urls = _serve_release(monkeypatch, {"camilladsp.exe": b"new"})
    setup_camilla.install_dsp(repo_root=repo)
    assert urls == [_DSP_URL]


def test_a_broken_binary_is_reinstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero probe exit is not a version, so the binary is replaced."""
    home = _home(tmp_path, monkeypatch)
    binary = home / ".local" / "bin" / "camilladsp.exe"
    binary.parent.mkdir(parents=True)
    binary.write_text("broken", encoding="utf-8")
    monkeypatch.setattr(process, "run", lambda *_a, **_o: _completed(3))
    urls = _serve_release(monkeypatch, {"camilladsp.exe": b"new"})
    setup_camilla.install_dsp(repo_root=_repo(tmp_path))
    assert urls == [_DSP_URL]
    assert binary.read_text(encoding="utf-8") == "new"


def test_an_unspawnable_binary_is_reinstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe that cannot start the binary is the original's caught failure."""
    home = _home(tmp_path, monkeypatch)
    binary = home / ".local" / "bin" / "camilladsp.exe"
    binary.parent.mkdir(parents=True)
    binary.write_text("broken", encoding="utf-8")

    def run(*_arguments, **_options) -> process.Completed:
        """Fail the way a rejected spawn does."""
        raise OSError("cannot execute")

    monkeypatch.setattr(process, "run", run)
    urls = _serve_release(monkeypatch, {"camilladsp.exe": b"new"})
    setup_camilla.install_dsp(repo_root=_repo(tmp_path))
    assert urls == [_DSP_URL]


def test_a_failed_download_reports_the_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A download that leaves no archive is reported, not raised."""
    home = _home(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_camilla, "_download", lambda *_arguments: None)
    setup_camilla.install_dsp(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        f"camilladsp-setup: error: download failed from {_DSP_URL}\n"
    )
    assert not (home / ".local" / "bin" / "camilladsp.exe").exists()


def test_a_zip_without_the_binary_reports_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An archive missing the executable is a reported failure."""
    _home(tmp_path, monkeypatch)
    _serve_release(monkeypatch, {"readme.txt": b"nothing here"})
    setup_camilla.install_dsp(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        "camilladsp-setup: error: camilladsp.exe not found in downloaded zip\n"
    )


def test_an_extraction_that_wrote_nothing_reports_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The archive member extracted but no file landed, so the path is reported."""
    home = _home(tmp_path, monkeypatch)
    binary = home / ".local" / "bin" / "camilladsp.exe"
    _serve_release(monkeypatch, {"camilladsp.exe": b"new"})
    monkeypatch.setattr(setup_camilla, "_extract_file", lambda *_arguments: True)
    setup_camilla.install_dsp(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        f"camilladsp-setup: error: extraction failed — {binary} not found\n"
    )


def test_the_scratch_directory_does_not_outlive_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The download directory is removed on the success and failure paths alike."""
    scratch = tmp_path / "temp"
    monkeypatch.setattr(setup_camilla, "_temporary_directory", lambda: scratch)
    monkeypatch.setattr(setup_camilla, "_download", lambda *_arguments: None)
    _home(tmp_path, monkeypatch)
    setup_camilla.install_dsp(repo_root=_repo(tmp_path))
    assert not (scratch / "camilladsp-setup").exists()


def test_a_download_writes_the_release_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reachable release URL is saved byte for byte."""
    archive = tmp_path / "release.zip"

    class _Response:
        """A minimal stand-in for the release response body."""

        def __enter__(self) -> Self:
            """Enter the response context."""
            return self

        def __exit__(self, *_arguments: object) -> None:
            """Leave the response context."""
            return

        def read(self) -> bytes:
            """Return the canned payload."""
            return b"payload"

    monkeypatch.setattr(
        setup_camilla.urllib.request, "urlopen", lambda _url: _Response()
    )
    setup_camilla._download(_DSP_URL, archive)
    assert archive.read_bytes() == b"payload"


def test_a_download_failure_leaves_no_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreachable release is silent, as the original's error action was."""
    archive = tmp_path / "release.zip"

    def urlopen(_url: str) -> None:
        """Fail the way an unreachable host does."""
        raise OSError("unreachable")

    monkeypatch.setattr(setup_camilla.urllib.request, "urlopen", urlopen)
    setup_camilla._download(_DSP_URL, archive)
    assert not archive.exists()


def test_an_installed_bundle_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing bundle is never re-downloaded, whatever its version."""
    home = _home(tmp_path, monkeypatch)
    binary = home / ".local" / "bin" / "camillagui_backend" / "camillagui_backend.exe"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    setup_camilla.install_gui(repo_root=_repo(tmp_path))
    assert capsys.readouterr().out == (
        "camillagui-backend-setup: v4.1.0 already installed — skipping\n"
    )


def test_the_bundle_is_unpacked_and_the_old_install_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every member below the bundle prefix lands, and stale files do not survive."""
    home = _home(tmp_path, monkeypatch)
    install_dir = home / ".local" / "bin" / "camillagui_backend"
    install_dir.mkdir(parents=True)
    (install_dir / "stale.txt").write_text("stale", encoding="utf-8")
    repo = _repo(tmp_path, pins={"camillagui-backend": "v4.2.0"})
    urls: list[str] = []

    def download(url: str, archive: Path) -> None:
        """Record the URL and write a two-file bundle."""
        urls.append(url)
        _archive(
            archive,
            {
                "camillagui_backend/camillagui_backend.exe": b"exe",
                "camillagui_backend/config/extra.yml": b"extra",
                "outside.txt": b"ignored",
            },
        )

    monkeypatch.setattr(setup_camilla, "_download", download)
    setup_camilla.install_gui(repo_root=repo)
    assert urls == [
        (
            "https://github.com/HEnquist/camillagui-backend/releases/download/v4.2.0/"
            "bundle_windows_amd64.zip"
        )
    ]
    assert (install_dir / "camillagui_backend.exe").read_bytes() == b"exe"
    assert (install_dir / "config" / "extra.yml").read_bytes() == b"extra"
    assert not (install_dir / "stale.txt").exists()
    assert not (home / ".local" / "bin" / "outside.txt").exists()
    config = home / ".config" / "camillagui-backend" / "config.yml"
    assert config.is_symlink()
    assert (
        config.resolve()
        == (
            repo
            / "src"
            / "modules"
            / "configs"
            / "camillagui-backend"
            / "config-Windows.yml"
        ).resolve()
    )
    assert capsys.readouterr().out == (
        "camillagui-backend-setup: downloading v4.2.0 from GitHub releases\n"
        f"camillagui-backend-setup: extracting to {install_dir}\n"
        f"camillagui-backend-setup: v4.2.0 installed to {install_dir}\n"
        f"camillagui-backend-setup: symlinked config to {config}\n"
    )


def test_a_failed_bundle_download_reports_the_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A download that leaves no archive is reported, not raised."""
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_camilla, "_download", lambda *_arguments: None)
    setup_camilla.install_gui(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        f"camillagui-backend-setup: error: download failed from {_GUI_URL}\n"
    )


def test_a_bundle_without_the_executable_reports_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An archive whose extraction leaves no executable is a reported failure."""
    home = _home(tmp_path, monkeypatch)
    binary = home / ".local" / "bin" / "camillagui_backend" / "camillagui_backend.exe"
    _serve_release(monkeypatch, {"camillagui_backend/readme.txt": b"nothing"})
    setup_camilla.install_gui(repo_root=_repo(tmp_path))
    assert capsys.readouterr().err == (
        f"camillagui-backend-setup: error: extraction failed — {binary} not found\n"
    )
