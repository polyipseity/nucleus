"""Pin the editor ports: what they trust, link, converge, and refuse."""

import json
import shutil
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from nucleus.core import jsonio, process, stream
from nucleus_utils import trust_vscode
from nucleus_windows.editors import (
    cursor_manifest,
    pi_trust,
    vscode_config,
    vscode_extension_manifest,
    vscode_setting_manifest,
    vscode_trust,
)

"""Public API of this test module (empty)."""
__all__ = ()


def _repo(tmp_path: Path, paths: list[str] | None) -> Path:
    """Write ``trust-paths.json`` with ``paths`` and return the repository root."""
    root = tmp_path / "repo"
    directory = root / "src" / "nucleus_utils" / "configs"
    directory.mkdir(parents=True, exist_ok=True)
    config: dict[str, object] = {} if paths is None else {"paths": paths}
    (directory / "trust-paths.json").write_text(json.dumps(config), encoding="utf-8")
    return root


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the user home at ``tmp_path`` and return the profile directory."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def _trust_file(home: Path) -> Path:
    """Return the pi trust database path below ``home``."""
    return home / ".pi" / "agent" / "trust.json"


def _project(tmp_path: Path, name: str = "project") -> Path:
    """Create and return a project directory under ``tmp_path``."""
    project = tmp_path / name
    project.mkdir()
    return project


def test_disabled_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A disabled run reports the skip and leaves the database alone."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, [str(_project(tmp_path))])
    pi_trust.set_pi_project_trust(repo_root=repo, enabled=False)
    assert not _trust_file(home).exists()
    assert capsys.readouterr().out == (
        "pi-project-trust: Set-PiProjectTrust: disabled; skipping\n"
    )


def test_missing_path_list_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent shared list is reported and the database stays absent."""
    home = _home(monkeypatch, tmp_path)
    repo = tmp_path / "repo"
    missing = repo / "src" / "nucleus_utils" / "configs" / "trust-paths.json"
    pi_trust.set_pi_project_trust(repo_root=repo)
    assert not _trust_file(home).exists()
    assert capsys.readouterr().err == (
        f"pi-project-trust: warning: Set-PiProjectTrust: trust-paths.json not found "
        f"at {missing}; skipping\n"
    )


def test_empty_path_list_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A list with no paths asks for nothing and says nothing."""
    home = _home(monkeypatch, tmp_path)
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, []))
    assert not _trust_file(home).exists()
    assert capsys.readouterr() == ("", "")


def test_unreadable_path_list_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed shared list is reported and the database is untouched."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(tmp_path, None)
    trust_paths_file = repo / "src" / "nucleus_utils" / "configs" / "trust-paths.json"
    trust_paths_file.write_text("{not json", encoding="utf-8")
    pi_trust.set_pi_project_trust(repo_root=repo)
    assert not _trust_file(home).exists()
    assert capsys.readouterr().err.startswith(
        f"pi-project-trust: warning: Set-PiProjectTrust: could not read "
        f"{trust_paths_file} - {trust_paths_file}: invalid JSON: "
    )


def test_trusts_every_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each listed directory becomes a sorted trusted entry with a trailing newline."""
    home = _home(monkeypatch, tmp_path)
    first = _project(tmp_path, "alpha")
    second = _project(tmp_path, "beta")
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(second), str(first)]))
    # WHY json.dumps: the file holds JSON, and a Windows path carries backslashes
    # the text must escape.
    assert _trust_file(home).read_text(encoding="utf-8") == (
        json.dumps({str(first): True, str(second): True}, indent=2, sort_keys=True)
        + "\n"
    )
    assert capsys.readouterr().out == (
        f"pi-project-trust: Set-PiProjectTrust: trusted 2 path(s) in "
        f"{_trust_file(home)}\n"
    )


def test_expands_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A leading ``~`` names the profile directory, which is what gets stored."""
    home = _home(monkeypatch, tmp_path)
    project = home / "dev"
    project.mkdir()
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, ["~/dev"]))
    assert json.loads(_trust_file(home).read_text(encoding="utf-8")) == {
        str(project): True
    }


def test_skips_a_non_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path that is not an existing directory is named and left out."""
    home = _home(monkeypatch, tmp_path)
    missing = tmp_path / "absent"
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(missing)]))
    assert not _trust_file(home).exists()
    assert capsys.readouterr().out == (
        f"pi-project-trust: Set-PiProjectTrust: skipping {missing} (not a directory)\n"
    )


def test_already_trusted_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An already trusted directory leaves the database untouched."""
    home = _home(monkeypatch, tmp_path)
    project = _project(tmp_path)
    trust_file = _trust_file(home)
    trust_file.parent.mkdir(parents=True)
    document = json.dumps({str(project): True}, indent=2) + "\n"
    trust_file.write_text(document, encoding="utf-8")
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert trust_file.read_text(encoding="utf-8") == document
    assert capsys.readouterr() == ("", "")


def test_keeps_existing_booleans_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing decisions survive, and a non-boolean member is not one of them."""
    home = _home(monkeypatch, tmp_path)
    project = _project(tmp_path)
    other = _project(tmp_path, "other")
    stale = _project(tmp_path, "stale")
    trust_file = _trust_file(home)
    trust_file.parent.mkdir(parents=True)
    trust_file.write_text(
        json.dumps({str(other): False, str(stale): "yes"}), encoding="utf-8"
    )
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert jsonio.read(trust_file) == {str(other): False, str(project): True}


def test_unreadable_trust_file_warns_and_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed database is reported, then rewritten with the new entry."""
    home = _home(monkeypatch, tmp_path)
    project = _project(tmp_path)
    trust_file = _trust_file(home)
    trust_file.parent.mkdir(parents=True)
    trust_file.write_text("{not json", encoding="utf-8")
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(project)]))
    err = capsys.readouterr().err
    assert err.startswith(
        f"pi-project-trust: warning: Set-PiProjectTrust: could not read {trust_file} "
        f"- {trust_file}: invalid JSON: "
    )
    assert jsonio.read(trust_file) == {str(project): True}


def test_write_failure_warns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A database that cannot be written is reported and does not fail the apply."""
    home = _home(monkeypatch, tmp_path)
    project = _project(tmp_path)

    def refuse(path: Path, value: jsonio.JSON) -> None:
        """Refuse every write, as a full disk would."""
        raise OSError("disk is full")

    monkeypatch.setattr(pi_trust.jsonio, "write_atomic", refuse)
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert not _trust_file(home).exists()
    assert capsys.readouterr().err == (
        f"pi-project-trust: warning: Set-PiProjectTrust: {_trust_file(home)} "
        "- disk is full\n"
    )


def _appdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``%APPDATA%`` at ``tmp_path`` and return the directory."""
    app_data = tmp_path / "appdata"
    app_data.mkdir()
    monkeypatch.setenv("APPDATA", str(app_data))
    return app_data


def _vscode_db(app_data: Path, channel: str = "Code") -> Path:
    """Create and return ``channel``'s trust database below ``app_data``."""
    database = app_data / channel / "User" / "globalStorage" / "state.vscdb"
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
        connection.commit()
    finally:
        connection.close()
    return database


def _windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend to run on Windows, where the trust database is written."""
    monkeypatch.setattr(sys, "platform", "win32")


def _raw_stored(db: Path) -> str | None:
    """Return the unparsed trust value stored in ``db``, or ``None`` when absent."""
    connection = sqlite3.connect(db)
    try:
        row = connection.execute(
            "SELECT value FROM ItemTable WHERE key = ?",
            (trust_vscode.TRUST_KEY,),
        ).fetchone()
    finally:
        connection.close()
    return None if row is None else str(row[0])


def _store(db: Path, model: jsonio.JSON) -> None:
    """Write ``model`` into the trust row of ``db``."""
    connection = sqlite3.connect(db)
    try:
        connection.execute(
            "INSERT OR REPLACE INTO ItemTable (key, value) VALUES (?, ?)",
            (trust_vscode.TRUST_KEY, json.dumps(model)),
        )
        connection.commit()
    finally:
        connection.close()


def _stored(db: Path) -> jsonio.JSON | None:
    """Return the trust model stored in ``db``, or ``None`` when it holds none."""
    raw = _raw_stored(db)
    return None if raw is None else cast("jsonio.JSON", json.loads(raw))


def test_vscode_disabled_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A disabled run reports the skip and leaves the database alone."""
    app_data = _appdata(monkeypatch, tmp_path)
    database = _vscode_db(app_data)
    vscode_trust.set_vscode_workspace_trust(
        repo_root=_repo(tmp_path, [str(_project(tmp_path))]), enabled=False
    )
    assert _stored(database) is None
    assert capsys.readouterr().out == (
        "vscode-workspace-trust: Set-VSCodeWorkspaceTrust: disabled; skipping\n"
    )


def test_vscode_missing_path_list_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent shared list is reported and no database is touched."""
    app_data = _appdata(monkeypatch, tmp_path)
    database = _vscode_db(app_data)
    repo = tmp_path / "repo"
    missing = repo / "src" / "nucleus_utils" / "configs" / "trust-paths.json"
    vscode_trust.set_vscode_workspace_trust(repo_root=repo)
    assert _stored(database) is None
    assert capsys.readouterr().err == (
        f"vscode-workspace-trust: warning: Set-VSCodeWorkspaceTrust: "
        f"trust-paths.json not found at {missing}; skipping\n"
    )


def test_vscode_unreadable_path_list_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed shared list is reported and no database is touched."""
    app_data = _appdata(monkeypatch, tmp_path)
    database = _vscode_db(app_data)
    repo = _repo(tmp_path, None)
    trust_paths_file = repo / "src" / "nucleus_utils" / "configs" / "trust-paths.json"
    trust_paths_file.write_text("{not json", encoding="utf-8")
    vscode_trust.set_vscode_workspace_trust(repo_root=repo)
    assert _stored(database) is None
    assert capsys.readouterr().err.startswith(
        f"vscode-workspace-trust: warning: could not read "
        f"{trust_paths_file} - {trust_paths_file}: invalid JSON: "
    )


def test_vscode_empty_path_list_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A list with no paths asks for nothing and says nothing."""
    app_data = _appdata(monkeypatch, tmp_path)
    database = _vscode_db(app_data)
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, []))
    assert _stored(database) is None
    assert capsys.readouterr() == ("", "")


def test_vscode_trusts_every_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each listed directory becomes one trust entry per existing channel."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    stable = _vscode_db(app_data)
    insiders = _vscode_db(app_data, "Code - Insiders")
    first = _project(tmp_path, "alpha")
    second = _project(tmp_path, "beta")
    vscode_trust.set_vscode_workspace_trust(
        repo_root=_repo(tmp_path, [str(first), str(second)])
    )
    # WHY uri_path: VS Code stores a file URI's path, and
    # test_vscode_uri_path_lowercases_the_drive_letter pins that spelling.
    expected = {
        "uriTrustInfo": [
            {
                "uri": {
                    "$mid": 1,
                    "path": trust_vscode.uri_path(first),
                    "scheme": "file",
                },
                "trusted": True,
            },
            {
                "uri": {
                    "$mid": 1,
                    "path": trust_vscode.uri_path(second),
                    "scheme": "file",
                },
                "trusted": True,
            },
        ]
    }
    assert _stored(stable) == expected
    assert _stored(insiders) == expected
    assert capsys.readouterr().out == (
        f"vscode-workspace-trust: trusted 2 path(s) in {stable}\n"
        f"vscode-workspace-trust: trusted 2 path(s) in {insiders}\n"
    )


def test_vscode_expands_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A leading ``~/`` names the profile directory, which is what gets stored."""
    _windows(monkeypatch)
    home = _home(monkeypatch, tmp_path)
    database = _vscode_db(_appdata(monkeypatch, tmp_path))
    project = home / "dev"
    project.mkdir()
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, ["~/dev"]))
    assert _stored(database) == {
        "uriTrustInfo": [
            {
                "uri": {
                    "$mid": 1,
                    "path": trust_vscode.uri_path(project),
                    "scheme": "file",
                },
                "trusted": True,
            }
        ]
    }


def test_vscode_skips_a_missing_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path that does not exist is named and left out."""
    database = _vscode_db(_appdata(monkeypatch, tmp_path))
    missing = tmp_path / "absent"
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(missing)]))
    assert _stored(database) is None
    assert capsys.readouterr().out == (
        f"vscode-workspace-trust: skipping {missing} (not a directory)\n"
    )


def test_vscode_absent_database_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A channel that was never launched has no database and nothing is reported."""
    app_data = _appdata(monkeypatch, tmp_path)
    vscode_trust.set_vscode_workspace_trust(
        repo_root=_repo(tmp_path, [str(_project(tmp_path))])
    )
    assert not (app_data / "Code").exists()
    assert capsys.readouterr() == ("", "")


def test_vscode_without_appdata_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host with no application-data directory has no VS Code state to write."""
    monkeypatch.delenv("APPDATA", raising=False)
    project = _project(tmp_path)
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert not (tmp_path / "appdata").exists()
    assert capsys.readouterr() == ("", "")


def test_vscode_already_trusted_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An already trusted directory leaves the database untouched."""
    _windows(monkeypatch)
    database = _vscode_db(_appdata(monkeypatch, tmp_path))
    project = _project(tmp_path)
    model = {
        "uriTrustInfo": [
            {
                "uri": {
                    "$mid": 1,
                    "path": trust_vscode.uri_path(project),
                    "scheme": "file",
                },
                "trusted": True,
            }
        ]
    }
    _store(database, model)
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert _stored(database) == model
    assert capsys.readouterr() == ("", "")


def test_vscode_keeps_the_rest_of_the_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Members other than ``uriTrustInfo`` survive, and a non-file URI is no match."""
    _windows(monkeypatch)
    database = _vscode_db(_appdata(monkeypatch, tmp_path))
    project = _project(tmp_path)
    _store(
        database,
        {
            "uriTrustInfo": [
                {
                    "uri": {
                        "$mid": 1,
                        "path": trust_vscode.uri_path(project),
                        "scheme": "vscode-vfs",
                    }
                }
            ],
            "authSessionInfo": {"recent": "kept"},
        },
    )
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert _stored(database) == {
        "uriTrustInfo": [
            {
                "uri": {
                    "$mid": 1,
                    "path": trust_vscode.uri_path(project),
                    "scheme": "vscode-vfs",
                }
            },
            {
                "uri": {
                    "$mid": 1,
                    "path": trust_vscode.uri_path(project),
                    "scheme": "file",
                },
                "trusted": True,
            },
        ],
        "authSessionInfo": {"recent": "kept"},
    }


def test_vscode_unreadable_model_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stored value that is not JSON is reported and left in place."""
    _windows(monkeypatch)
    database = _vscode_db(_appdata(monkeypatch, tmp_path))
    project = _project(tmp_path)
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "INSERT INTO ItemTable (key, value) VALUES (?, ?)",
            (trust_vscode.TRUST_KEY, "{not json"),
        )
        connection.commit()
    finally:
        connection.close()
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(project)]))
    err = capsys.readouterr().err
    assert err.startswith(
        f"vscode-workspace-trust: warning: {database} - {database}: invalid JSON: "
    )
    assert _raw_stored(database) == "{not json"


def test_vscode_unreadable_database_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A locked or corrupt database is reported and does not fail the apply."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    database = _vscode_db(app_data)
    database.write_text("not a database", encoding="utf-8")
    project = _project(tmp_path)
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert capsys.readouterr().err.startswith(
        f"vscode-workspace-trust: warning: {database} - "
    )


def test_vscode_write_stays_off_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The trust database is Windows-only state, so another host writes nothing."""
    database = _vscode_db(_appdata(monkeypatch, tmp_path))
    project = _project(tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert _stored(database) is None
    assert capsys.readouterr() == ("", "")


def test_vscode_uri_path_lowercases_the_drive_letter(
    tmp_path: Path,
) -> None:
    """VS Code spells a Windows path as a lowercase drive letter and forward slashes."""
    assert trust_vscode.uri_path(Path("C:/Users/me/dev")) == "/c:/Users/me/dev"


def _extensions_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the profile directory at ``tmp_path`` and return it."""
    home = _home(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    return home


def _lockfile(tmp_path: Path, versions: dict[str, str]) -> Path:
    """Write a lockfile pinning ``versions`` under ``suggestions.vscode``."""
    root = tmp_path / "repo"
    directory = root / "src" / "lockfiles"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "lockfile.json").write_text(
        json.dumps({"suggestions": {"vscode": versions}}), encoding="utf-8"
    )
    return root


def _cli(monkeypatch: pytest.MonkeyPatch) -> str:
    """Resolve every VS Code CLI to one fake path and return it."""
    cli = "/fake/code"
    monkeypatch.setattr(shutil, "which", lambda _name: cli)
    return cli


def _record(
    monkeypatch: pytest.MonkeyPatch, *, stdout: str = "", returncode: int = 0
) -> list[list[str]]:
    """Record every spawned argv and answer ``returncode``."""
    calls: list[list[str]] = []
    result = process.Completed(
        argv=("code",), returncode=returncode, stdout=stdout, stderr=""
    )

    def run(argv: list[str], **_options: object) -> process.Completed:
        """Record ``argv`` and answer the configured result."""
        calls.append(list(argv))
        return result

    monkeypatch.setattr(stream, "run", run)
    return calls


def test_extension_sync_stays_off_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Extension directories are Windows state, so another host converges nothing."""
    _home(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda _name: "/fake/code")
    calls = _record(monkeypatch)
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=_lockfile(tmp_path, {}), enabled=True
    )
    assert calls == []
    assert capsys.readouterr() == ("", "")


def test_extension_sync_skips_a_missing_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A CLI absent from PATH is named and skipped so bootstrap can proceed."""
    _extensions_home(monkeypatch, tmp_path)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    calls = _record(monkeypatch)
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=_lockfile(tmp_path, {}), enabled=True
    )
    assert calls == []
    assert capsys.readouterr().out == (
        "vscode-extensions: Skipping VS Code stable extension sync: 'code' not "
        "found in PATH.\n"
        "vscode-extensions: Skipping VS Code insiders extension sync: "
        "'code-insiders' not found in PATH.\n"
    )


def test_extension_sync_installs_every_managed_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each managed extension is installed pinned, force, and pre-release."""
    _extensions_home(monkeypatch, tmp_path)
    cli = _cli(monkeypatch)
    calls = _record(monkeypatch)
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=_lockfile(
            tmp_path,
            {
                "charliermarsh.ruff": "1.2.3",
                "myriad-dreamin.tinymist": "0.5.0",
            },
        ),
        enabled=True,
    )
    installs = [call for call in calls if call[1] == "--install-extension"]
    assert len(installs) == 2 * len(vscode_extension_manifest._MANAGED)
    assert [
        cli,
        "--install-extension",
        "charliermarsh.ruff@1.2.3",
        "--pre-release",
        "--force",
    ] in installs
    assert [
        cli,
        "--install-extension",
        "myriad-dreamin.tinymist@0.5.0",
        "--force",
    ] in installs
    assert [
        cli,
        "--install-extension",
        "asvetliakov.vscode-neovim",
        "--pre-release",
        "--force",
    ] in installs


def test_extension_sync_installs_unpinned_without_a_lockfile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent lockfile leaves every extension unpinned."""
    _extensions_home(monkeypatch, tmp_path)
    cli = _cli(monkeypatch)
    calls = _record(monkeypatch)
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=tmp_path / "repo", enabled=True
    )
    assert calls[0] == [
        cli,
        "--install-extension",
        "asvetliakov.vscode-neovim",
        "--pre-release",
        "--force",
    ]


def test_extension_sync_uninstalls_every_managed_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disabled run removes the managed set and leaves every folder alone."""
    home = _extensions_home(monkeypatch, tmp_path)
    cli = _cli(monkeypatch)
    calls = _record(monkeypatch)
    folder = home / ".vscode" / "extensions" / "unmanaged.tool-1.0.0"
    folder.mkdir(parents=True)
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=_lockfile(tmp_path, {}), enabled=False
    )
    assert len(calls) == 2 * len(vscode_extension_manifest._MANAGED)
    assert calls[0] == [
        cli,
        "--uninstall-extension",
        "asvetliakov.vscode-neovim",
    ]
    assert folder.is_dir()


def test_extension_sync_prunes_unmanaged_and_stale_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Folders outside the list, and folders off their pin, are deleted."""
    home = _extensions_home(monkeypatch, tmp_path)
    _cli(monkeypatch)
    _record(monkeypatch)
    extensions = home / ".vscode" / "extensions"
    pinned = extensions / "charliermarsh.ruff-1.2.3"
    stale = extensions / "charliermarsh.ruff-0.9.0"
    unmanaged = extensions / "someone.else-1.0.0"
    for folder in (pinned, stale, unmanaged):
        folder.mkdir(parents=True)
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=_lockfile(tmp_path, {"charliermarsh.ruff": "1.2.3"}), enabled=True
    )
    assert pinned.is_dir()
    assert not stale.exists()
    assert not unmanaged.exists()
    assert capsys.readouterr().out == (
        "vscode-extensions: pruned stale version folder: "
        "charliermarsh.ruff-0.9.0 (stable)\n"
        "vscode-extensions: pruned non-managed folder: someone.else-1.0.0 (stable)\n"
    )


def test_extension_sync_discards_the_derived_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``extensions.json`` and ``.obsolete`` are dropped so the next launch re-resolves."""
    home = _extensions_home(monkeypatch, tmp_path)
    _cli(monkeypatch)
    _record(monkeypatch)
    extensions = home / ".vscode" / "extensions"
    extensions.mkdir(parents=True)
    for name in ("extensions.json", ".obsolete"):
        (extensions / name).write_text("{}", encoding="utf-8")
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=_lockfile(tmp_path, {}), enabled=True
    )
    assert list(extensions.iterdir()) == []


def test_extension_sync_without_an_extension_directory_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A channel never launched has no directory, and nothing is pruned there."""
    _extensions_home(monkeypatch, tmp_path)
    _cli(monkeypatch)
    _record(monkeypatch)
    vscode_extension_manifest.sync_vscode_extension_manifest(
        repo_root=_lockfile(tmp_path, {}), enabled=True
    )
    assert capsys.readouterr() == ("", "")


def test_extension_install_failure_reports_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An install the CLI refuses aborts the sync with both streams on one line."""
    _extensions_home(monkeypatch, tmp_path)
    _cli(monkeypatch)
    _record(monkeypatch, stdout="boom\n", returncode=1)
    with pytest.raises(vscode_extension_manifest.ExtensionManifestError) as raised:
        vscode_extension_manifest.sync_vscode_extension_manifest(
            repo_root=_lockfile(tmp_path, {}), enabled=True
        )
    expected = (
        "VS Code extension install failed: asvetliakov.vscode-neovim (exit 1) — boom"
    )
    assert str(raised.value) == expected
    assert capsys.readouterr().err == f"vscode-extensions: error: {expected}\n"


def test_extension_uninstall_failure_reports_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An uninstall the CLI refuses aborts the sync with its exit status."""
    _extensions_home(monkeypatch, tmp_path)
    _cli(monkeypatch)
    _record(monkeypatch, stdout="gone", returncode=3)
    with pytest.raises(vscode_extension_manifest.ExtensionManifestError) as raised:
        vscode_extension_manifest.sync_vscode_extension_manifest(
            repo_root=_lockfile(tmp_path, {}), enabled=False
        )
    expected = (
        "VS Code extension uninstall failed: asvetliakov.vscode-neovim (exit 3) — gone"
    )
    assert str(raised.value) == expected
    assert capsys.readouterr().err == f"vscode-extensions: error: {expected}\n"


def _vscode_overlay(tmp_path: Path, *, user: str = "default") -> Path:
    """Write the VS Code overlay of ``user`` and return the repository root."""
    root = tmp_path / "config-repo"
    directory = root / "src" / "users" / user / "vscode"
    directory.mkdir(parents=True)
    for name, body in (
        ("chatLanguageModels.Windows.json", "[]"),
        ("keybindings.Windows.json", "[]"),
        ("mcp.json", "{}"),
        ("settings.json", "{}"),
        ("tasks.json", "{}"),
    ):
        (directory / name).write_text(body, encoding="utf-8")
    for name in ("copilot-memories", "profiles", "prompts", "snippets"):
        (directory / name).mkdir()
    return root


def _user_dir(app_data: Path, channel: str = "Code") -> Path:
    """Return ``channel``'s VS Code ``User`` data directory below ``app_data``."""
    return app_data / channel / "User"


def _target(link: Path) -> Path:
    r"""Return what ``link`` points at, after lifting the link's protection.

    WHY the lift: a Windows link carrying the delete-protection ACE answers
    ``os.readlink`` with ``WinError 5``, so a link the product just protected is
    readable only once its ACE is cleared. WHY the strip: a link created from a
    drive path is read back in the Win32 extended-length form, which names the
    same file but never equals the plain path the repo holds.
    """
    vscode_config._set_delete_protection(link, remove=True)
    return Path(str(link.readlink()).removeprefix("\\\\?\\"))


def _icacls_and_reg(
    monkeypatch: pytest.MonkeyPatch,
    *,
    developer_mode: bool = False,
    elevated: bool = False,
    icacls_ok: bool = True,
) -> list[list[str]]:
    """Answer the Developer Mode probe and every ``icacls`` call, recording both."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        vscode_config.ctypes,
        "windll",
        SimpleNamespace(
            shell32=SimpleNamespace(IsUserAnAdmin=lambda: 1 if elevated else 0)
        ),
        raising=False,
    )
    calls: list[list[str]] = []

    def run(argv: list[str], **_options: object) -> process.Completed:
        """Record ``argv`` and answer as the real probe or ``icacls`` would."""
        calls.append(list(argv))
        if Path(argv[0]).stem == "reg":
            stdout = (
                "    AllowDevelopmentWithoutDevLicense    REG_DWORD    0x1"
                if developer_mode
                else ""
            )
            return process.Completed(
                argv=tuple(argv),
                returncode=0 if developer_mode else 1,
                stdout=stdout,
                stderr="",
            )
        return process.Completed(
            argv=tuple(argv),
            returncode=0 if icacls_ok else 5,
            stdout="",
            stderr="" if icacls_ok else "denied",
        )

    monkeypatch.setattr(vscode_config.stream, "run", run)
    return calls


def test_vscode_config_disabled_removes_only_managed_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected_links: set[str],
) -> None:
    """A disabled run unlinks what the repo owns and keeps a link pointing elsewhere."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path)
    user_dir = _user_dir(app_data)
    user_dir.mkdir(parents=True)
    managed = user_dir / "settings.json"
    managed.symlink_to(repo / "src" / "users" / "default" / "vscode" / "settings.json")
    foreign = user_dir / "mcp.json"
    foreign.symlink_to(tmp_path / "elsewhere.json")
    vscode_config.sync_vscode_config(repo_root=repo, enabled=False)
    assert not managed.exists()
    assert foreign.is_symlink()
    assert capsys.readouterr().out == (
        f"vscode-config: removed VS Code config file symlink: {managed}\n"
    )


def test_vscode_config_links_every_managed_item(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected_links: set[str],
) -> None:
    """Each channel gets a symlink per managed file and directory, and both channels alike."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    source = repo / "src" / "users" / "me" / "vscode"
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    for channel in ("Code", "Code - Insiders"):
        user_dir = _user_dir(app_data, channel)
        assert _target(user_dir / "keybindings.json") == (
            source / "keybindings.Windows.json"
        )
        assert _target(user_dir / "settings.json") == source / "settings.json"
        assert _target(user_dir / "snippets") == source / "snippets"
        memories = user_dir / "globalStorage/github.copilot-chat/memory-tool/memories"
        assert _target(memories) == source / "copilot-memories"
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 * (len(vscode_config._MANAGED_FILES) + 4 + 1)
    assert lines[0] == (
        f"vscode-config: linked VS Code config file: "
        f"{_user_dir(app_data) / 'keybindings.json'} -> "
        f"{source / 'keybindings.Windows.json'}"
    )


def test_vscode_config_correct_symlink_is_a_noop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected_links: set[str],
) -> None:
    """An item already pointing at its repo source is left untouched and unreported."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    source = repo / "src" / "users" / "me" / "vscode"
    user_dir = _user_dir(app_data)
    user_dir.mkdir(parents=True)
    (user_dir / "settings.json").symlink_to(source / "settings.json")
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    assert _target(user_dir / "settings.json") == source / "settings.json"
    assert str(user_dir / "settings.json") not in capsys.readouterr().out


def test_vscode_config_replaces_a_wrong_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A symlink to any other target is replaced by the correct one."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    source = repo / "src" / "users" / "me" / "vscode"
    user_dir = _user_dir(app_data)
    user_dir.mkdir(parents=True)
    (user_dir / "tasks.json").symlink_to(tmp_path / "old-tasks.json")
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    assert _target(user_dir / "tasks.json") == source / "tasks.json"


def test_a_link_that_reaches_the_source_is_the_same_link(tmp_path: Path) -> None:
    """A link spelled differently from its source still names the same file.

    WHY: Windows stores a link made from a drive path in the extended-length form
    and reports it back that way, so comparing the stored text never matched the
    plain source path and every apply rewrote a converged link.
    """
    source = tmp_path / "settings.json"
    source.write_text("{}", encoding="utf-8")
    link = tmp_path / "nested" / "link.json"
    link.parent.mkdir()
    link.symlink_to("../settings.json")
    assert vscode_config._same_target(link, source)
    assert not vscode_config._same_target(link, tmp_path / "tasks.json")


def test_vscode_config_real_file_reports_and_stops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected_links: set[str],
) -> None:
    """A real file where a managed symlink belongs is reported, and the run stops."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    source = repo / "src" / "users" / "me" / "vscode"
    user_dir = _user_dir(app_data)
    user_dir.mkdir(parents=True)
    link = user_dir / "settings.json"
    link.write_text("{}", encoding="utf-8")
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    assert not link.is_symlink()
    assert not (user_dir / "tasks.json").exists()
    assert capsys.readouterr().err == (
        f"vscode-config: error: Sync-VSCodeConfig: {link} is not a managed symlink — "
        f"merge any wanted content into {source / 'settings.json'} and remove it, "
        "then re-run apply.\n"
    )


def test_vscode_config_merges_chat_language_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Repo entries replace a same-name entry and append, keeping VS Code's own entry."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    source = repo / "src" / "users" / "me" / "vscode"
    (source / "chatLanguageModels.Windows.json").write_text(
        json.dumps(
            [{"name": "LiteLLM", "vendor": "customendpoint"}, {"name": "Ollama"}]
        ),
        encoding="utf-8",
    )
    user_dir = _user_dir(app_data)
    user_dir.mkdir(parents=True)
    destination = user_dir / "chatLanguageModels.json"
    destination.write_text(
        json.dumps([{"name": "litellm"}, {"name": "Machine"}]),
        encoding="utf-8",
    )
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    assert jsonio.read(destination) == [
        {"name": "LiteLLM", "vendor": "customendpoint"},
        {"name": "Machine"},
        {"name": "Ollama"},
    ]
    assert (
        f"vscode-config: merged chatLanguageModels from "
        f"{source / 'chatLanguageModels.Windows.json'} to {destination}"
    ) in (capsys.readouterr().out)


def test_vscode_config_merge_replaces_a_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leftover symlink is removed before the merge, so a regular file is written."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    source = repo / "src" / "users" / "me" / "vscode"
    (source / "chatLanguageModels.Windows.json").write_text(
        json.dumps([{"name": "LiteLLM"}]), encoding="utf-8"
    )
    user_dir = _user_dir(app_data)
    user_dir.mkdir(parents=True)
    destination = user_dir / "chatLanguageModels.json"
    destination.symlink_to(tmp_path / "old-models.json")
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    assert not destination.is_symlink()
    assert jsonio.read(destination) == [{"name": "LiteLLM"}]


def test_vscode_config_disabled_warns_about_chat_language_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The merge-managed file is never deleted by a removal run, only reported."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path)
    user_dir = _user_dir(app_data)
    user_dir.mkdir(parents=True)
    destination = user_dir / "chatLanguageModels.json"
    destination.write_text("[]", encoding="utf-8")
    vscode_config.sync_vscode_config(repo_root=repo, enabled=False)
    assert destination.read_text(encoding="utf-8") == "[]"
    assert capsys.readouterr().err == (
        f"vscode-config: warning: chatLanguageModels.json at {destination} was "
        "previously managed. Delete manually if no longer needed.\n"
    )


def test_vscode_config_without_appdata_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host with no application-data directory has no channel to converge."""
    monkeypatch.delenv("APPDATA", raising=False)
    vscode_config.sync_vscode_config(repo_root=_vscode_overlay(tmp_path), enabled=True)
    assert not (tmp_path / "appdata").exists()
    assert capsys.readouterr() == ("", "")


def test_vscode_config_missing_source_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An overlay that supplies no managed file is a hard error naming both paths."""
    _appdata(monkeypatch, tmp_path)
    repo = tmp_path / "empty-repo"
    tried = repo / "src" / "users" / "me" / "vscode" / "keybindings.Windows.json"
    default = repo / "src" / "users" / "default" / "vscode" / "keybindings.Windows.json"
    with pytest.raises(vscode_config.VSCodeConfigError) as raised:
        vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no first-level entry for user 'me', config 'vscode', "
        f"relative path 'keybindings.Windows.json' (tried '{tried}' and '{default}')"
    )


def test_vscode_config_requires_developer_mode_or_elevation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without either privilege the run refuses before touching any channel."""
    app_data = _appdata(monkeypatch, tmp_path)
    _icacls_and_reg(monkeypatch)
    with pytest.raises(vscode_config.VSCodeConfigError) as raised:
        vscode_config.sync_vscode_config(
            repo_root=_vscode_overlay(tmp_path), enabled=True
        )
    assert str(raised.value) == (
        "Sync-VSCodeConfig requires Developer Mode or an elevated session to create "
        "symlinks.  Enable Developer Mode in Settings -> System -> For Developers."
    )
    assert not _user_dir(app_data).exists()


def test_vscode_config_developer_mode_allows_linking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Developer Mode alone is enough, and each created symlink is protected."""
    app_data = _appdata(monkeypatch, tmp_path)
    calls = _icacls_and_reg(monkeypatch, developer_mode=True)
    vscode_config.sync_vscode_config(repo_root=_vscode_overlay(tmp_path), enabled=True)
    assert (_user_dir(app_data) / "settings.json").is_symlink()
    assert any("/deny" in call for call in calls)


def test_vscode_config_acl_failure_reports_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An ``icacls`` refusal names the link and the captured stream."""
    _appdata(monkeypatch, tmp_path)
    _icacls_and_reg(monkeypatch, elevated=True, icacls_ok=False)
    repo = _vscode_overlay(tmp_path, user="me")
    link = _user_dir(tmp_path / "appdata") / "keybindings.json"
    with pytest.raises(vscode_config.VSCodeConfigError) as raised:
        vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    expected = f"could not apply delete-protection ACL to {link} : denied"
    assert str(raised.value) == expected
    assert capsys.readouterr().err == f"vscode-config: error: {expected}\n"


def test_vscode_config_missing_file_in_a_present_entry_raises(
    tmp_path: Path,
) -> None:
    """A nested relative path inside a first-level entry reports what it resolved."""
    repo = _vscode_overlay(tmp_path, user="me")
    resolved = repo / "src" / "users" / "me" / "vscode" / "snippets" / "nested.json"
    with pytest.raises(vscode_config.VSCodeConfigError) as raised:
        vscode_config._resolve_file(repo, "me", "snippets/nested.json")
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no source found for user 'me', config 'vscode', "
        f"relative path 'snippets/nested.json' (resolved '{resolved}')"
    )


def test_vscode_config_missing_directory_entry_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A managed directory no overlay supplies is a hard error naming both paths."""
    _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    per_user = repo / "src" / "users" / "me" / "vscode" / "snippets"
    default = repo / "src" / "users" / "default" / "vscode" / "snippets"
    per_user.rmdir()
    with pytest.raises(vscode_config.VSCodeConfigError) as raised:
        vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    assert str(raised.value) == (
        "Resolve-UserConfigFirstLevelEntry: no source found for user 'me', "
        f"config 'vscode', entry 'snippets' (tried '{per_user}' and '{default}')"
    )


def _settings(app_data: Path, channel: str = "Code") -> Path:
    """Return ``channel``'s settings file below ``app_data``."""
    return app_data / channel / "User" / "settings.json"


def _write_settings(path: Path, settings: object) -> None:
    """Write ``settings`` as JSON to the settings file ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings), encoding="utf-8")


def _read_settings(path: Path) -> dict[str, object]:
    """Return the settings object stored in ``path``."""
    settings: dict[str, object] = cast(
        "dict[str, object]", json.loads(path.read_text(encoding="utf-8"))
    )
    return settings


def test_vscode_settings_write_managed_keys_on_both_channels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The managed keys reach both channels and an unmanaged key survives."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    _write_settings(_settings(app_data), {"editor.tabSize": 2})
    vscode_setting_manifest.sync_vscode_setting_manifest()
    assert _read_settings(_settings(app_data)) == {
        "editor.fontSize": 14,
        "editor.tabSize": 2,
        "nix.enableLanguageServer": True,
        "rust-analyzer.check.command": "clippy",
        "workbench.colorTheme": "Default Dark Modern",
    }
    assert _read_settings(_settings(app_data, "Code - Insiders")) == {
        "editor.fontSize": 14,
        "nix.enableLanguageServer": True,
        "rust-analyzer.check.command": "clippy",
        "workbench.colorTheme": "Default Dark Modern",
    }
    assert capsys.readouterr() == ("", "")


def test_vscode_settings_enabled_creates_a_missing_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A channel that never ran gets its settings directory and file created."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    vscode_setting_manifest.sync_vscode_setting_manifest()
    assert _read_settings(_settings(app_data)) == {
        "editor.fontSize": 14,
        "nix.enableLanguageServer": True,
        "rust-analyzer.check.command": "clippy",
        "workbench.colorTheme": "Default Dark Modern",
    }


def test_vscode_settings_disabled_removes_only_managed_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cleanup drops the managed keys and keeps every unmanaged one."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    settings = _settings(app_data)
    _write_settings(
        settings,
        {
            "editor.fontSize": 12,
            "editor.tabSize": 2,
            "nix.enableLanguageServer": False,
        },
    )
    vscode_setting_manifest.sync_vscode_setting_manifest(enabled=False)
    assert _read_settings(settings) == {"editor.tabSize": 2}


def test_vscode_settings_disabled_deletes_an_emptied_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A settings file left holding nothing is deleted, not written back empty."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    settings = _settings(app_data)
    _write_settings(settings, {"editor.fontSize": 14})
    vscode_setting_manifest.sync_vscode_setting_manifest(enabled=False)
    assert not settings.exists()


def test_vscode_settings_disabled_creates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cleanup never creates a settings directory a channel never had."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    vscode_setting_manifest.sync_vscode_setting_manifest(enabled=False)
    assert list(app_data.iterdir()) == []


def test_vscode_settings_blank_file_gets_the_managed_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whitespace-only settings file is an empty object, so it is converged."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    settings = _settings(app_data)
    settings.parent.mkdir(parents=True)
    settings.write_text("  \n", encoding="utf-8")
    vscode_setting_manifest.sync_vscode_setting_manifest()
    assert _read_settings(settings)["workbench.colorTheme"] == "Default Dark Modern"


def test_vscode_settings_non_object_file_gets_the_managed_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A settings document that is not an object cannot carry a key, so it is replaced."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    settings = _settings(app_data)
    _write_settings(settings, [1, 2])
    vscode_setting_manifest.sync_vscode_setting_manifest()
    assert _read_settings(settings) == {
        "editor.fontSize": 14,
        "nix.enableLanguageServer": True,
        "rust-analyzer.check.command": "clippy",
        "workbench.colorTheme": "Default Dark Modern",
    }


def test_vscode_settings_unparseable_file_reports_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Malformed JSON raises an error naming the settings file."""
    _windows(monkeypatch)
    app_data = _appdata(monkeypatch, tmp_path)
    settings = _settings(app_data)
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json", encoding="utf-8")
    with pytest.raises(vscode_setting_manifest.VSCodeSettingManifestError) as raised:
        vscode_setting_manifest.sync_vscode_setting_manifest()
    assert str(raised.value) == (
        f"Failed to parse VS Code settings JSON at '{settings}'."
    )


def test_vscode_settings_write_stays_off_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Settings below %APPDATA% are Windows state, so another host writes nothing."""
    app_data = _appdata(monkeypatch, tmp_path)
    settings = _settings(app_data)
    _write_settings(settings, {"editor.tabSize": 2})
    monkeypatch.setattr(sys, "platform", "linux")
    vscode_setting_manifest.sync_vscode_setting_manifest()
    vscode_setting_manifest.sync_vscode_setting_manifest(enabled=False)
    assert _read_settings(settings) == {"editor.tabSize": 2}
    assert capsys.readouterr() == ("", "")


def test_vscode_settings_without_appdata_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without an application-data directory there is no settings file to converge."""
    _windows(monkeypatch)
    monkeypatch.delenv("APPDATA", raising=False)
    vscode_setting_manifest.sync_vscode_setting_manifest()
    assert capsys.readouterr() == ("", "")


def _cursor_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the profile directory at ``tmp_path`` and pretend to run on Windows."""
    home = _home(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    return home


def _cursor_lockfile(tmp_path: Path, versions: dict[str, str]) -> Path:
    """Write a lockfile pinning ``versions`` under ``suggestions.cursor``."""
    root = tmp_path / "repo"
    directory = root / "src" / "lockfiles"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "lockfile.json").write_text(
        json.dumps({"suggestions": {"cursor": versions}}), encoding="utf-8"
    )
    return root


def _cursor_cli(monkeypatch: pytest.MonkeyPatch) -> str:
    """Resolve the Cursor CLI to one fake path and return it."""
    cli = "/fake/cursor"
    monkeypatch.setattr(shutil, "which", lambda _name: cli)
    return cli


def _cursor_record(
    monkeypatch: pytest.MonkeyPatch, *, stdout: str = "", returncode: int = 0
) -> list[list[str]]:
    """Record every spawned argv and answer ``returncode``."""
    calls: list[list[str]] = []
    result = process.Completed(
        argv=("cursor",), returncode=returncode, stdout=stdout, stderr=""
    )

    def run(argv: list[str], **_options: object) -> process.Completed:
        """Record ``argv`` and answer the configured result."""
        calls.append(list(argv))
        return result

    monkeypatch.setattr(stream, "run", run)
    return calls


def test_cursor_sync_stays_off_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Extension directories are Windows state, so another host converges nothing."""
    _home(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda _name: "/fake/cursor")
    calls = _cursor_record(monkeypatch)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {}), enabled=True
    )
    assert calls == []
    assert capsys.readouterr() == ("", "")


def test_cursor_sync_skips_a_missing_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A CLI absent from PATH is named and skipped so bootstrap can proceed."""
    _cursor_home(monkeypatch, tmp_path)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    calls = _cursor_record(monkeypatch)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {}), enabled=True
    )
    assert calls == []
    assert capsys.readouterr().out == (
        "cursor-extensions: Skipping Cursor extension sync: 'cursor' not found in "
        "PATH.\n"
    )


def test_cursor_sync_installs_every_managed_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each managed extension is installed pinned, force, and pre-release."""
    _cursor_home(monkeypatch, tmp_path)
    cli = _cursor_cli(monkeypatch)
    calls = _cursor_record(monkeypatch)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(
            tmp_path,
            {"charliermarsh.ruff": "1.2.3", "myriad-dreamin.tinymist": "0.5.0"},
        ),
        enabled=True,
    )
    assert len(calls) == len(cursor_manifest._MANAGED)
    assert [
        cli,
        "--install-extension",
        "charliermarsh.ruff@1.2.3",
        "--pre-release",
        "--force",
    ] in calls
    assert calls[-1] == [
        cli,
        "--install-extension",
        "vadimcn.vscode-lldb",
        "--pre-release",
        "--force",
    ]
    assert [
        cli,
        "--install-extension",
        "myriad-dreamin.tinymist@0.5.0",
        "--force",
    ] in calls


def test_cursor_sync_installs_unpinned_without_a_lockfile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent lockfile leaves every extension unpinned."""
    _cursor_home(monkeypatch, tmp_path)
    cli = _cursor_cli(monkeypatch)
    calls = _cursor_record(monkeypatch)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=tmp_path / "repo", enabled=True
    )
    assert calls[0] == [
        cli,
        "--install-extension",
        "asvetliakov.vscode-neovim",
        "--pre-release",
        "--force",
    ]


def test_cursor_sync_uninstalls_every_managed_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disabled run removes the managed set and leaves every folder alone."""
    home = _cursor_home(monkeypatch, tmp_path)
    cli = _cursor_cli(monkeypatch)
    calls = _cursor_record(monkeypatch)
    folder = home / ".cursor" / "extensions" / "unmanaged.tool-1.0.0"
    folder.mkdir(parents=True)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {}), enabled=False
    )
    assert len(calls) == len(cursor_manifest._MANAGED)
    assert calls[0] == [cli, "--uninstall-extension", "asvetliakov.vscode-neovim"]
    assert folder.is_dir()


def test_cursor_sync_prunes_unmanaged_and_stale_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Folders outside the list, and folders off their pin, are deleted."""
    home = _cursor_home(monkeypatch, tmp_path)
    _cursor_cli(monkeypatch)
    _cursor_record(monkeypatch)
    extensions = home / ".cursor" / "extensions"
    pinned = extensions / "charliermarsh.ruff-1.2.3"
    stale = extensions / "charliermarsh.ruff-0.9.0"
    unmanaged = extensions / "someone.else-1.0.0"
    for folder in (pinned, stale, unmanaged):
        folder.mkdir(parents=True)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {"charliermarsh.ruff": "1.2.3"}),
        enabled=True,
    )
    assert pinned.is_dir()
    assert not stale.exists()
    assert not unmanaged.exists()
    assert capsys.readouterr().out == (
        "cursor-extensions: pruned stale version folder: charliermarsh.ruff-0.9.0\n"
        "cursor-extensions: pruned non-managed folder: someone.else-1.0.0\n"
    )


def test_cursor_sync_discards_the_derived_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``extensions.json`` and ``.obsolete`` are dropped so the next launch re-resolves."""
    home = _cursor_home(monkeypatch, tmp_path)
    _cursor_cli(monkeypatch)
    _cursor_record(monkeypatch)
    extensions = home / ".cursor" / "extensions"
    extensions.mkdir(parents=True)
    for name in ("extensions.json", ".obsolete"):
        (extensions / name).write_text("{}", encoding="utf-8")
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {}), enabled=True
    )
    assert list(extensions.iterdir()) == []


def test_cursor_sync_without_an_extension_directory_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Cursor that never launched has no directory, and nothing is pruned there."""
    home = _cursor_home(monkeypatch, tmp_path)
    _cursor_cli(monkeypatch)
    _cursor_record(monkeypatch)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {}), enabled=True
    )
    assert not (home / ".cursor").exists()
    assert capsys.readouterr() == ("", "")


def test_cursor_install_failure_warns_and_carries_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused install is reported with both streams on one line, and the sync runs on."""
    _cursor_home(monkeypatch, tmp_path)
    _cursor_cli(monkeypatch)
    calls = _cursor_record(monkeypatch, stdout="boom\n", returncode=1)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {}), enabled=True
    )
    assert len(calls) == len(cursor_manifest._MANAGED)
    expected = (
        "Cursor extension install failed: asvetliakov.vscode-neovim (exit 1) — boom"
    )
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == len(cursor_manifest._MANAGED)
    assert lines[0] == f"cursor-extensions: warning: {expected}"


def test_cursor_uninstall_failure_warns_and_carries_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused uninstall is reported with its exit status, and the sync runs on."""
    _cursor_home(monkeypatch, tmp_path)
    _cursor_cli(monkeypatch)
    calls = _cursor_record(monkeypatch, stdout="gone", returncode=3)
    cursor_manifest.sync_cursor_extension_manifest(
        repo_root=_cursor_lockfile(tmp_path, {}), enabled=False
    )
    assert len(calls) == len(cursor_manifest._MANAGED)
    expected = (
        "Cursor extension uninstall failed: asvetliakov.vscode-neovim (exit 3) — gone"
    )
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == len(cursor_manifest._MANAGED)
    assert lines[0] == f"cursor-extensions: warning: {expected}"


@pytest.fixture(name="protected_links")
def fixture_protected_links(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Record the delete protection the product leaves, and refuse reading a protected link.

    WHY the refused read: a Windows link carrying the product's delete-protection
    ACE answers ``os.readlink`` with ``WinError 5``, measured on the Windows
    runner, so a converged link cannot be recognised from its stored target.
    Reproducing the refusal covers that on a host whose protection is a no-op.
    """
    protected: set[str] = set()

    def protect(link: Path, *, remove: bool, **_kwargs: object) -> None:
        """Record the protection the product leaves on ``link``."""
        if remove:
            protected.discard(str(link))
        else:
            protected.add(str(link))

    real_readlink = Path.readlink

    def readlink(link: Path) -> Path:
        """Refuse to read a link while it carries the protection."""
        if str(link) in protected:
            raise PermissionError(13, "Access is denied", str(link))
        return real_readlink(link)

    monkeypatch.setattr(vscode_config, "_set_delete_protection", protect)
    monkeypatch.setattr(Path, "readlink", readlink)
    return protected


def test_vscode_config_second_run_keeps_the_protected_links(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected_links: set[str],
) -> None:
    """A converged link is recognised from what it reaches, so nothing is rewritten."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    source = repo / "src" / "users" / "me" / "vscode"
    managed = 2 * (len(vscode_config._MANAGED_FILES) + len(vscode_config._MANAGED_DIRS))
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    capsys.readouterr()
    assert len(protected_links) == managed

    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")

    assert capsys.readouterr() == ("", "")
    assert len(protected_links) == managed
    assert (_user_dir(app_data) / "keybindings.json").resolve() == (
        source / "keybindings.Windows.json"
    ).resolve()


def test_vscode_config_disabled_removes_a_protected_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected_links: set[str],
) -> None:
    """A removal run recognises the link it protected, and removes it."""
    app_data = _appdata(monkeypatch, tmp_path)
    repo = _vscode_overlay(tmp_path, user="me")
    settings = _user_dir(app_data) / "settings.json"
    vscode_config.sync_vscode_config(repo_root=repo, enabled=True, username="me")
    capsys.readouterr()
    assert str(settings) in protected_links

    vscode_config.sync_vscode_config(repo_root=repo, enabled=False, username="me")

    assert not settings.is_symlink()
    assert str(settings) not in protected_links
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 * (
        len(vscode_config._MANAGED_FILES) + len(vscode_config._MANAGED_DIRS)
    )
    assert f"vscode-config: removed VS Code config file symlink: {settings}" in lines
