"""Tests for the read-only Nix store audit."""

import inspect
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream, sudo
from nucleus.core.command import command_argv
from nucleus_apply import store

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(status: int = 0, stdout: str = "") -> process.Completed:
    """Return a captured result with the given status and stdout."""
    return process.Completed(argv=(), returncode=status, stdout=stdout, stderr="")


def _assert_strict_env(options: Mapping[str, object]) -> None:
    """Assert the child carries the noninteractive environment marker."""
    env = options["env"]
    assert isinstance(env, Mapping)
    assert env[sudo.NONINTERACTIVE_ENV] == "1"


def test_store_audit_streams_gc_and_restart_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GC-root listing and linux-builder restart actions stream live under store."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the operation options and script the probe answers."""
        calls.append((argv, options))
        if argv[:2] == ("nix-store", "--gc"):
            return _completed(0, "/nix/store/root -> /nix/var/nix/profiles/system\n")
        if "print" in argv:
            return _completed(1)
        if "kickstart" in argv:
            return _completed(0)
        return _completed(1)

    monkeypatch.setattr(store.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(store.env, "is_root", lambda **kwargs: False)
    monkeypatch.setattr(store.stream, "run", fake)
    store._gc_roots()
    store._builder_ready(tmp_path, sudo.SUDO_PREFIX)
    gc_argv, gc_options = calls[0]
    assert gc_argv == ("nix-store", "--gc", "--print-roots")
    assert gc_options["display"] is stream.Display.LIVE
    assert gc_options["label"] == "store"
    assert gc_options["check"] is False
    _assert_strict_env(gc_options)
    builder_argv, builder_options = calls[1]
    assert builder_argv == command_argv(
        tmp_path / "src", "svc", "status", "linux-builder"
    )
    assert builder_options["label"] == ""
    for _argv, options in calls[2:]:
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "store"
        assert options["check"] is False
        _assert_strict_env(options)
    kickstarts = [argv for argv, _ in calls if "kickstart" in argv]
    assert kickstarts == [
        (
            *sudo.SUDO_PREFIX,
            "launchctl",
            "kickstart",
            "-k",
            f"system/{store._BUILDER_DOMAIN}",
        )
    ]


def test_store_privileged_calls_receive_the_session_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The privileged helper uses the prefix it is given unless already root."""
    monkeypatch.setattr(store.env, "is_root", lambda **kwargs: False)
    assert store._privileged(("echo", "x"), ("priv", "-n")) == (
        "priv",
        "-n",
        "echo",
        "x",
    )
    monkeypatch.setattr(store.env, "is_root", lambda **kwargs: True)
    assert store._privileged(("echo", "x"), ("priv", "-n")) == ("echo", "x")


def test_generations_listing_uses_the_session_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The privileged generation listing builds its command from the given prefix."""
    monkeypatch.setattr(store.shutil, "which", lambda name: "/bin/darwin-rebuild")
    monkeypatch.setattr(store.env, "is_root", lambda **kwargs: False)
    seen: list[tuple[str, ...]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the privileged argv and answer one generation line."""
        del options
        seen.append(tuple(argv))
        return _completed(0, "1\t2026-01-01 00:00:00\n")

    monkeypatch.setattr(store.stream, "run", fake)
    captured = store._capture_generations(sudo.SUDO_PREFIX)
    assert captured is not None
    assert seen == [(*sudo.SUDO_PREFIX, "darwin-rebuild", "--list-generations")]


def test_audit_has_no_separate_ticket_session() -> None:
    """Store audit no longer owns an independent keepalive or ticket probe."""
    assert not hasattr(store, "_acquire_privileges")


def test_audit_requires_an_explicit_prefix_and_forwards_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit has no hidden default and hands its explicit prefix to every section."""
    assert (
        inspect.signature(store.audit).parameters["prefix"].default
        is inspect.Parameter.empty
    )
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(
        store, "_closures", lambda **k: calls.append(("closures", None))
    )
    monkeypatch.setattr(
        store,
        "_generations",
        lambda prefix, **k: calls.append(("generations", tuple(prefix))),
    )
    monkeypatch.setattr(
        store,
        "_reclaim_hint",
        lambda prefix, **k: calls.append(("reclaim", tuple(prefix))),
    )
    monkeypatch.setattr(store, "_gc_roots", lambda **k: calls.append(("roots", None)))
    monkeypatch.setattr(
        store,
        "_stale_results",
        lambda root: calls.append(("stale", root)),
    )
    monkeypatch.setattr(
        store,
        "_builder_store",
        lambda root, prefix, **k: calls.append(("builder", tuple(prefix))),
    )
    store.audit(Path("/repo"), prefix=("priv", "-n"))
    assert calls == [
        ("closures", None),
        ("generations", ("priv", "-n")),
        ("reclaim", ("priv", "-n")),
        ("roots", None),
        ("stale", Path("/repo")),
        ("builder", ("priv", "-n")),
    ]


def test_fail_with_output_reports_once_without_a_replay_parameter(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The failure helper takes only a message because the child already streamed."""
    with pytest.raises(store.ApplyError):
        store._fail_with_output("store: failed")
    captured = capsys.readouterr()
    assert captured.err == "apply: error: store: failed\n"
    assert captured.out == ""


@pytest.mark.parametrize("message", ("", "   ", "\t\n"))
def test_fail_with_output_rejects_empty_message(
    message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The failure helper rejects an empty or whitespace message without output."""
    with pytest.raises(ValueError):
        store._fail_with_output(message)
    assert capsys.readouterr().err == ""


def test_builder_store_reports_a_concrete_error_when_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A builder that cannot become ready reports a concrete ApplyError."""
    monkeypatch.setattr(store.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(store.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(store, "_start_builder", lambda root, **options: False)
    monkeypatch.setattr(store, "_builder_ready", lambda root, prefix, **options: False)
    with pytest.raises(store.ApplyError) as raised:
        store._builder_store(tmp_path, ())
    assert str(raised.value).strip()


def test_failed_store_probes_name_the_streamed_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every failed store probe points to the streamed output, not below."""
    monkeypatch.setattr(store.shutil, "which", lambda _name: "/bin/nix")
    monkeypatch.setattr(store.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        store.stream,
        "run",
        lambda argv, **_options: _completed(1),
    )
    for probe, message in (
        (lambda: store._closures(), "nix path-info --json --all --closure-size"),
        (lambda: store._gc_roots(), "nix-store --gc --print-roots"),
        (
            lambda: store._ssh_store(),
            "linux-builder store audit failed after 3 attempts",
        ),
    ):
        with pytest.raises(store.ApplyError):
            probe()
        err = capsys.readouterr().err
        assert "output was streamed above" in err
        assert message in err
        assert "see output below" not in err
