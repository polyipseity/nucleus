"""Tests for the TLS ingress step."""

import pathlib

import pytest

from nucleus_windows import caddy_service

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The declaration every test starts from."""
_SERVICES = """\
{
  "caddy": {"network": {"admin": {"host": "10.0.0.1", "port": 2020}}},
  "jellyfin": {
    "network": {
      "default": {"protocol": "http", "host": "127.0.0.1", "port": 8096},
      "secure": {"protocol": "https", "host": "localhost", "port": 8920}
    }
  },
  "plain": {"network": {"default": {"protocol": "http", "host": "127.0.0.1", "port": 1}}},
  "lonely": {"network": {"secure": {"protocol": "https", "host": "h", "port": 2}}},
  "quiet": {"command": "x"}
}
"""


@pytest.fixture(name="services")
def fixture_services(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a repository root holding the two-service declaration."""
    path = tmp_path / "src" / "nucleus_svc" / "services.json"
    path.parent.mkdir(parents=True)
    path.write_text(_SERVICES)
    return tmp_path


@pytest.fixture(name="service_calls")
def fixture_service_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Return the service calls the step makes, intercepted."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        caddy_service.misc,
        "set_nucleus_service",
        lambda n, b, d, x, **kwargs: calls.append((n, b, d, x)),
    )
    monkeypatch.setattr(
        caddy_service.misc,
        "remove_nucleus_service",
        lambda n, **kwargs: calls.append((n,)),
    )
    monkeypatch.setattr(
        caddy_service.shutil,
        "which",
        lambda n, **kwargs: "/bin/caddy" if n == "caddy" else None,
    )
    return calls


def test_the_caddyfile_names_every_secure_service(
    services: pathlib.Path, service_calls: list[tuple[str, ...]], tmp_path: pathlib.Path
) -> None:
    """A service with both schemes gets a block; a plain-only one gets none."""
    assert caddy_service.sync_caddy_service(services, tmp_path, enabled=True) is True
    text = (tmp_path / "nucleus" / "caddy" / "Caddyfile").read_text()
    assert "https://localhost:8920 {" in text
    assert "  bind 127.0.0.1 ::1\n" in text
    assert "  tls internal\n" in text
    assert "  reverse_proxy 127.0.0.1:8096\n" in text
    assert "10.0.0.1:2020" in text
    assert "auto_https disable_redirects" in text
    assert text.count("https://") == 1


def test_a_secure_service_without_an_upstream_is_skipped(
    services: pathlib.Path,
    service_calls: list[tuple[str, ...]],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An HTTPS endpoint with no plain one cannot be proxied."""
    warned: list[str] = []
    monkeypatch.setattr(
        caddy_service, "_report", lambda m, level=None, **kwargs: warned.append(m)
    )
    caddy_service.sync_caddy_service(services, tmp_path, enabled=True)
    assert any(
        "service 'lonely' has HTTPS endpoint but no non-HTTPS endpoint" in m
        for m in warned
    )


def test_no_virtual_hosts_warns(
    tmp_path: pathlib.Path,
    service_calls: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An ingress with no sites is worth saying out loud."""
    root = tmp_path / "repo"
    declaration = root / "src" / "nucleus_svc" / "services.json"
    declaration.parent.mkdir(parents=True)
    declaration.write_text('{"plain": {"network": {}}}')
    warned: list[str] = []
    monkeypatch.setattr(
        caddy_service, "_report", lambda m, level=None, **kwargs: warned.append(m)
    )
    assert caddy_service.sync_caddy_service(root, tmp_path, enabled=True) is True
    assert (
        "no HTTPS virtual hosts discovered; Caddy service would have no sites."
        in warned
    )


def test_the_service_command_runs_the_written_caddyfile(
    services: pathlib.Path, service_calls: list[tuple[str, ...]], tmp_path: pathlib.Path
) -> None:
    """The SCM command points at the file this step just wrote."""
    caddy_service.sync_caddy_service(services, tmp_path, enabled=True)
    assert len(service_calls) == 1
    name, binary, display, _description = service_calls[0]
    assert name == "nucleus-caddy"
    assert display == "nucleus Caddy HTTPS proxy"
    assert binary.startswith('"/bin/caddy" run --config "')
    assert str(tmp_path / "nucleus" / "caddy" / "Caddyfile") in binary
    assert binary.endswith('" --adapter caddyfile')


def test_a_missing_binary_warns(
    services: pathlib.Path, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Without Caddy nothing is converged and no service is touched."""
    warned: list[str] = []
    monkeypatch.setattr(caddy_service.shutil, "which", lambda _n: None)
    monkeypatch.setattr(
        caddy_service, "_report", lambda m, level=None, **kwargs: warned.append(m)
    )
    assert caddy_service.sync_caddy_service(services, tmp_path, enabled=True) is False
    assert warned == [
        "caddy binary not found in PATH; skipping Caddy service convergence."
    ]


def test_disabling_removes_the_service(
    services: pathlib.Path, service_calls: list[tuple[str, ...]], tmp_path: pathlib.Path
) -> None:
    """Cleanup removes the service and leaves upstreams alone."""
    assert caddy_service.sync_caddy_service(services, tmp_path, enabled=False) is False
    assert service_calls == [("nucleus-caddy",)]


def test_an_unreadable_declaration_warns(
    tmp_path: pathlib.Path,
    service_calls: list[tuple[str, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A declaration that will not parse is a warning, not a crash."""
    root = tmp_path / "repo"
    declaration = root / "src" / "nucleus_svc" / "services.json"
    declaration.parent.mkdir(parents=True)
    declaration.write_text("{ not json")
    warned: list[str] = []
    monkeypatch.setattr(
        caddy_service, "_report", lambda m, level=None, **kwargs: warned.append(m)
    )
    assert caddy_service.sync_caddy_service(root, tmp_path, enabled=True) is False
    assert warned == [
        "failed to read services.json; skipping Caddy service convergence."
    ]


def test_a_missing_repo_root_is_an_error(tmp_path: pathlib.Path) -> None:
    """The step names the root it could not find."""
    with pytest.raises(FileNotFoundError, match="RepoRoot does not exist"):
        caddy_service.sync_caddy_service(tmp_path / "absent", tmp_path, enabled=True)
