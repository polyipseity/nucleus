"""Pin the VS Code config convergence: source mapping and the merge copy.

The chatLanguageModels merge runs in process. The cases cover corrupt-file
recovery, a verbatim copy when none exists, name-keyed refresh that keeps
VS Code-added entries, and refresh of an entry at index 0.
"""

import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_utils import editors
from tests.src.nucleus_utils.support import invoke_utils, point_home

"""Public API of this test module (empty)."""
__all__ = ()

"""The repo-side chatLanguageModels entries every fixture starts with."""
_REPO_MODELS = [
    {"name": "LiteLLM", "fresh": True},
]

"""The user entry the merge must keep."""
_LOCAL_MODEL = {"name": "OllamaLocal", "baseUrl": "http://localhost:11434"}


def _repo(tmp_path: Path) -> Path:
    """Write a checkout with the default VS Code overlay and return its root."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "flake.nix").write_text("", encoding="utf-8")
    config = repo / "src" / "users" / "default" / "vscode"
    config.mkdir(parents=True)
    (config / "settings.json").write_text("{}\n", encoding="utf-8")
    (config / "mcp.json").write_text("{}\n", encoding="utf-8")
    (config / "tasks.json").write_text("{}\n", encoding="utf-8")
    (config / "keybindings.MacBook.json").write_text("[]\n", encoding="utf-8")
    (config / "chatLanguageModels.MacBook.json").write_text(
        json.dumps(_REPO_MODELS), encoding="utf-8"
    )
    for name in ("snippets", "prompts", "copilot-memories"):
        (config / name).mkdir()
    return repo


def _base(tmp_path: Path, name: str = "stable") -> Path:
    """Create one channel's User data directory and return it."""
    base = tmp_path / name
    base.mkdir()
    return base


def _arguments(repo: Path, base: Path, other: Path | None = None) -> tuple[str, ...]:
    """Return the sync-vscode argv for one checkout and channel pair."""
    return (
        "sync-vscode",
        "--repo-root",
        str(repo),
        "--user",
        "default",
        "--stable-base",
        str(base),
        "--insiders-base",
        str(other if other is not None else base),
        "--keybindings",
        "keybindings.MacBook.json",
        "--chat-language-models",
        "chatLanguageModels.MacBook.json",
    )


def _links(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, Path]]:
    """Record the links the convergence asks the shared primitive to write."""
    recorded: list[tuple[Path, Path]] = []

    def record(_context: str, source: Path, link: Path) -> None:
        """Record one link instead of writing it."""
        recorded.append((source, link))

    monkeypatch.setattr(editors, "ensure_symlink", record)
    return recorded


def _models(base: Path) -> list[JSON]:
    """Return the chatLanguageModels entries written under one channel base."""
    path = base / "chatLanguageModels.json"
    document = jsonio.loads(path.read_text(encoding="utf-8"), source=str(path))
    assert isinstance(document, list)
    # WHY the cast: narrowing the recursive `JSON` alias's `list` member leaves
    # its element type unresolved, and every element is a `JSON` value.
    return cast("list[JSON]", document)


def test_every_source_is_linked_for_both_channels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both channel base directories get the same resolved sources, in order."""
    repo = _repo(tmp_path)
    stable = _base(tmp_path, "stable")
    insiders = _base(tmp_path, "insiders")
    recorded = _links(monkeypatch)
    assert invoke_utils(editors, _arguments(repo, stable, insiders)) == 0
    config = repo / "src" / "users" / "default" / "vscode"
    expected = [
        (config / "settings.json", stable / "settings.json"),
        (config / "keybindings.MacBook.json", stable / "keybindings.json"),
        (config / "mcp.json", stable / "mcp.json"),
        (config / "tasks.json", stable / "tasks.json"),
        (config / "snippets", stable / "snippets"),
        (config / "prompts", stable / "prompts"),
        (
            config / "copilot-memories",
            stable
            / "globalStorage"
            / "github.copilot-chat"
            / "memory-tool"
            / "memories",
        ),
    ] + [
        (config / "settings.json", insiders / "settings.json"),
        (config / "keybindings.MacBook.json", insiders / "keybindings.json"),
        (config / "mcp.json", insiders / "mcp.json"),
        (config / "tasks.json", insiders / "tasks.json"),
        (config / "snippets", insiders / "snippets"),
        (config / "prompts", insiders / "prompts"),
        (
            config / "copilot-memories",
            insiders
            / "globalStorage"
            / "github.copilot-chat"
            / "memory-tool"
            / "memories",
        ),
    ]
    assert recorded == expected


def test_a_profiles_overlay_is_linked_when_the_user_has_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The profiles directory is linked only when the resolver finds one."""
    repo = _repo(tmp_path)
    (repo / "src" / "users" / "default" / "vscode" / "profiles").mkdir()
    base = _base(tmp_path)
    recorded = _links(monkeypatch)
    assert invoke_utils(editors, _arguments(repo, base)) == 0
    assert (base / "profiles") in [link for _source, link in recorded]


def test_a_corrupt_file_is_replaced_from_the_repo_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file that is not JSON at all cannot be merged, so it is replaced."""
    repo = _repo(tmp_path)
    base = _base(tmp_path)
    _links(monkeypatch)
    (base / "chatLanguageModels.json").write_text("{ this is not valid json ")
    assert invoke_utils(editors, _arguments(repo, base)) == 0
    assert _models(base) == _REPO_MODELS
    assert "is not valid JSON; replacing from repo source." in capsys.readouterr().err


def test_an_absent_file_is_copied_verbatim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no existing file the repo source is written unchanged."""
    repo = _repo(tmp_path)
    base = _base(tmp_path)
    insiders = _base(tmp_path, "insiders")
    _links(monkeypatch)
    assert invoke_utils(editors, _arguments(repo, base, insiders)) == 0
    source = repo / "src" / "users" / "default" / "vscode"
    assert (base / "chatLanguageModels.json").read_text() == (
        source / "chatLanguageModels.MacBook.json"
    ).read_text()


def test_the_merge_keeps_machine_entries_and_refreshes_index_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repo entry at index 0 is refreshed in place and a local entry survives."""
    repo = _repo(tmp_path)
    base = _base(tmp_path)
    _links(monkeypatch)
    stale = {"name": "LiteLLM", "stale": True}
    (base / "chatLanguageModels.json").write_text(
        json.dumps([stale, _LOCAL_MODEL]), encoding="utf-8"
    )
    assert invoke_utils(editors, _arguments(repo, base)) == 0
    entries = _models(base)
    assert entries[0] == _REPO_MODELS[0]
    assert _LOCAL_MODEL in entries


def test_a_symlink_is_replaced_by_a_merged_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older generation's symlink is removed before the merge copy lands."""
    repo = _repo(tmp_path)
    base = _base(tmp_path)
    _links(monkeypatch)
    source = repo / "src" / "users" / "default" / "vscode"
    link = base / "chatLanguageModels.json"
    link.symlink_to(source / "chatLanguageModels.MacBook.json")
    unprotected: list[Path] = []
    monkeypatch.setattr(
        editors, "unprotect_symlink", lambda _label, path: unprotected.append(path)
    )
    assert invoke_utils(editors, _arguments(repo, base)) == 0
    assert unprotected == [link]
    assert not link.is_symlink()
    assert _models(base) == _REPO_MODELS


def test_a_document_that_cannot_be_merged_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An object where an array belongs keeps the existing file and warns."""
    repo = _repo(tmp_path)
    base = _base(tmp_path)
    _links(monkeypatch)
    original = json.dumps({"not": "an array"})
    (base / "chatLanguageModels.json").write_text(original, encoding="utf-8")
    assert invoke_utils(editors, _arguments(repo, base)) == 0
    assert (base / "chatLanguageModels.json").read_text() == original
    assert "JSON merge failed for" in capsys.readouterr().err


def test_a_missing_source_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A user with no settings.json anywhere fails instead of skipping it."""
    repo = _repo(tmp_path)
    (repo / "src" / "users" / "default" / "vscode" / "settings.json").unlink()
    base = _base(tmp_path)
    _links(monkeypatch)
    assert invoke_utils(editors, _arguments(repo, base)) == 1
    assert "no first-level entry" in capsys.readouterr().err


def test_an_unknown_verb_is_reported(capsys: pytest.CaptureFixture[str]) -> None:
    """A misspelled verb prints the usage text and exits 1."""
    assert invoke_utils(editors, ("nope",)) == 2
    assert "unknown command 'nope'" in capsys.readouterr().err


def test_a_store_snapshot_is_not_exported_as_the_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store snapshot the caller passed does not become NUCLEUS_REPO_ROOT."""
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setattr(editors.repo, "repository_root", lambda: tmp_path)
    snapshot = Path("/nix/store/abc/nucleus")
    assert editors.repo.live_root(snapshot) == tmp_path
    assert "NUCLEUS_REPO_ROOT" not in os.environ


def test_a_live_root_is_exported_for_the_resolvers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller's live checkout is exported so every resolver reads the same root."""
    monkeypatch.setattr(editors.repo, "repository_root", lambda: tmp_path)
    live = tmp_path / "checkout"
    assert editors.repo.live_root(live) == tmp_path
    assert os.environ["NUCLEUS_REPO_ROOT"] == str(live)
    del os.environ["NUCLEUS_REPO_ROOT"]


def _extension_store(tmp_path: Path, names: Sequence[str]) -> Path:
    """Write a store holding one directory per extension name."""
    store = tmp_path / "store"
    extensions = store / "share" / "vscode" / "extensions"
    extensions.mkdir(parents=True)
    for name in names:
        (extensions / name).mkdir()
    return store


def _flags(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Path]]:
    """Record the protect and unprotect calls instead of setting ``uchg``."""
    recorded: list[tuple[str, Path]] = []

    def record(context: str, path: Path, action: str) -> None:
        """Record one flag change."""
        del context
        recorded.append((action, path))

    monkeypatch.setattr(
        editors, "protect_symlink", lambda context, path: record(context, path, "set")
    )
    monkeypatch.setattr(
        editors,
        "unprotect_symlink",
        lambda context, path: record(context, path, "clear"),
    )
    return recorded


def _sync_extensions(verb: str, store: Path) -> int:
    """Run one extension bridge for a store."""
    return invoke_utils(editors, (verb, "--extension-store", str(store)))


def test_sync_vscode_extensions_links_every_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both channels receive one protected link per store extension."""
    point_home(monkeypatch, tmp_path / "home")
    flags = _flags(monkeypatch)
    store = _extension_store(tmp_path, ["alpha", "beta"])
    source = store / "share" / "vscode" / "extensions"
    assert _sync_extensions("sync-vscode-extensions", store) == 0
    for channel in (".vscode", ".vscode-insiders"):
        directory = tmp_path / "home" / channel / "extensions"
        assert sorted(entry.name for entry in directory.iterdir()) == ["alpha", "beta"]
        for name in ("alpha", "beta"):
            link = directory / name
            assert link.is_symlink()
            assert link.resolve() == (source / name).resolve()
    assert flags == [
        ("set", tmp_path / "home" / ".vscode" / "extensions" / "alpha"),
        ("set", tmp_path / "home" / ".vscode" / "extensions" / "beta"),
        ("set", tmp_path / "home" / ".vscode-insiders" / "extensions" / "alpha"),
        ("set", tmp_path / "home" / ".vscode-insiders" / "extensions" / "beta"),
    ]


def test_sync_cursor_extensions_leaves_a_real_extension_and_prunes_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real entry named by the store stays; a stale link is cleared and removed."""
    point_home(monkeypatch, tmp_path / "home")
    flags = _flags(monkeypatch)
    store = _extension_store(tmp_path, ["alpha", "beta"])
    directory = tmp_path / "home" / ".cursor" / "extensions"
    directory.mkdir(parents=True)
    (directory / "alpha").mkdir()
    (directory / "gone").symlink_to(tmp_path / "vanished")
    (directory / ".obsolete").write_text("", encoding="utf-8")
    (directory / "extensions.json").write_text("[]", encoding="utf-8")
    assert _sync_extensions("sync-cursor-extensions", store) == 0
    assert (directory / "alpha").is_dir()
    assert not (directory / "alpha").is_symlink()
    assert not (directory / "gone").exists()
    assert not (directory / "gone").is_symlink()
    assert not (directory / ".obsolete").exists()
    assert not (directory / "extensions.json").exists()
    assert (directory / "beta").is_symlink()
    assert flags == [("set", directory / "beta"), ("clear", directory / "gone")]


def test_a_wrong_extension_link_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link into an older store generation is cleared and recreated."""
    point_home(monkeypatch, tmp_path / "home")
    flags = _flags(monkeypatch)
    store = _extension_store(tmp_path, ["alpha"])
    directory = tmp_path / "home" / ".cursor" / "extensions"
    directory.mkdir(parents=True)
    stale = tmp_path / "older" / "alpha"
    stale.mkdir(parents=True)
    (directory / "alpha").symlink_to(stale)
    assert _sync_extensions("sync-cursor-extensions", store) == 0
    assert (directory / "alpha").resolve() == (
        store / "share" / "vscode" / "extensions" / "alpha"
    ).resolve()
    assert flags == [("clear", directory / "alpha"), ("set", directory / "alpha")]


def test_a_link_that_reaches_the_store_extension_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link spelled through a redundant ``..`` is converged, so no flag moves.

    WHY: Windows reports a stored absolute target in its extended-length form, so
    only resolving both sides states the same rule on every host.
    """
    point_home(monkeypatch, tmp_path / "home")
    flags = _flags(monkeypatch)
    store = _extension_store(tmp_path, ["alpha"])
    directory = tmp_path / "home" / ".cursor" / "extensions"
    directory.mkdir(parents=True)
    extension = store / "share" / "vscode" / "extensions" / "alpha"
    (directory / "alpha").symlink_to(extension / ".." / "alpha")

    assert _sync_extensions("sync-cursor-extensions", store) == 0
    assert flags == []


def test_an_extension_directory_that_is_a_symlink_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whole-directory link into the store cannot work, so it is an error."""
    point_home(monkeypatch, tmp_path / "home")
    store = _extension_store(tmp_path, ["alpha"])
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    channel = tmp_path / "home" / ".cursor"
    channel.mkdir(parents=True)
    (channel / "extensions").symlink_to(elsewhere)
    assert _sync_extensions("sync-cursor-extensions", store) == 1
    assert (
        f"Cursor extensions: {channel / 'extensions'} is a symlink; "
        "remove it, recreate a directory, and re-apply"
    ) in capsys.readouterr().err


def test_launch_nvim_links_an_executable_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An executable target becomes the launcher link."""
    target = tmp_path / "nvim"
    target.write_text("#!/bin/sh\n", encoding="utf-8")
    target.chmod(0o755)
    bin_dir = tmp_path / "etc" / "nucleus" / "bin"
    monkeypatch.setattr(editors, "_NUCLEUS_BIN", bin_dir)
    assert invoke_utils(editors, ("launch-nvim", str(target))) == 0
    assert (bin_dir / "nvim").resolve() == target.resolve()


def test_launch_nvim_does_nothing_without_an_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A target that is not executable leaves the existing link alone."""
    bin_dir = tmp_path / "etc" / "nucleus" / "bin"
    monkeypatch.setattr(editors, "_NUCLEUS_BIN", bin_dir)
    assert invoke_utils(editors, ("launch-nvim", str(tmp_path / "missing"))) == 0
    assert not bin_dir.exists()


def test_launch_nvim_resolves_the_console_profile_for_an_empty_argument(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The empty argument is the macOS runtime resolution, not a literal path."""
    target = tmp_path / "profile" / "bin" / "nvim"
    target.parent.mkdir(parents=True)
    target.write_text("#!/bin/sh\n", encoding="utf-8")
    target.chmod(0o755)
    monkeypatch.setattr(editors, "_console_nvim", lambda: str(target))
    bin_dir = tmp_path / "etc" / "nucleus" / "bin"
    monkeypatch.setattr(editors, "_NUCLEUS_BIN", bin_dir)
    assert invoke_utils(editors, ("launch-nvim", "")) == 0
    assert (bin_dir / "nvim").resolve() == target.resolve()
