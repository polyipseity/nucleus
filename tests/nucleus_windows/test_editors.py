"""Pin the editor trust ports: what they trust, skip, and refuse."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from nucleus.core import jsonio
from nucleus_windows.editors import pi_trust, vscode_trust

"""Public API of this test module (empty)."""
__all__ = ()


def _repo(tmp_path: Path, paths: list[str] | None) -> Path:
    """Write ``trust-paths.json`` with ``paths`` and return the repository root."""
    root = tmp_path / "repo"
    directory = root / "src" / "scripts" / "editors"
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
    missing = repo / "src" / "scripts" / "editors" / "trust-paths.json"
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


def test_trusts_every_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each listed directory becomes a sorted trusted entry with a trailing newline."""
    home = _home(monkeypatch, tmp_path)
    first = _project(tmp_path, "alpha")
    second = _project(tmp_path, "beta")
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(second), str(first)]))
    assert _trust_file(home).read_text(encoding="utf-8") == (
        f'{{\n  "{first}": true,\n  "{second}": true\n}}\n'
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
    trust_file.write_text(f'{{"{project}": true}}\n', encoding="utf-8")
    pi_trust.set_pi_project_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert trust_file.read_text(encoding="utf-8") == f'{{"{project}": true}}\n'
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
            (vscode_trust._TRUST_KEY,),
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
            (vscode_trust._TRUST_KEY, json.dumps(model)),
        )
        connection.commit()
    finally:
        connection.close()


def _stored(db: Path) -> jsonio.JSON | None:
    """Return the trust model stored in ``db``, or ``None`` when it holds none."""
    raw = _raw_stored(db)
    return None if raw is None else json.loads(raw)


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
    missing = repo / "src" / "scripts" / "editors" / "trust-paths.json"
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
    trust_paths_file = repo / "src" / "scripts" / "editors" / "trust-paths.json"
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
    expected = {
        "uriTrustInfo": [
            {"uri": {"$mid": 1, "path": str(first), "scheme": "file"}, "trusted": True},
            {
                "uri": {"$mid": 1, "path": str(second), "scheme": "file"},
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
                "uri": {"$mid": 1, "path": str(project), "scheme": "file"},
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
                "uri": {"$mid": 1, "path": str(project), "scheme": "file"},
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
                {"uri": {"$mid": 1, "path": str(project), "scheme": "vscode-vfs"}}
            ],
            "authSessionInfo": {"recent": "kept"},
        },
    )
    vscode_trust.set_vscode_workspace_trust(repo_root=_repo(tmp_path, [str(project)]))
    assert _stored(database) == {
        "uriTrustInfo": [
            {"uri": {"$mid": 1, "path": str(project), "scheme": "vscode-vfs"}},
            {
                "uri": {"$mid": 1, "path": str(project), "scheme": "file"},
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
            (vscode_trust._TRUST_KEY, "{not json"),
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
    assert vscode_trust._uri_path(Path("C:/Users/me/dev")) == "/c:/Users/me/dev"
