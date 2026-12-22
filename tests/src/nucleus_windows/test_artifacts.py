"""Tests for the pinned artifact convergence.

Every fetch is a local copy, so no test reaches the network.
"""

import base64
import hashlib
import os
import pathlib
import tempfile
import zipfile

import pytest

from nucleus_windows import artifacts

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _sri(data: bytes) -> str:
    """Return the SRI hash of ``data``."""
    return "sha256-" + base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


def _pin(
    tmp_path: pathlib.Path, name: str, data: bytes
) -> tuple[dict[str, object], pathlib.Path]:
    """Write a lockfile entry and the bytes it pins, returning both."""
    source = tmp_path / "src" / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(data)
    return {"url": str(source), "hash": _sri(data)}, source


def _lockfile(**sections: dict[str, object]) -> dict[str, object]:
    """Return a lockfile with every declared section, empty unless given."""
    return {artifact.section: {} for artifact in artifacts.SECTIONS} | sections


def _copy(url: str, destination: pathlib.Path) -> None:
    """Stand in for a download by copying the local source."""
    destination.write_bytes(pathlib.Path(url).read_bytes())


def test_a_matching_artifact_is_left_alone(tmp_path: pathlib.Path) -> None:
    """A deployed file whose digest matches the pin is not re-fetched."""
    pin, _ = _pin(tmp_path, "ggml.bin", b"model")
    user = tmp_path / "user"
    (user / "models").mkdir(parents=True)
    (user / "models" / "ggml.bin").write_bytes(b"model")
    changed = artifacts.converge(
        user, _lockfile(whisper={"ggml.bin": pin}), enabled=True, fetch=_copy
    )
    assert changed == ()


def test_a_mismatched_artifact_is_replaced(tmp_path: pathlib.Path) -> None:
    """A truncated deployment is refetched and verified before it is moved."""
    pin, _ = _pin(tmp_path, "ggml.bin", b"model")
    user = tmp_path / "user"
    (user / "models").mkdir(parents=True)
    (user / "models" / "ggml.bin").write_bytes(b"trunc")
    changed = artifacts.converge(
        user, _lockfile(whisper={"ggml.bin": pin}), enabled=True, fetch=_copy
    )
    assert changed == (user / "models" / "ggml.bin",)
    assert (user / "models" / "ggml.bin").read_bytes() == b"model"


def test_a_bad_download_never_reaches_the_destination(tmp_path: pathlib.Path) -> None:
    """The verified copy is the only way in, so a wrong hash leaves nothing."""
    pin, source = _pin(tmp_path, "ggml.bin", b"model")
    source.write_bytes(b"tampered")
    user = tmp_path / "user"
    with pytest.raises(artifacts.ArtifactError, match="but the lockfile pins"):
        artifacts.converge(
            user, _lockfile(whisper={"ggml.bin": pin}), enabled=True, fetch=_copy
        )
    assert not (user / "models" / "ggml.bin").exists()


def test_a_pin_must_declare_both_fields(tmp_path: pathlib.Path) -> None:
    """An incomplete pin is named rather than fetched unverified."""
    user = tmp_path / "user"
    with pytest.raises(artifacts.ArtifactError, match="must declare both url and hash"):
        artifacts.converge(
            user, _lockfile(whisper={"ggml.bin": {"url": "x"}}), enabled=True
        )


def test_an_absent_section_is_an_error(tmp_path: pathlib.Path) -> None:
    """A mistyped section never reads as an empty one."""
    user = tmp_path / "user"
    with pytest.raises(artifacts.ArtifactError, match="no whisper section"):
        artifacts.converge(
            user, {"deepfilternet": {}, "qmd": {}, "nltk": {}}, enabled=True
        )


def test_disabling_removes_the_deployed_files(tmp_path: pathlib.Path) -> None:
    """Removal is the only effect when the feature is off."""
    pin, _ = _pin(tmp_path, "ggml.bin", b"model")
    user = tmp_path / "user"
    (user / "models").mkdir(parents=True)
    (user / "models" / "ggml.bin").write_bytes(b"model")
    changed = artifacts.converge(
        user, _lockfile(whisper={"ggml.bin": pin}), enabled=False
    )
    assert changed == (user / "models" / "ggml.bin",)
    assert not (user / "models" / "ggml.bin").exists()


def test_an_archive_is_unpacked_into_the_root(tmp_path: pathlib.Path) -> None:
    """A corpus ships as an archive, so its entries land in the directory."""
    archive = tmp_path / "src" / "cmudict.zip"
    archive.parent.mkdir(parents=True)
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("cmudict", "word\n")
    pin = {"url": str(archive), "hash": _sri(archive.read_bytes())}

    def unpack(path: pathlib.Path, directory: pathlib.Path) -> None:
        """Extract the archive into the destination directory."""
        with zipfile.ZipFile(path) as bundle:
            bundle.extractall(directory)

    user = tmp_path / "user"
    artifacts.converge(
        user,
        _lockfile(nltk={"cmudict": pin}),
        enabled=True,
        fetch=_copy,
        unpack=unpack,
    )
    assert (user / "corpora" / "nltk" / "corpora" / "cmudict").read_text() == "word\n"


def test_an_archive_without_an_unpacker_is_an_error(tmp_path: pathlib.Path) -> None:
    """Unpacking is injected, so a bare call says what it is missing."""
    pin, _ = _pin(tmp_path, "cmudict.zip", b"zip")
    user = tmp_path / "user"
    with pytest.raises(artifacts.ArtifactError, match="needs an unpacker"):
        artifacts.converge(
            user, _lockfile(nltk={"cmudict": pin}), enabled=True, fetch=_copy
        )


def test_the_lockfile_is_read_from_the_repository(tmp_path: pathlib.Path) -> None:
    """The pin source is the repository lockfile, not a copy of it."""
    directory = tmp_path / "src" / "lockfiles"
    directory.mkdir(parents=True)
    (directory / "lockfile.json").write_text('{"whisper": {}}\n')
    assert artifacts.read_lockfile(tmp_path) == {"whisper": {}}


def test_a_missing_lockfile_is_an_error(tmp_path: pathlib.Path) -> None:
    """A repository without pins stops instead of converging nothing."""
    with pytest.raises(artifacts.ArtifactError, match="lockfile not found"):
        artifacts.read_lockfile(tmp_path)


def test_the_temporary_descriptor_is_closed_before_the_artifact_is_moved(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows cannot replace a file whose mkstemp descriptor is still open."""
    pin, _ = _pin(tmp_path, "ggml.bin", b"model")
    user = tmp_path / "user"
    (user / "models").mkdir(parents=True)
    (user / "models" / "ggml.bin").write_bytes(b"trunc")
    opened: list[int] = []
    closed: list[int] = []
    real_mkstemp = tempfile.mkstemp
    real_close = os.close

    def mkstemp(
        suffix: str | None = None,
        prefix: str | None = None,
        dir: str | None = None,
        text: bool = False,
    ) -> tuple[int, str]:
        """Record the descriptor the module reserved the name with."""
        handle, name = real_mkstemp(suffix, prefix, dir, text)
        opened.append(handle)
        return handle, name

    def close(handle: int) -> None:
        """Record the descriptor the module closed, then close it."""
        closed.append(handle)
        real_close(handle)

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(os, "close", close)
    artifacts.converge(
        user, _lockfile(whisper={"ggml.bin": pin}), enabled=True, fetch=_copy
    )
    assert opened
    assert set(opened) <= set(closed)
