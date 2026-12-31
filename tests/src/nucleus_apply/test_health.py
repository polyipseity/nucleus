"""Tests for the apply-time health checks."""

import inspect
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream, sudo
from nucleus_apply import health
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def test_health_check_sops_decryption_is_hidden_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Secret decryption never announces or prints its plaintext output."""
    plaintext = "decrypted-secret-plaintext"
    secrets = tmp_path / "src" / "secrets" / "users"
    secrets.mkdir(parents=True)
    secret = secrets / "self.yml"
    secret.write_text("encrypted", encoding="utf-8")
    monkeypatch.setattr(
        health.env, "machine_age_key_path", lambda root: tmp_path / "absent-key"
    )
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the decryption options and answer with plaintext on both streams."""
        calls.append((argv, options))
        return process.Completed(
            argv=argv, returncode=0, stdout=plaintext, stderr=plaintext
        )

    monkeypatch.setattr(health.stream, "run", fake)
    health._check_secret_health(tmp_path)
    argv, options = calls[0]
    assert argv == ("sops", "-d", str(secret))
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.SECRET
    assert options["label"] == "health"
    assert options["check"] is False
    env = options["env"]
    assert isinstance(env, Mapping)
    assert env[sudo.NONINTERACTIVE_ENV] == "1"
    captured = capsys.readouterr()
    assert plaintext not in captured.out
    assert plaintext not in captured.err
    assert "health: secret health ok\n" in captured.out


def test_zero_min_free_disables_only_the_disk_check(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A zero floor emits the explicit notice and still runs the other checks."""
    seen: list[str] = []
    monkeypatch.setattr(
        health, "_check_connectivity", lambda **kwargs: seen.append("network")
    )
    monkeypatch.setattr(
        health, "_check_secret_health", lambda root, **kwargs: seen.append("secrets")
    )
    health.run(Path("/repo"), min_free_bytes=0, secret_health=True, prefix=())
    assert seen == ["network", "secrets"]
    assert (
        "health: disk space check disabled by --min-free-bytes 0\n"
        in capsys.readouterr().out
    )


def test_disk_check_uses_the_filesystem_holding_the_nix_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An existing Nix store path supplies the filesystem for ``disk_usage``."""
    store = tmp_path / "store"
    store.mkdir()
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    monkeypatch.setattr(health.env, "nix_store_path", lambda: store)
    seen: list[Path] = []

    class _Usage:
        """A fake disk-usage answer carrying only the free byte count."""

        free = 20_000_000_000

    def fake_usage(path: Path) -> _Usage:
        """Record the filesystem path and answer a sufficient free-space value."""
        seen.append(path)
        return _Usage()

    monkeypatch.setattr(health.shutil, "disk_usage", fake_usage)
    health._check_disk_space(root, 16000000000)
    assert seen == [store]
    out = capsys.readouterr().out
    assert str(store) in out
    assert "GiB" in out and "MiB" in out


def test_disk_check_falls_back_to_repo_src_when_store_does_not_exist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing store path falls back to the repository src path explicitly."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    monkeypatch.setattr(health.env, "nix_store_path", lambda: tmp_path / "absent")
    seen: list[Path] = []

    class _Usage:
        """A fake disk-usage answer carrying only the free byte count."""

        free = 20_000_000_000

    monkeypatch.setattr(
        health.shutil,
        "disk_usage",
        lambda path: seen.append(path) or _Usage(),
    )
    health._check_disk_space(root, 1)
    assert seen == [root / "src"]


def test_disk_check_reports_mib_gib_and_path_when_below_floor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An insufficient floor names the selected path with MiB and GiB text."""
    store = tmp_path / "store"
    store.mkdir()
    monkeypatch.setattr(health.env, "nix_store_path", lambda: store)

    class _Usage:
        """A fake disk-usage answer below the floor."""

        free = 1_500_000_000

    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: _Usage())
    with pytest.raises(ApplyError):
        health._check_disk_space(tmp_path, 16000000000)
    err = capsys.readouterr().err
    assert "health: error:" in err
    assert str(store) in err
    assert "MiB" in err and "GiB" in err


def test_disk_check_names_the_path_when_it_cannot_be_statted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A stat failure is an F1 error naming the selected path, never a silent pass."""
    store = tmp_path / "store"
    store.mkdir()
    root = tmp_path / "repo"
    monkeypatch.setattr(health.env, "nix_store_path", lambda: store)

    def fail(path: Path) -> object:
        """Raise the operating-system error for the selected path."""
        raise OSError(f"cannot stat {path}")

    monkeypatch.setattr(health.shutil, "disk_usage", fail)
    with pytest.raises(ApplyError):
        health._check_disk_space(root, 1)
    err = capsys.readouterr().err
    assert "health: error:" in err
    assert str(store) in err


def test_health_connectivity_probes_are_hidden_background_and_report_one_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each connectivity probe suppresses curl headers and prints one status line."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the hidden probe and answer HTTP 200."""
        calls.append((argv, options))
        return process.Completed(argv=argv, returncode=0, stdout="200", stderr="")

    monkeypatch.setattr(health.stream, "run", fake)
    health._check_connectivity()
    assert len(calls) == len(health._CONNECTIVITY_TARGETS)
    for (argv, options), target in zip(
        calls, health._CONNECTIVITY_TARGETS, strict=True
    ):
        assert argv == (
            "curl",
            "-fsSI",
            "--max-time",
            "10",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code}",
            target,
        )
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.BACKGROUND
        assert options["label"] == "health"
        assert options["check"] is False
        env = options["env"]
        assert isinstance(env, Mapping)
        assert env[sudo.NONINTERACTIVE_ENV] == "1"
    out = capsys.readouterr().out
    for target in health._CONNECTIVITY_TARGETS:
        assert f"health: {target}: HTTP 200\n" in out


def _stub_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the non-store health checks so only the audit path runs."""
    monkeypatch.setattr(health, "_check_disk_space", lambda root, minimum: None)
    monkeypatch.setattr(health, "_check_connectivity", lambda **kwargs: None)
    monkeypatch.setattr(health, "_check_secret_health", lambda root, **kwargs: None)


def _record_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[Path, tuple[str, ...]]]:
    """Replace the store audit with one recording its root and prefix."""
    seen: list[tuple[Path, tuple[str, ...]]] = []

    def fake_audit(root: Path, *, prefix: tuple[str, ...], **kwargs: object) -> None:
        """Record the audit root and the prefix it received."""
        del kwargs
        seen.append((root, prefix))

    monkeypatch.setattr(health, "audit", fake_audit)
    return seen


def test_health_run_requires_an_explicit_prefix() -> None:
    """Health.run has no default prefix path."""
    assert inspect.signature(health.run).parameters["prefix"].default is (
        inspect.Parameter.empty
    )


def test_health_forwards_the_explicit_prefix_without_a_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit prefix forwards to the audit and never constructs SudoSession."""
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: "/bin/nix")
    monkeypatch.setattr(
        health.sudo,
        "SudoSession",
        lambda **options: pytest.fail("health.run must not start a session"),
    )
    health.run(
        Path("/repo"),
        min_free_bytes=0,
        secret_health=False,
        store_audit=True,
        prefix=("priv", "-n"),
    )
    assert seen == [(Path("/repo"), ("priv", "-n"))]


def test_health_store_audit_skips_the_session_on_non_darwin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-Darwin store audit forwards its explicit prefix without a session."""
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: "/bin/nix")
    monkeypatch.setattr(
        health.sudo,
        "SudoSession",
        lambda **options: pytest.fail("health.run must not start a session"),
    )
    health.run(
        Path("/repo"),
        min_free_bytes=0,
        secret_health=False,
        store_audit=True,
        prefix=sudo.SUDO_PREFIX,
    )
    assert seen == [(Path("/repo"), sudo.SUDO_PREFIX)]


def test_health_store_audit_skips_the_session_when_audit_will_not_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run that cannot find nix neither audits nor starts a session."""
    _stub_checks(monkeypatch)
    seen = _record_audit(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        health.sudo,
        "SudoSession",
        lambda **options: pytest.fail("a skipped audit must not start a session"),
    )
    health.run(
        Path("/repo"),
        min_free_bytes=0,
        secret_health=False,
        store_audit=True,
        prefix=sudo.SUDO_PREFIX,
    )
    assert seen == []


def test_the_log_size_default_comes_from_the_shared_reader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The log check rotates at the size the shared reader answers, under the apply label."""
    user_root = tmp_path / "user-logs"
    system_root = tmp_path / "system-logs"
    subdir = user_root / "demo"
    subdir.mkdir(parents=True)
    system_root.mkdir()
    (subdir / "stdout.log").write_text("x" * 2048, encoding="utf-8")
    monkeypatch.setattr(health.env, "log_dir", lambda root: user_root)
    monkeypatch.setattr(health.env, "system_log_dir", lambda root: system_root)
    monkeypatch.setattr(
        health.env,
        "services_document",
        lambda root: {"demo": {"logging": {"dirs": {"user": ["demo"]}}}},
    )
    seen: list[tuple[Path | None, str, str, str]] = []

    def reader(root: Path | None, field: str, fallback: str, command: str) -> str:
        """Record the shared read and answer the configured size."""
        seen.append((root, field, fallback, command))
        return "1024"

    monkeypatch.setattr(health.logs_settings, "logging_default", reader)
    health._check_log_health(tmp_path)
    assert seen == [
        (tmp_path, "maxSize", str(health.logs_settings.ROTATION_MAX_SIZE), "apply")
    ]
    captured = capsys.readouterr()
    assert "is 2048 bytes, exceeds maxSize 1024 bytes, rotating now" in captured.out
    assert "health: logs ok\n" in captured.out


def test_a_non_scalar_log_size_default_ends_the_run_as_an_apply_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed maxSize default reaches ``run`` as an ApplyError, never the reader's error."""
    schema = tmp_path / "src" / "nucleus_svc" / "services.schema.json"
    schema.parent.mkdir(parents=True)
    schema.write_text(
        '{"definitions": {"loggingEntry": {"properties": '
        '{"maxSize": {"default": []}}}}}',
        encoding="utf-8",
    )
    _stub_checks(monkeypatch)
    monkeypatch.setattr(health.env, "log_dir", lambda root: tmp_path / "user-logs")
    monkeypatch.setattr(
        health.env, "system_log_dir", lambda root: tmp_path / "system-logs"
    )
    monkeypatch.setattr(health.env, "services_document", lambda root: {})
    with pytest.raises(ApplyError, match="maxSize default is not a scalar"):
        health.run(
            tmp_path,
            min_free_bytes=0,
            secret_health=False,
            log_health=True,
            prefix=(),
        )
