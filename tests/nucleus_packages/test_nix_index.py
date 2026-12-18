"""Behaviour of ``update-nix-index``: the pin, the hash check, and the install."""

import base64
import hashlib
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus.core.jsonio import JSON
from nucleus_packages import main, nix_index

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(argv: Sequence[str]) -> int:
    """Run the package dispatcher over ``argv`` as a top-level invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


"""POSIX permission bits do not exist on Windows, where ``st_mode`` is synthetic."""
_requires_posix_modes = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits do not exist on Windows"
)

"""The bytes the pinned database carries in these tests."""
_CONTENT = b"database"

"""The hex SHA-256 of :data:`_CONTENT`."""
_DIGEST = hashlib.sha256(_CONTENT).hexdigest()

"""The SRI spelling of :data:`_DIGEST`, as ``lockfile.json`` records it."""
_SRI = "sha256-" + base64.b64encode(bytes.fromhex(_DIGEST)).decode()

"""A second, wrong digest, as a substituted download would produce."""
_OTHER = "0" * 64


def _capture(
    monkeypatch: pytest.MonkeyPatch,
    results: Mapping[tuple[str, ...], process.Completed] | None = None,
    effect: Callable[[tuple[str, ...]], None] | None = None,
) -> list[tuple[str, ...]]:
    """Replace ``process.run`` with a recorder and return its call log."""
    calls: list[tuple[str, ...]] = []
    answers = {} if results is None else dict(results)

    def fake(
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Record one call, apply ``effect``, and answer with the canned result."""
        del env, check
        call = tuple(argv)
        calls.append(call)
        if effect is not None:
            effect(call)
        return answers.get(call, process.Completed(call, 0, "", ""))

    monkeypatch.setattr(process, "run", fake)
    return calls


def _lockfile(tmp_path: Path, entry: Mapping[str, JSON] | None) -> Path:
    """Write a lockfile holding ``entry`` for ``aarch64-darwin`` and return its path."""
    document: dict[str, JSON] = {
        "nix-index-database": {"aarch64-darwin": dict(entry or {})}
    }
    path = tmp_path / "lockfile.json"
    path.write_text(json.dumps(document))
    return path


def _platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the platform the step resolves, so the host cannot change the outcome."""
    monkeypatch.setattr(nix_index, "_platform", lambda: "aarch64-darwin")


def _temporary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the download temporary at ``tmp_path`` and return its path."""
    path = tmp_path / "nix-index.tmp"

    def create(**_kwargs: object) -> tuple[int, str]:
        """Create the temporary file ``mkstemp`` would have created."""
        return (os.open(path, os.O_CREAT | os.O_WRONLY, 0o600), str(path))

    monkeypatch.setattr(nix_index.tempfile, "mkstemp", create)
    return path


def test_an_unpinned_platform_is_skipped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No prebuilt database exists for every platform, and that is not a failure."""
    monkeypatch.setattr(nix_index, "_platform", lambda: "i686-linux")
    calls = _capture(monkeypatch)

    assert (
        _invoke(("update-nix-index", str(tmp_path), "/bin/sha256sum", "jq", "x")) == 0
    )
    assert calls == []
    assert "no pinned nix-index database for i686-linux" in capsys.readouterr().out


def test_a_lockfile_without_the_platform_entry_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pinned platform with no pin is a broken lockfile, not a skip."""
    _platform(monkeypatch)
    lockfile = _lockfile(tmp_path, None)
    _capture(monkeypatch)

    status = _invoke(
        (
            "update-nix-index",
            str(tmp_path / "model"),
            "/bin/sha256sum",
            "jq",
            str(lockfile),
        )
    )
    assert status == 1
    assert "lockfile missing nix-index-database entry for aarch64-darwin" in (
        capsys.readouterr().err
    )


def test_an_already_current_database_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A matching local file means nothing is fetched."""
    _platform(monkeypatch)
    model = tmp_path / "model"
    model.mkdir()
    (model / "files").write_bytes(_CONTENT)
    lockfile = _lockfile(tmp_path, {"url": "https://example/db", "hash": _SRI})
    sha = "/bin/sha256sum"
    calls = _capture(
        monkeypatch,
        {(sha, str(model / "files")): process.Completed((), 0, f"{_DIGEST}  x\n", "")},
    )

    assert _invoke(("update-nix-index", str(model), sha, "jq", str(lockfile))) == 0
    assert calls == [(sha, str(model / "files"))]
    assert "database already current" in capsys.readouterr().out


def test_a_matching_download_is_installed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The verified download replaces the local database and is readable by all."""
    _platform(monkeypatch)
    model = tmp_path / "model"
    lockfile = _lockfile(tmp_path, {"url": "https://example/db", "hash": _SRI})
    temporary = _temporary(monkeypatch, tmp_path)
    sha = "/bin/sha256sum"
    curl = ("curl", "-fsSL", "https://example/db", "-o", str(temporary))
    calls: list[tuple[str, ...]] = []

    def fake(
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Write content for the download and report the pinned digest."""
        del env, check
        call = tuple(argv)
        calls.append(call)
        if call == curl:
            temporary.write_bytes(_CONTENT)
        if call[0] == sha:
            return process.Completed(call, 0, f"{_DIGEST}  {call[1]}\n", "")
        return process.Completed(call, 0, "", "")

    monkeypatch.setattr(process, "run", fake)

    assert _invoke(("update-nix-index", str(model), sha, "jq", str(lockfile))) == 0
    assert calls == [curl, (sha, str(temporary))]
    assert (model / "files").read_bytes() == _CONTENT
    assert not temporary.exists()
    assert "done" in capsys.readouterr().out


@_requires_posix_modes
def test_a_matching_download_is_readable_by_all(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The verified database lands at the mode the shell's install gave it."""
    _platform(monkeypatch)
    model = tmp_path / "model"
    lockfile = _lockfile(tmp_path, {"url": "https://example/db", "hash": _SRI})
    temporary = _temporary(monkeypatch, tmp_path)
    sha = "/bin/sha256sum"
    curl = ("curl", "-fsSL", "https://example/db", "-o", str(temporary))

    def write(call: tuple[str, ...]) -> None:
        """Materialize the download the way ``curl -o`` would."""
        if call == curl:
            temporary.write_bytes(_CONTENT)

    _capture(
        monkeypatch,
        {(sha, str(temporary)): process.Completed((), 0, f"{_DIGEST}  x\n", "")},
        write,
    )

    assert _invoke(("update-nix-index", str(model), sha, "jq", str(lockfile))) == 0
    assert (model / "files").stat().st_mode & 0o777 == 0o644


def test_a_substituted_download_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hash mismatch must never land as the local database."""
    _platform(monkeypatch)
    model = tmp_path / "model"
    lockfile = _lockfile(tmp_path, {"url": "https://example/db", "hash": _SRI})
    temporary = _temporary(monkeypatch, tmp_path)
    sha = "/bin/sha256sum"

    def fake(
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Answer every hash probe with a digest the pin does not name."""
        del env, check
        call = tuple(argv)
        if call[0] == sha:
            return process.Completed(call, 0, f"{_OTHER}  {call[1]}\n", "")
        return process.Completed(call, 0, "", "")

    monkeypatch.setattr(process, "run", fake)

    status = _invoke(("update-nix-index", str(model), sha, "jq", str(lockfile)))
    assert status == 1
    assert "hash mismatch" in capsys.readouterr().err
    assert not (model / "files").exists()
    assert not temporary.exists()


def test_the_environment_supplies_the_arguments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The systemd unit and the launchd agent pass no arguments at all."""
    _platform(monkeypatch)
    lockfile = _lockfile(tmp_path, {"url": "https://example/db", "hash": _SRI})
    model = tmp_path / "model"
    model.mkdir()
    (model / "files").write_bytes(_CONTENT)
    monkeypatch.setenv("NIX_INDEX_MODEL_DIR", str(model))
    monkeypatch.setenv("NIX_INDEX_SHA256SUM", "/bin/sha256sum")
    monkeypatch.setenv("NIX_INDEX_LOCKFILE", str(lockfile))
    calls = _capture(
        monkeypatch,
        {
            ("/bin/sha256sum", str(model / "files")): process.Completed(
                (), 0, _DIGEST, ""
            )
        },
    )

    assert _invoke(("update-nix-index",)) == 0
    assert calls == [("/bin/sha256sum", str(model / "files"))]


def test_a_missing_argument_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a model directory there is nowhere to put the database."""
    for name in (
        "NIX_INDEX_MODEL_DIR",
        "NIX_INDEX_SHA256SUM",
        "NIX_INDEX_JQ",
        "NIX_INDEX_LOCKFILE",
    ):
        monkeypatch.delenv(name, raising=False)

    assert _invoke(("update-nix-index", "/model")) == 1
    assert "usage: update-nix-index" in capsys.readouterr().err


def test_the_platform_spells_arm64_as_aarch64(monkeypatch: pytest.MonkeyPatch) -> None:
    """The lockfile is keyed by Nix's own platform spelling."""
    monkeypatch.setattr(nix_index.host_platform, "machine", lambda: "arm64")
    monkeypatch.setattr(nix_index.host_platform, "system", lambda: "Darwin")

    assert nix_index._platform() == "aarch64-darwin"
