"""Tests for the one reader of the logging defaults the services schema carries."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from nucleus.core import logs_settings

"""Public API of this test module (empty)."""
__all__ = ()

"""The size default a temporary logging schema carries."""
_SIZE = 4096

"""The built-in limit every reader falls back to."""
_BUILT_IN = 10_000_000

"""The checkout this test file belongs to, which ships the real schema."""
_REPOSITORY = Path(__file__).resolve().parents[4]


@pytest.fixture(autouse=True)
def _forget_the_checkout() -> Iterator[None]:
    """Forget the memoized checkout so a test's temporary root cannot leak."""
    logs_settings.checkout.cache_clear()
    yield
    logs_settings.checkout.cache_clear()


def _schema(root: Path, properties: dict[str, object]) -> Path:
    """Write a checkout whose logging entry carries ``properties`` and return it."""
    schema = root / "src" / "nucleus_svc" / "services.schema.json"
    schema.parent.mkdir(parents=True)
    (root / "src" / "flake.nix").touch()
    document: dict[str, object] = {
        "definitions": {"loggingEntry": {"properties": properties}}
    }
    schema.write_text(json.dumps(document), encoding="utf-8")
    return root


def _checkout(root: Path, size: object = _SIZE) -> Path:
    """Return a temporary checkout whose logging size default is ``size``."""
    properties: dict[str, object] = {
        "compress": {"default": True},
        "maxFiles": {"default": 4},
        "maxSize": {"default": size},
    }
    return _schema(root, properties)


def test_the_run_log_limit_is_the_schema_size_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap and the generic read answer the one size default the schema carries."""
    root = _checkout(tmp_path / "repo")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    assert logs_settings.run_log_limit() == _SIZE
    assert logs_settings.logging_default(root, "maxSize", "10000000") == str(_SIZE)


def test_the_shipped_schema_carries_the_size_property_the_cap_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real schema's size default is the cap, so a renamed property fails here."""
    schema = _REPOSITORY / "src" / "nucleus_svc" / "services.schema.json"
    document = json.loads(schema.read_text(encoding="utf-8"))
    properties = document["definitions"]["loggingEntry"]["properties"]
    shipped = properties["maxSize"]["default"]
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(_REPOSITORY))
    assert logs_settings.run_log_limit() == shipped
    # WHY: the fallback is what a renamed property answers, so the value shipped
    # today must not be the number a broken read would return.
    assert shipped != _BUILT_IN


def test_a_degraded_read_warns_under_the_command_that_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The reader warns under the command that asked it instead of always ``logs``."""
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    (root / "src" / "flake.nix").touch()
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    assert logs_settings.run_log_limit("apply") == _BUILT_IN
    assert capsys.readouterr().err == (
        "apply: warning: services.schema.json not found; using the built-in maxSize"
        " default 10000000\n"
    )


def test_a_missing_schema_warns_and_keeps_the_built_in_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout without the schema warns once and keeps the built-in ten million."""
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    (root / "src" / "flake.nix").touch()
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    assert logs_settings.run_log_limit() == _BUILT_IN
    assert capsys.readouterr().err == (
        "logs: warning: services.schema.json not found; using the built-in maxSize"
        " default 10000000\n"
    )


def test_an_unreadable_schema_warns_and_keeps_the_built_in_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A schema that is not JSON warns and keeps the built-in limit instead of crashing."""
    root = _checkout(tmp_path / "repo")
    schema = root / "src" / "nucleus_svc" / "services.schema.json"
    schema.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    assert logs_settings.run_log_limit() == _BUILT_IN
    assert capsys.readouterr().err.startswith(
        "logs: warning: services.schema.json is unreadable"
    )


def test_a_schema_without_the_size_default_warns_and_keeps_the_built_in_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A logging entry that names no size default warns instead of staying silent."""
    root = _schema(tmp_path / "repo", {"maxFiles": {"default": 4}})
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    assert logs_settings.run_log_limit() == _BUILT_IN
    assert capsys.readouterr().err == (
        "logs: warning: services.schema.json has no maxSize default; using the"
        " built-in default 10000000\n"
    )


def test_the_checkout_is_probed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two reads take one repository root probe, not one probe per reader call."""
    root = _checkout(tmp_path / "repo")
    probes: list[int] = []

    def probe() -> Path:
        """Record one probe of the checkout."""
        probes.append(1)
        return root

    monkeypatch.setattr(logs_settings.repo, "repository_root", probe)
    assert logs_settings.run_log_limit() == _SIZE
    assert logs_settings.run_log_limit() == _SIZE
    assert len(probes) == 1


def test_an_unresolvable_checkout_warns_and_keeps_the_built_in_limit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout the command cannot resolve warns and keeps the built-in limit."""

    def fail() -> Path:
        """Stand in for a checkout that cannot be resolved."""
        raise logs_settings.repo.RepositoryError("no checkout")

    monkeypatch.setattr(logs_settings.repo, "repository_root", fail)
    assert logs_settings.run_log_limit() == _BUILT_IN
    assert capsys.readouterr().err == (
        "logs: warning: repo root unresolvable; using the built-in maxSize default"
        " 10000000\n"
    )


def test_a_size_default_that_is_not_an_integer_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed size default raises instead of being replaced silently."""
    root = _checkout(tmp_path / "repo", "big")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    with pytest.raises(logs_settings.LoggingDefaultError):
        logs_settings.run_log_limit()
