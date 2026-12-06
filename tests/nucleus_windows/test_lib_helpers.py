"""Pin the four Windows library helpers ported from PowerShell."""

import json
import urllib.request
from pathlib import Path

import pytest

from nucleus.core import jsonio
from nucleus.core.result import Err, Ok
from nucleus_windows import flake_pin, psgallery, scoop_shim, sorted_json

"""Public API of this test module (empty)."""
__all__ = ()


def test_dumps_sorts_keys_by_code_point() -> None:
    """Uppercase precedes lowercase, because the sort is case-sensitive."""
    assert sorted_json.dumps({"b": 1, "A": 2}) == '{\n  "A": 2,\n  "b": 1\n}\n'


def test_dumps_indents_two_spaces_and_ends_with_one_newline() -> None:
    """Committed artifacts are byte-stable: the shape is the contract."""
    assert sorted_json.dumps({"outer": {"inner": []}}) == (
        '{\n  "outer": {\n    "inner": []\n  }\n}\n'
    )


def test_dumps_leaves_non_ascii_text_unescaped() -> None:
    """A themed label stays readable in the artifact instead of a \\u escape."""
    assert sorted_json.dumps({"k": "é"}) == '{\n  "k": "é"\n}\n'


def test_dumps_matches_the_shared_jsonio_contract() -> None:
    """The module delegates, so it may never drift from ``jsonio.dumps``."""
    value = {"z": [1, 2], "a": {"B": None, "c": True}}
    assert sorted_json.dumps(value) == jsonio.dumps(value)


def test_dumps_does_not_take_a_depth_argument() -> None:
    """``-Depth`` was a ConvertTo-Json limit; Python has none, so it is omitted."""
    with pytest.raises(TypeError):
        sorted_json.dumps({"k": 1}, 10)  # ty: ignore[too-many-positional-arguments]


def test_sri_hash_formats_a_file_as_sri(tmp_path: Path) -> None:
    """The encoding is what ``nix store prefetch-file`` records."""
    path = tmp_path / "abc.bin"
    path.write_bytes(b"abc")
    assert psgallery.sri_hash(str(path)) == (
        "sha256-ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0="
    )


def test_sri_hash_formats_an_empty_file_as_sri(tmp_path: Path) -> None:
    """An empty payload has a well-known digest; it is not a missing hash."""
    path = tmp_path / "empty.bin"
    path.write_bytes(b"")
    assert psgallery.sri_hash(str(path)) == (
        "sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU="
    )


def test_sri_hash_refuses_a_missing_file(tmp_path: Path) -> None:
    """A file that is not there cannot be verified, so it raises."""
    with pytest.raises(FileNotFoundError):
        psgallery.sri_hash(str(tmp_path / "absent.bin"))


def test_nupkg_hash_downloads_and_hashes_the_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pin is the SHA256 of the nupkg bytes, in the same SRI spelling."""

    class Response:
        """The minimal response the helper reads."""

        def __enter__(self) -> "Response":
            """Enter the response context."""
            return self

        def __exit__(self, *args: object) -> None:
            """Leave the response context."""

        def read(self) -> bytes:
            """Return the downloaded payload."""
            return b"abc"

    requested: list[str] = []

    def urlopen(url: str) -> Response:
        """Record the URL and answer with the fixed payload."""
        requested.append(url)
        return Response()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert psgallery.nupkg_hash("Pester", "5.7.1") == (
        "sha256-ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0="
    )
    assert requested == [
        "https://www.powershellgallery.com/api/v2/package/Pester/5.7.1"
    ]


def test_nupkg_hash_returns_empty_when_the_download_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty result tells the caller to leave the lockfile entry unchanged."""

    def urlopen(url: str) -> None:
        """Fail the way an unreachable gallery does."""
        raise OSError(f"unreachable: {url}")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert psgallery.nupkg_hash("Pester", "5.7.1") == ""


def _lock(tmp_path: Path, document: object) -> Path:
    """Write ``document`` as a flake lock and return its path."""
    path = tmp_path / "flake.lock"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_resolve_returns_the_github_source_and_rev(tmp_path: Path) -> None:
    """A locked github node becomes exactly the URL and revision callers compare."""
    lock = _lock(
        tmp_path,
        {
            "nodes": {
                "hermes-agent": {
                    "locked": {
                        "type": "github",
                        "owner": "NousResearch",
                        "repo": "hermes-agent",
                        "rev": "29112bef099274229cadff79cdff7bf7b99c4b77",
                    }
                }
            }
        },
    )
    assert flake_pin.resolve("hermes-agent", lock) == Ok(
        flake_pin.Pin(
            source="https://github.com/NousResearch/hermes-agent",
            rev="29112bef099274229cadff79cdff7bf7b99c4b77",
        )
    )


def test_resolve_reports_a_missing_lockfile(tmp_path: Path) -> None:
    """No lock is a distinct reason, so the caller can wait for the checkout."""
    assert flake_pin.resolve("hermes-agent", tmp_path / "absent.lock") == Err(
        flake_pin.PinFailure(reason="missing-lockfile", node="hermes-agent")
    )


def test_resolve_reports_a_lock_without_the_node(tmp_path: Path) -> None:
    """A node the lock does not name is ``missing-node``, not ``not-github``."""
    lock = _lock(tmp_path, {"nodes": {"nixpkgs": {"locked": {"type": "github"}}}})
    assert flake_pin.resolve("hermes-agent", lock) == Err(
        flake_pin.PinFailure(reason="missing-node", node="hermes-agent")
    )


def test_resolve_reports_a_lock_without_a_nodes_section(tmp_path: Path) -> None:
    """A lock missing the whole section still answers with the node's own reason."""
    lock = _lock(tmp_path, {"version": 7})
    assert flake_pin.resolve("hermes-agent", lock) == Err(
        flake_pin.PinFailure(reason="missing-node", node="hermes-agent")
    )


@pytest.mark.parametrize(
    "locked",
    [
        None,
        {"type": "github", "owner": "o", "repo": "r"},
        {"type": "git", "owner": "o", "repo": "r", "rev": "abc"},
        {"type": "github", "repo": "r", "rev": "abc"},
        {"type": "github", "owner": "o", "rev": "abc"},
        {"type": "github", "owner": "", "repo": "r", "rev": "abc"},
    ],
    ids=["no-locked", "no-rev", "not-github", "no-owner", "no-repo", "blank-owner"],
)
def test_resolve_reports_a_node_that_is_not_a_usable_github_pin(
    tmp_path: Path, locked: object
) -> None:
    """Every unusable shape collapses to the one ``not-github`` reason code."""
    lock = _lock(
        tmp_path,
        {"nodes": {"hermes-agent": {} if locked is None else {"locked": locked}}},
    )
    assert flake_pin.resolve("hermes-agent", lock) == Err(
        flake_pin.PinFailure(reason="not-github", node="hermes-agent")
    )


def test_has_shim_finds_the_name_guessed_cmd(tmp_path: Path) -> None:
    """The fast path answers before any ``.shim`` file is read."""
    (tmp_path / "qemu.cmd").write_text("@echo off\n", encoding="utf-8")
    assert scoop_shim.has_shim(tmp_path, "qemu")


def test_has_shim_finds_the_name_guessed_exe(tmp_path: Path) -> None:
    """An ``.exe`` shim counts exactly like a ``.cmd`` one."""
    (tmp_path / "qemu.exe").write_bytes(b"")
    assert scoop_shim.has_shim(tmp_path, "qemu")


def test_has_shim_falls_back_to_the_shim_record(tmp_path: Path) -> None:
    """A manifest may declare executables unrelated to the package name."""
    (tmp_path / "whisper-cli.shim").write_text(
        "path = ..\\apps\\whisper-cpp\\1.5.4\\whisper-cli.exe\n",
        encoding="utf-8",
    )
    assert scoop_shim.has_shim(tmp_path, "whisper-cpp")


def test_has_shim_ignores_a_shim_for_another_package(tmp_path: Path) -> None:
    """The app directory is the identity, so a sibling package's shim is not a match."""
    (tmp_path / "rg.shim").write_text(
        "path = ..\\apps\\ripgrep\\14.1.0\\rg.exe\n", encoding="utf-8"
    )
    assert not scoop_shim.has_shim(tmp_path, "whisper-cpp")


def test_has_shim_escapes_a_regex_metacharacter_in_the_name(tmp_path: Path) -> None:
    """An unescaped name would widen the match onto another package."""
    (tmp_path / "a.shim").write_text(
        "path = ..\\apps\\pkgXXother\\1.0\\a.exe\n", encoding="utf-8"
    )
    assert not scoop_shim.has_shim(tmp_path, "pkg.*")


def test_has_shim_answers_false_without_a_shims_directory(tmp_path: Path) -> None:
    """A missing directory means no shim was created, which is the answer asked for."""
    assert not scoop_shim.has_shim(tmp_path / "absent", "qemu")


def test_has_shim_answers_false_when_the_directory_path_is_a_file(
    tmp_path: Path,
) -> None:
    """An unreadable location cannot name the package, so it reports no shim."""
    (tmp_path / "shims").write_text("", encoding="utf-8")
    assert not scoop_shim.has_shim(tmp_path / "shims", "qemu")
