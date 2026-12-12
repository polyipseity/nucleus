"""Tests for the log-root templates: the POSIX ``~`` form and the Windows ``%ENV%`` form."""

import json
from pathlib import Path

import pytest

from nucleus_logs import context

"""Public API of this test module (empty)."""
__all__ = ()

"""The USER template the real registry gives the Windows host."""
_USER_TEMPLATE = "%LOCALAPPDATA%\\nucleus\\log"

"""The SYSTEM template the real registry gives the Windows host."""
_SYSTEM_TEMPLATE = "%ProgramData%\\nucleus\\log"


@pytest.fixture
def windows_repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the resolver at a Windows registry entry instead of the overridden roots."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    root = tmp_path / "repo"
    (root / "src" / "modules").mkdir(parents=True)
    services = {
        "$logging": {
            "Windows": {
                "logDir": _USER_TEMPLATE,
                "systemLogDir": _SYSTEM_TEMPLATE,
            }
        }
    }
    (root / "src" / "modules" / "services.json").write_text(
        json.dumps(services), encoding="utf-8"
    )
    monkeypatch.setattr(context, "repository_root", lambda: root)


@pytest.fixture
def cleared_roots(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the root overrides the shared fixture installs, so the registry decides."""
    # WHY: the autouse fixture points both roots into ``tmp_path``, which would
    # hide the template this suite checks.
    monkeypatch.delenv("NUCLEUS_LOG_DIR")
    monkeypatch.delenv("NUCLEUS_SYSTEM_LOG_DIR")


@pytest.mark.usefixtures("windows_repo", "cleared_roots")
def test_user_root_expands_the_local_app_data_form(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The USER root expands ``%LOCALAPPDATA%``, as ``ExpandEnvironmentVariables`` does."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    resolved = str(context.user_log_dir())
    # WHY the suffix stays backslash-joined: a POSIX host keeps ``\`` literal,
    # while a Windows host splits it, so only the expanded prefix is portable.
    assert resolved == f"{tmp_path / 'appdata'}\\nucleus\\log"


@pytest.mark.usefixtures("windows_repo", "cleared_roots")
def test_system_root_expands_the_program_data_form(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The SYSTEM root expands ``%ProgramData%``, which the POSIX twin never did."""
    monkeypatch.setenv("ProgramData", str(tmp_path / "programdata"))
    resolved = str(context.system_log_dir())
    assert resolved == f"{tmp_path / 'programdata'}\\nucleus\\log"


@pytest.mark.usefixtures("windows_repo", "cleared_roots")
def test_an_unset_variable_stays_literal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A variable the environment does not set is left in the path untouched."""
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("ProgramData", raising=False)
    assert str(context.user_log_dir()) == _USER_TEMPLATE
    assert str(context.system_log_dir()) == _SYSTEM_TEMPLATE


@pytest.mark.usefixtures("repo", "cleared_roots")
def test_the_home_form_still_expands(monkeypatch: pytest.MonkeyPatch) -> None:
    """The POSIX ``~/`` form keeps resolving against this home directory."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    assert context.user_log_dir() == Path.home() / "logs"


def _checkout_with_user_template(tmp_path: Path, template: str) -> Path:
    """Return a temporary checkout whose USER log template is ``template``."""
    root = tmp_path / "repo"
    (root / "src" / "modules").mkdir(parents=True)
    services = {
        "$logging": {
            "MacBook": {"logDir": template, "systemLogDir": "/system/logs"},
        }
    }
    (root / "src" / "modules" / "services.json").write_text(
        json.dumps(services), encoding="utf-8"
    )
    return root


@pytest.mark.usefixtures("cleared_roots")
def test_a_bare_home_form_is_the_home_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A USER template that is exactly ``~`` resolves to ``HOME`` with no suffix."""
    home = tmp_path / "home"
    # WHY both spellings: ``pathlib`` expands ``~`` from ``HOME`` on POSIX and
    # from ``USERPROFILE`` on Windows, so one alone redirects nothing there.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(
        context, "repository_root", lambda: _checkout_with_user_template(tmp_path, "~")
    )
    assert context.user_log_dir() == home


@pytest.mark.usefixtures("cleared_roots")
def test_a_template_without_a_home_form_is_used_verbatim(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A USER template carrying no ``~`` form reaches the caller unchanged."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(
        context,
        "repository_root",
        lambda: _checkout_with_user_template(tmp_path, "/var/log/nucleus"),
    )
    assert context.user_log_dir() == Path("/var/log/nucleus")
