"""Tests for the log-root templates: the POSIX ``~`` form and the Windows ``%ENV%`` form."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from nucleus.core import logs_settings
from nucleus_logs import console, context

"""Public API of this test module (empty)."""
__all__ = ()

"""The size default the temporary logging schema carries."""
_SIZE = 4096


@pytest.fixture(autouse=True)
def _forget_the_checkout() -> Iterator[None]:
    """Forget the memoized checkout so a test's temporary root cannot leak."""
    logs_settings.checkout.cache_clear()
    yield
    logs_settings.checkout.cache_clear()


def _checkout_with_schema(tmp_path: Path, size: object = _SIZE) -> Path:
    """Return a temporary checkout whose logging ``maxSize`` default is ``size``."""
    root = tmp_path / "repo"
    schema = root / "src" / "nucleus_svc" / "services.schema.json"
    schema.parent.mkdir(parents=True)
    (root / "src" / "flake.nix").touch()
    document: dict[str, object] = {
        "definitions": {"loggingEntry": {"properties": {"maxSize": {"default": size}}}}
    }
    schema.write_text(json.dumps(document), encoding="utf-8")
    return root


def test_the_rotation_default_is_the_logging_schema_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rotation threshold is the schema's logging size default."""
    root = _checkout_with_schema(tmp_path)
    monkeypatch.setattr(context, "repository_root", lambda: root)
    assert context.rotation_default("maxSize", "10000000") == str(_SIZE)


def test_an_unresolvable_checkout_warns_and_keeps_the_fallback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unresolvable checkout warns under the command's label and keeps the fallback."""

    def fail() -> Path:
        """Stand in for a checkout the command cannot resolve."""
        raise console.LogsError("no checkout")

    monkeypatch.setattr(context, "repository_root", fail)
    assert context.rotation_default("maxSize", "10000000") == "10000000"
    assert capsys.readouterr().err == (
        "logs: warning: repo root unresolvable; using the built-in maxSize default"
        " 10000000\n"
    )


def test_the_rotation_default_delegates_to_the_one_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rotation default is the core reader's answer, so only one reader remains."""
    seen: list[tuple[str, str]] = []

    def reader(root: Path | None, field: str, fallback: str) -> str:
        """Record the delegation and answer a value no schema carries."""
        del root
        seen.append((field, fallback))
        return "delegated"

    monkeypatch.setattr(logs_settings, "logging_default", reader)
    assert context.rotation_default("maxSize", "10000000") == "delegated"
    assert seen == [("maxSize", "10000000")]


def test_one_setting_governs_the_cap_and_the_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run-log cap and the rotation threshold read the same schema value."""
    root = _checkout_with_schema(tmp_path)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    monkeypatch.setattr(context, "repository_root", lambda: root)
    rotation = context.rotation_default("maxSize", "10000000")
    assert logs_settings.run_log_limit() == int(rotation) == _SIZE


def test_a_default_the_schema_cannot_supply_stays_the_commands_own_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed size default is reported as the command's own error, not a traceback."""
    root = _checkout_with_schema(tmp_path, ["big"])
    monkeypatch.setattr(context, "repository_root", lambda: root)
    with pytest.raises(console.LogsError):
        context.rotation_default("maxSize", "10000000")


"""The USER template the real registry gives the Windows host."""
_USER_TEMPLATE = "%LOCALAPPDATA%\\nucleus\\log"

"""The SYSTEM template the real registry gives the Windows host."""
_SYSTEM_TEMPLATE = "%ProgramData%\\nucleus\\log"


@pytest.fixture
def windows_repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the resolver at a Windows registry entry instead of the overridden roots."""
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    services = {
        "$logging": {
            "Windows": {
                "logDir": _USER_TEMPLATE,
                "systemLogDir": _SYSTEM_TEMPLATE,
            }
        }
    }
    (root / "src" / "nucleus_svc" / "services.json").write_text(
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
    """The USER root expands ``%LOCALAPPDATA%`` from the environment."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    resolved = str(context.user_log_dir())
    # WHY the suffix stays backslash-joined: a POSIX host keeps ``\`` literal,
    # while a Windows host splits it, so only the expanded prefix is portable.
    assert resolved == f"{tmp_path / 'appdata'}\\nucleus\\log"


@pytest.mark.usefixtures("windows_repo", "cleared_roots")
def test_system_root_expands_the_program_data_form(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The SYSTEM root expands ``%ProgramData%`` from the environment."""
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
def test_the_home_form_expands(monkeypatch: pytest.MonkeyPatch) -> None:
    """The POSIX ``~/`` form resolves against this home directory."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    assert context.user_log_dir() == Path.home() / "logs"


def _checkout_with_user_template(tmp_path: Path, template: str) -> Path:
    """Return a temporary checkout whose USER log template is ``template``."""
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    services = {
        "$logging": {
            "MacBook": {"logDir": template, "systemLogDir": "/system/logs"},
        }
    }
    (root / "src" / "nucleus_svc" / "services.json").write_text(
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
