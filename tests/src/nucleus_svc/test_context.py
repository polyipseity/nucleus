"""Behaviour of the host, root, and log-root resolvers the service commands share."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from nucleus.core import platform_, process, stream
from nucleus_svc import context

"""Public API of this test module (empty)."""
__all__ = ()


def _services(root: Path, log_dir: str) -> Path:
    """Write a ``services.json`` carrying ``log_dir`` for the Windows host."""
    modules = root / "src" / "nucleus_svc"
    modules.mkdir(parents=True)
    document = {"$logging": {"Windows": {"logDir": log_dir, "systemLogDir": log_dir}}}
    (modules / "services.json").write_text(json.dumps(document), encoding="utf-8")
    return root


def test_the_windows_platform_names_the_registry_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registry carries a Windows host, so its key is the one to read."""
    monkeypatch.delenv("NUCLEUS_HOST", raising=False)
    monkeypatch.setattr(platform_.sys, "platform", "win32")

    assert context.host_name() == "Windows"


def test_the_windows_log_root_expands_its_percent_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``%LOCALAPPDATA%`` template is a directory name, not a literal path."""
    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("NUCLEUS_LOG_DIR", raising=False)
    root = _services(tmp_path / "repo", "%LOCALAPPDATA%\\nucleus\\log")
    monkeypatch.setattr(context, "repository_root", lambda: root)
    monkeypatch.setattr(context, "host_name", lambda: "Windows")

    # WHY the separator stays literal: the template is the Windows one, and a
    # POSIX host keeps each backslash as one component name.
    assert str(context.log_dir()) == f"{local}\\nucleus\\log"


def test_services_json_honors_the_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """NUCLEUS_SERVICES_JSON replaces the checkout registry path."""
    registry = tmp_path / "services.json"
    monkeypatch.setenv("NUCLEUS_SERVICES_JSON", str(registry))

    assert context.services_json() == registry


def test_services_json_falls_back_to_the_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without an override the registry sits under the repository root."""
    monkeypatch.delenv("NUCLEUS_SERVICES_JSON", raising=False)
    monkeypatch.setattr(context, "repository_root", lambda: tmp_path)

    assert context.services_json() == tmp_path / "src" / "nucleus_svc" / "services.json"


def test_boot_probes_are_hidden_with_the_background_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every boot-identity probe stays hidden, labelled svc, with its reason."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record each probe and answer a successful boot stamp."""
        seen.append((argv, options))
        text = (
            "sec = 2026, usec = 0\n"
            if argv[:1] == ("sysctl",)
            else "boot 2026-01-01\n"
            if argv[:1] == ("who",)
            else "2026-01-01\n"
        )
        return process.Completed(argv=argv, returncode=0, stdout=text, stderr="")

    monkeypatch.setattr(stream, "run", run)
    assert context._uptime_boot_time() == "2026-01-01"
    assert context._sysctl_boot_time() == "2026"
    assert context._who_boot_time() == "2026-01-01"
    assert seen[1][0] == ("sysctl", "-n", "kern.boottime")
    assert [argv for argv, _options in seen] == [
        ("uptime", "-s"),
        ("sysctl", "-n", "kern.boottime"),
        ("who", "-b"),
    ]
    for _argv, options in seen:
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.BACKGROUND
        assert options["label"] == "svc"
        assert options["check"] is False


def test_an_elevated_invoking_user_honors_the_explicit_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NUCLEUS_USERNAME names the target user during an elevated run."""
    monkeypatch.setenv("NUCLEUS_USERNAME", "tester")
    monkeypatch.delenv("SUDO_USER", raising=False)
    monkeypatch.delenv("SUDO_UID", raising=False)
    monkeypatch.setattr(context, "elevated", lambda: True)
    monkeypatch.setattr(
        context,
        "_named_uid",
        lambda name: 501 if name == "tester" else None,
        raising=False,
    )

    assert context.invoking_user() == context.InvokingUser("tester", 501)


def test_the_explicit_target_wins_over_a_sudo_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The activation target outranks the sudo pair naming its caller."""
    monkeypatch.setenv("NUCLEUS_USERNAME", "tester")
    monkeypatch.setenv("SUDO_USER", "caller")
    monkeypatch.setenv("SUDO_UID", "1000")
    monkeypatch.setattr(context, "elevated", lambda: True)
    monkeypatch.setattr(context, "_named_uid", lambda name: 501, raising=False)

    assert context.invoking_user() == context.InvokingUser("tester", 501)


def test_an_elevated_invoking_user_without_a_target_is_unresolved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Elevation with no target user stays unresolved instead of guessing root."""
    for name in ("NUCLEUS_USERNAME", "SUDO_USER", "SUDO_UID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(context, "elevated", lambda: True)

    assert context.invoking_user() is None


def test_an_elevated_unresolvable_target_is_unresolved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit target the account database cannot resolve stays unresolved."""
    monkeypatch.setenv("NUCLEUS_USERNAME", "ghost")
    monkeypatch.delenv("SUDO_USER", raising=False)
    monkeypatch.delenv("SUDO_UID", raising=False)
    monkeypatch.setattr(context, "elevated", lambda: True)
    monkeypatch.setattr(context, "_named_uid", lambda name: None, raising=False)

    assert context.invoking_user() is None


def test_an_empty_explicit_target_is_treated_as_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty NUCLEUS_USERNAME falls back to the sudo pair like an absent one."""
    monkeypatch.setenv("NUCLEUS_USERNAME", "")
    monkeypatch.setenv("SUDO_USER", "caller")
    monkeypatch.setenv("SUDO_UID", "1000")
    monkeypatch.setattr(context, "elevated", lambda: True)

    assert context.invoking_user() == context.InvokingUser("caller", 1000)


def test_the_named_uid_lookup_reads_the_account_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real lookup accepts a known account and rejects a missed or empty name."""

    def getpwnam(name: str) -> SimpleNamespace:
        """Return one fake account entry for ``tester`` and miss every other name."""
        if name != "tester":
            raise KeyError(name)
        return SimpleNamespace(pw_uid=501)

    monkeypatch.setattr(context.sys, "platform", "darwin")
    monkeypatch.setattr(
        context,
        "pwd",
        SimpleNamespace(getpwnam=getpwnam),
        raising=False,
    )

    assert context._named_uid("tester") == 501
    assert context._named_uid("ghost") is None
    assert context._named_uid("") is None


def test_boot_probe_failure_returns_no_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed probe is an absent source, not a fabricated boot identity."""
    monkeypatch.setattr(
        stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=1, stdout="stale output\n", stderr="denied\n"
        ),
    )
    assert context._uptime_boot_time() == ""
    assert context._sysctl_boot_time() == ""
    assert context._who_boot_time() == ""
