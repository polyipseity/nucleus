"""Pin the log directory, sanitization, and expiry helpers.

Paths resolve from a written ``services.json`` and the shared host registry, so
every test owns its checkout instead of reading the real one.
"""

import json
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus_svc import log_management

"""Public API of this test module (empty)."""
__all__ = ()

"""The day the fixtures count from, so a file's age never depends on the clock."""
_NOW = 1_700_000_000.0

"""The templates the Windows host carries, one per log root."""
_LOGGING = {
    "$logging": {
        "Windows": {
            "logDir": "%LOCALAPPDATA%\\nucleus\\log",
            "systemLogDir": "%ProgramData%\\nucleus\\log",
        },
        "MacBook": {"logDir": "~/Library/Logs", "systemLogDir": "/var/log/nucleus"},
    }
}

"""The environment those templates expand against."""
_ENVIRON = {
    "LOCALAPPDATA": "C:\\Users\\me\\AppData\\Local",
    "NUCLEUS_HOST": "Windows",
    "PROGRAMDATA": "C:\\ProgramData",
}


def _checkout(tmp_path: Path, *, logging: Mapping[str, object] = _LOGGING) -> Path:
    """Write a checkout whose ``services.json`` carries ``logging``."""
    root = tmp_path / "checkout"
    marker = root / "src" / "flake.nix"
    marker.parent.mkdir(parents=True)
    marker.write_text("", encoding="utf-8")
    (root / "src" / "nucleus_svc").mkdir()
    (root / "src" / "nucleus_svc" / "services.json").write_text(
        json.dumps(logging), encoding="utf-8"
    )
    return root


def _age(path: Path, *, days: float) -> None:
    """Age ``path`` by ``days`` from the fixtures' shared moment."""
    stamp = _NOW - days * 86400
    os.utime(path, (stamp, stamp))


def test_the_override_wins_when_it_names_a_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The environment override is the caller's decision, not the registry's."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / "logs"))
    root = _checkout(tmp_path)
    assert log_management.log_dir(root) == tmp_path / "logs"


def test_a_blank_override_still_wins(tmp_path: Path) -> None:
    """Whitespace is a non-empty override, so it becomes a relative path here."""
    root = _checkout(tmp_path)
    assert log_management.log_dir(root, environ={"NUCLEUS_LOG_DIR": " "}) == Path(" ")


def test_the_user_template_expands_percent_forms(tmp_path: Path) -> None:
    """The USER template expands its ``%NAME%`` form from the passed environment."""
    root = _checkout(tmp_path)
    assert log_management.log_dir(root, environ=_ENVIRON) == Path(
        "C:\\Users\\me\\AppData\\Local\\nucleus\\log"
    )


def test_the_system_template_expands_percent_forms(tmp_path: Path) -> None:
    """The SYSTEM template expands its ``%NAME%`` form from the passed environment."""
    root = _checkout(tmp_path)
    assert log_management.system_log_dir(root, environ=_ENVIRON) == Path(
        "C:\\ProgramData\\nucleus\\log"
    )


def test_the_system_template_expands_the_home_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leading ``~`` in the SYSTEM template expands like the USER template's."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    root = _checkout(
        tmp_path,
        logging={
            "$logging": {
                "MacBook": {
                    "logDir": "~/Library/Logs",
                    "systemLogDir": "~/System/Logs",
                }
            }
        },
    )
    assert log_management.system_log_dir(root, environ={"NUCLEUS_HOST": "MacBook"}) == (
        home / "System" / "Logs"
    )


def test_the_system_override_wins(tmp_path: Path) -> None:
    """The SYSTEM override is read before the registry, as the USER one is."""
    root = _checkout(tmp_path)
    assert log_management.system_log_dir(
        root, environ={"NUCLEUS_SYSTEM_LOG_DIR": str(tmp_path / "system")}
    ) == (tmp_path / "system")


def test_a_creation_request_creates_the_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A creation request creates the directory and its parents and answers it."""
    monkeypatch.chdir(tmp_path)
    root = _checkout(tmp_path)
    environ = {
        "LOCALAPPDATA": str(tmp_path / "local"),
        "NUCLEUS_HOST": "Windows",
        "PROGRAMDATA": str(tmp_path / "programdata"),
    }
    path = log_management.log_dir(root, environ=environ, create=True)
    assert path.is_dir()
    assert path.resolve().is_relative_to(tmp_path.resolve())


def test_a_registry_without_logging_is_an_error(tmp_path: Path) -> None:
    """Without the section every template is absent, which cannot be answered."""
    root = _checkout(tmp_path, logging={"services": {}})
    with pytest.raises(log_management.LogManagementError, match=r"no \$logging"):
        log_management.log_dir(root, environ=_ENVIRON)


def test_an_unknown_host_is_an_error(tmp_path: Path) -> None:
    """A registry that never names this host cannot supply its path."""
    root = _checkout(
        tmp_path, logging={"$logging": {"MacBook": _LOGGING["$logging"]["MacBook"]}}
    )
    with pytest.raises(log_management.LogManagementError, match="host 'Windows'"):
        log_management.log_dir(root, environ=_ENVIRON)


def test_a_host_without_the_field_is_an_error(tmp_path: Path) -> None:
    """An entry that omits the template names the field it lacks."""
    root = _checkout(tmp_path, logging={"$logging": {"Windows": {"systemLogDir": "x"}}})
    with pytest.raises(log_management.LogManagementError, match="no logDir"):
        log_management.log_dir(root, environ=_ENVIRON)


def test_a_directory_that_is_absent_is_not_writable(tmp_path: Path) -> None:
    """A path that is not a directory answers ``False`` before any descriptor is read."""
    assert log_management.writable(tmp_path / "absent") is False


@pytest.mark.skipif(sys.platform == "win32", reason="the ACL probe is Windows-only")
def test_a_host_without_a_security_descriptor_is_not_writable(tmp_path: Path) -> None:
    """Only Windows exposes the descriptor, so anywhere else answers ``False``."""
    assert log_management.writable(tmp_path) is False


def test_sanitizing_strips_escapes_and_controls() -> None:
    """Escapes, carriage returns, and control characters go; tab and newline stay."""
    text = "\x1b[31mred\x1b[0m\r\n\x07done\x1b]0;title\x07\ttab"
    assert log_management.convert_to_sanitized_text(text) == "red\ndone\ttab"


def test_sanitizing_nothing_answers_nothing() -> None:
    """Both empty forms answer the empty string."""
    assert log_management.convert_to_sanitized_text(None) == ""
    assert log_management.convert_to_sanitized_text("") == ""


def test_expiry_reads_days_hours_and_the_default() -> None:
    """``7d`` is verbatim, ``24h`` rounds up to one day, and junk answers seven."""
    assert log_management.expiry_days("7d") == 7
    assert log_management.expiry_days("25h") == 2
    assert log_management.expiry_days("nonsense") == 7


def test_expiry_removes_only_stale_archives(tmp_path: Path) -> None:
    """A live log and a fresh archive stay; older archives and a bare ``.log.gz`` go."""
    stale = tmp_path / "app.1.log"
    stale_gz = tmp_path / "app.2.log.gz"
    bare_gz = tmp_path / "other.log.gz"
    fresh = tmp_path / "app.3.log"
    live = tmp_path / "app.log"
    for path in (stale, stale_gz, bare_gz, fresh, live):
        path.write_text("", encoding="utf-8")
    for path in (stale, stale_gz, bare_gz, live):
        _age(path, days=8)
    removed = log_management.remove_expired(tmp_path, now=_NOW)
    assert set(removed) == {stale, stale_gz, bare_gz}
    assert fresh.is_file() and live.is_file()


def test_expiry_of_an_absent_directory_removes_nothing(tmp_path: Path) -> None:
    """A path that is not a directory removes nothing."""
    assert log_management.remove_expired(tmp_path / "absent", now=_NOW) == ()


def test_expiry_of_zero_days_removes_nothing(tmp_path: Path) -> None:
    """A retention of zero days expires nothing."""
    doomed = tmp_path / "app.1.log"
    doomed.write_text("", encoding="utf-8")
    _age(doomed, days=8)
    assert log_management.remove_expired(tmp_path, expiry="0d", now=_NOW) == ()
    assert doomed.is_file()


def test_the_repo_root_override_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``NUCLEUS_REPO_ROOT`` is the caller's answer, taken verbatim."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(tmp_path))
    assert log_management.repo_root() == tmp_path


def test_the_repo_root_walks_to_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no override the walk finds the ancestor carrying ``src/flake.nix``."""
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    root = _checkout(tmp_path)
    monkeypatch.setattr(
        log_management, "__file__", str(root / "src" / "nucleus_svc" / "x.py")
    )
    assert log_management.repo_root() == root


def test_a_checkout_that_cannot_be_found_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A walk that reaches the filesystem root reports instead of defaulting."""
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setattr(log_management, "__file__", str(tmp_path / "x.py"))
    with pytest.raises(log_management.LogManagementError, match="cannot resolve"):
        log_management.repo_root()


def test_the_services_path_sits_below_the_root(tmp_path: Path) -> None:
    """The registry path is ``src\\nucleus_svc\\services.json`` below the root."""
    assert log_management.services_json_path(tmp_path) == (
        tmp_path / "src" / "nucleus_svc" / "services.json"
    )


def test_the_removed_archives_answer_their_paths(tmp_path: Path) -> None:
    """The expiry answers what left, so a caller can report or count it."""
    doomed = tmp_path / "app.1.log"
    doomed.write_text("", encoding="utf-8")
    _age(doomed, days=8)
    assert log_management.remove_expired(tmp_path, now=time.time()) == (doomed,)
