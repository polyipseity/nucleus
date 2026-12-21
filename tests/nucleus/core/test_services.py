"""The shared service-registry read and its log-template expansion."""

import json
from pathlib import Path

import pytest

from nucleus.core import services

"""Public API of this test module (empty)."""
__all__ = ()


def _write_registry(root: Path, document: object) -> Path:
    """Write ``document`` as the service registry below ``root`` and return its path."""
    path = services.registry_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _logging_document() -> dict[str, object]:
    """Return a registry document carrying one host's log templates."""
    return {
        "$logging": {
            "MacBook": {
                "logDir": "~/logs",
                "systemLogDir": "/system/logs",
            }
        }
    }


def test_the_registry_path_sits_below_the_root(tmp_path: Path) -> None:
    """A checkout holds its service registry at ``src/nucleus_svc/services.json``."""
    assert services.registry_path(tmp_path) == (
        tmp_path / "src" / "nucleus_svc" / "services.json"
    )


def test_an_explicit_registry_path_is_read(tmp_path: Path) -> None:
    """A caller holding an explicit path reads that file, not a checkout default."""
    path = tmp_path / "custom" / "services.json"
    path.parent.mkdir(parents=True)
    document = _logging_document()
    path.write_text(json.dumps(document), encoding="utf-8")
    assert services.read_registry(path) == document


def test_a_missing_registry_names_the_expected_path(tmp_path: Path) -> None:
    """A registry that is absent reports the path it expected."""
    path = tmp_path / "absent" / "services.json"
    with pytest.raises(services.ServicesError) as raised:
        services.read_registry(path)
    assert str(raised.value) == f"services registry not found at {path}"


def test_a_non_object_registry_is_refused(tmp_path: Path) -> None:
    """A registry holding a JSON array instead of an object is refused."""
    path = _write_registry(tmp_path, [])
    with pytest.raises(services.ServicesError) as raised:
        services.read_registry(path)
    assert str(raised.value) == f"{path}: not a JSON object"


def test_invalid_json_is_refused(tmp_path: Path) -> None:
    """A registry that is not valid JSON raises the shared registry error."""
    path = services.registry_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{", encoding="utf-8")
    with pytest.raises(services.ServicesError):
        services.read_registry(path)


def test_a_registry_without_logging_names_the_path(tmp_path: Path) -> None:
    """A registry with no ``$logging`` section names the file that lacks it."""
    path = _write_registry(tmp_path, {"services": {}})
    document = services.read_registry(path)
    with pytest.raises(services.ServicesError) as raised:
        services.log_template(document, path, "MacBook", "logDir")
    assert str(raised.value) == f"{path}: no $logging"


def test_an_unknown_host_names_itself(tmp_path: Path) -> None:
    """A host with no ``$logging`` entry is refused by name."""
    path = _write_registry(tmp_path, _logging_document())
    document = services.read_registry(path)
    with pytest.raises(services.ServicesError) as raised:
        services.log_template(document, path, "Windows", "logDir")
    assert str(raised.value) == "no $logging entry for host 'Windows'"


@pytest.mark.parametrize(
    "entry",
    (
        {"systemLogDir": "x"},
        {"logDir": ""},
        {"logDir": 7},
    ),
)
def test_a_missing_or_empty_field_names_the_field(
    tmp_path: Path, entry: dict[str, object]
) -> None:
    """An absent, empty, or non-string template names the field it lacks."""
    path = _write_registry(tmp_path, {"$logging": {"MacBook": entry}})
    document = services.read_registry(path)
    with pytest.raises(services.ServicesError) as raised:
        services.log_template(document, path, "MacBook", "logDir")
    assert str(raised.value) == "$logging entry for host 'MacBook' has no logDir"


@pytest.mark.parametrize(
    ("field", "template", "suffix"),
    (
        ("logDir", "~", ""),
        ("systemLogDir", "~/system-logs", "system-logs"),
    ),
)
def test_home_forms_expand_for_both_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    template: str,
    suffix: str,
) -> None:
    """Bare ``~`` and ``~/...`` resolve against the home directory on both fields."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    path = _write_registry(tmp_path, {"$logging": {"MacBook": {field: template}}})
    document = services.read_registry(path)
    resolved = services.expand_template(
        services.log_template(document, path, "MacBook", field)
    )
    expected = home if not suffix else home / suffix
    assert resolved == expected


@pytest.mark.parametrize(
    ("field", "template", "name", "value"),
    (
        ("logDir", "%localappdata%/nucleus/log", "LOCALAPPDATA", "user-data"),
        ("systemLogDir", "%programdata%/nucleus/log", "PROGRAMDATA", "system-data"),
    ),
)
def test_percent_forms_expand_case_insensitively_with_explicit_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    template: str,
    name: str,
    value: str,
) -> None:
    """``%NAME%`` lookup folds case and reads the explicit environment on both fields."""
    monkeypatch.setenv(name, "process-value")
    path = _write_registry(tmp_path, {"$logging": {"Windows": {field: template}}})
    document = services.read_registry(path)
    resolved = services.expand_template(
        services.log_template(document, path, "Windows", field),
        environ={name: value},
    )
    assert resolved == Path(value) / "nucleus" / "log"


def test_percent_forms_read_the_process_environment_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An expansion with no explicit environment uses ``os.environ``."""
    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    path = _write_registry(
        tmp_path,
        {"$logging": {"Windows": {"logDir": "%LOCALAPPDATA%/logs"}}},
    )
    document = services.read_registry(path)
    resolved = services.expand_template(
        services.log_template(document, path, "Windows", "logDir")
    )
    assert resolved == local / "logs"


@pytest.mark.parametrize("field", ("logDir", "systemLogDir"))
def test_an_unset_percent_name_stays_literal(tmp_path: Path, field: str) -> None:
    """A ``%NAME%`` the environment does not set remains in the path verbatim."""
    path = _write_registry(
        tmp_path,
        {"$logging": {"MacBook": {field: "%MISSING%/nucleus"}}},
    )
    document = services.read_registry(path)
    resolved = services.expand_template(
        services.log_template(document, path, "MacBook", field),
        environ={},
    )
    assert resolved == Path("%MISSING%") / "nucleus"


def test_home_and_percent_forms_expand_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leading ``~`` and a ``%NAME%`` in one template both expand."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    path = _write_registry(
        tmp_path,
        {"$logging": {"MacBook": {"logDir": "~/%data%/logs"}}},
    )
    document = services.read_registry(path)
    resolved = services.expand_template(
        services.log_template(document, path, "MacBook", "logDir"),
        environ={"data": "state"},
    )
    assert resolved == home / "state" / "logs"
