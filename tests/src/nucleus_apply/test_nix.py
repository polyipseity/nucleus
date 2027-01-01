"""Tests for the Nix child construction and the one-shot eval-cache repair."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NoReturn

import pytest

from nucleus.core import process, stream, sudo
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress
from nucleus_apply import env, nix, rebuild, stages

"""Public API of this test module (empty)."""
__all__ = ()

"""The stderr line the keep-derivations GC defect prints."""
_SIGNATURE = "error: don't know how to recreate store derivation '/nix/store/a.drv'"


def _completed(status: int, stderr: str = "", stdout: str = "") -> process.Completed:
    """Return a captured result with the given status and streams."""
    return process.Completed(
        argv=("nix", "eval"),
        returncode=status,
        stdout=stdout,
        stderr=stderr,
    )


def test_a_clean_run_is_one_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful attempt is never retried."""
    attempts: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the options the invocation received."""
        attempts.append(options)
        return _completed(0)

    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(nix.stream, "run", fake)
    assert (
        nix.run(
            tmp_path,
            ("build", "./src#probe"),
            as_root=False,
            prefix=sudo.SUDO_PREFIX,
            label=stages.REBUILD.name,
        ).returncode
        == 0
    )
    assert len(attempts) == 1
    options = attempts[0]
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "rebuild"
    assert isinstance(options["env"], dict)
    assert options["env"]["NIX_PATH"] == "nixpkgs=/nix/store/pinned-nixpkgs"
    assert options["env"][sudo.NONINTERACTIVE_ENV] == "1"
    assert options["watch"] is None
    assert options["check"] is False
    assert options["progress"] is None


def test_the_stage_progress_reaches_the_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stage progress object is forwarded to the one supervised child."""
    attempts: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the options the invocation received."""
        attempts.append(options)
        return _completed(0)

    stage_progress = Progress(Identity("rebuild", "rebuild"), interval=60.0)
    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(nix.stream, "run", fake)
    nix.run(
        tmp_path,
        ("build", "./src#probe"),
        as_root=False,
        prefix=sudo.SUDO_PREFIX,
        label=stages.REBUILD.name,
        progress=stage_progress,
    )
    assert attempts[0]["progress"] is stage_progress


def test_an_unrelated_failure_is_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure without the signature keeps the child's status and runs once."""
    attempts: list[object] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the argv the invocation received."""
        attempts.append(argv)
        return _completed(42, "error: something else\n")

    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(nix.stream, "run", fake)
    assert (
        nix.run(
            tmp_path,
            ("build", "./src#probe"),
            as_root=False,
            prefix=sudo.SUDO_PREFIX,
            label=stages.REBUILD.name,
        ).returncode
        == 42
    )
    assert len(attempts) == 1


def test_the_signature_gets_exactly_one_repair_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The defect earns one retry, whose configuration disables the eval cache."""
    configs: list[str] = []

    def fake(
        argv: tuple[str, ...],
        *,
        env: Mapping[str, str] | None = None,
        **options: object,
    ) -> process.Completed:
        """Record each attempt's configuration and fail the first one."""
        assert env is not None
        configs.append(env["NIX_CONFIG"])
        return _completed(1, _SIGNATURE) if len(configs) == 1 else _completed(0)

    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(nix.stream, "run", fake)
    monkeypatch.setenv("NIX_CONFIG", "max-jobs = 4")
    assert (
        nix.run(
            tmp_path,
            ("build", "./src#probe"),
            as_root=False,
            prefix=sudo.SUDO_PREFIX,
            label=stages.REBUILD.name,
        ).returncode
        == 0
    )
    assert len(configs) == 2
    assert configs[0] == "max-jobs = 4"
    assert configs[1] == "max-jobs = 4\neval-cache = false"
    err = capsys.readouterr().err
    assert err.count("warning:") == 1
    assert "NixOS/nix PR #15616" in err


def test_a_failed_repair_reports_the_original_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the retry also fails, the caller receives the first attempt's child."""
    first = _completed(42, _SIGNATURE)
    retry = _completed(9, "retry tail")
    results = iter([first, retry])
    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(nix.stream, "run", lambda argv, **options: next(results))
    returned = nix.run(
        tmp_path,
        ("build", "./src#probe"),
        as_root=False,
        prefix=sudo.SUDO_PREFIX,
        label=stages.REBUILD.name,
    )
    assert returned is first
    assert returned.returncode == 42


def test_the_watch_reaches_the_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller's lock watch is handed to the live runner unchanged."""

    def never_expire(wait: stream.WaitExpired) -> NoReturn:
        """Fail the test if the stub watch ever expires."""
        raise AssertionError(f"unexpected expiry: {wait}")

    watch = stream.LockWatch(
        start_marker="waiting for the big garbage collector lock",
        end_marker=None,
        deadline=900,
        interval=45,
        on_wait=lambda elapsed: None,
        on_expire=never_expire,
    )
    watches: list[object] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the watch option and succeed."""
        watches.append(options["watch"])
        return _completed(0)

    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(nix.stream, "run", fake)
    assert (
        nix.run(
            tmp_path,
            ("build", "./src#probe"),
            as_root=False,
            prefix=sudo.SUDO_PREFIX,
            label=stages.REBUILD.name,
            watch=watch,
        ).returncode
        == 0
    )
    assert watches == [watch]


def test_the_unprivileged_argv_is_nix_with_the_dirty_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user-level invocation passes the arguments through unchanged."""
    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    assert nix.argv(
        tmp_path,
        ("build", "./src#probe"),
        as_root=False,
        prefix=sudo.SUDO_PREFIX,
        label=stages.REBUILD.name,
    ) == (
        "nix",
        "--option",
        "warn-dirty",
        "false",
        "build",
        "./src#probe",
    )


def test_the_privileged_argv_forwards_the_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The escalated form hands sudo the configuration, the pin, and the colours."""
    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setenv("NIX_CONFIG", "max-jobs = 4")
    monkeypatch.setenv("TERM", "xterm-256color")
    argv = nix.argv(
        tmp_path,
        ("build", "./src#probe"),
        as_root=True,
        config="max-jobs = 4",
        prefix=sudo.SUDO_PREFIX,
        label=stages.REBUILD.name,
    )
    assert argv[:4] == (*sudo.SUDO_PREFIX, "-H", "env")
    assert f"{sudo.NONINTERACTIVE_ENV}=1" in argv
    assert "NIX_CONFIG=max-jobs = 4" in argv
    assert "NIX_PATH=nixpkgs=/nix/store/pinned-nixpkgs" in argv
    assert "TERM=xterm-256color" in argv
    assert argv[-6:] == (
        "nix",
        "--option",
        "warn-dirty",
        "false",
        "build",
        "./src#probe",
    )


def test_the_privileged_argv_uses_the_supplied_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The escalated form prepends the prefix it receives rather than a literal."""
    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    argv = nix.argv(
        tmp_path,
        ("build", "./src#probe"),
        as_root=True,
        prefix=("priv", "-n"),
    )
    assert argv[:4] == ("priv", "-n", "-H", "env")
    assert "sudo" not in argv


def test_the_pin_environment_wins_over_the_eval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recorded pin is used without asking Nix to evaluate the flake input."""
    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        nix.stream,
        "run",
        lambda argv, **options: calls.append(tuple(argv)) or _completed(0),
    )
    assert (
        nix._nixpkgs(tmp_path, label=stages.REBUILD.name) == "/nix/store/pinned-nixpkgs"
    )
    assert calls == []


def test_a_missing_pin_evaluates_hidden_and_keeps_its_answer_off_the_console(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The eval reads the store path as a hidden protocol probe."""
    monkeypatch.delenv(env.PIN_ENV, raising=False)
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the eval options and answer a store path."""
        calls.append((tuple(argv), options))
        return _completed(0, stdout="/nix/store/evaluated-nixpkgs\n")

    monkeypatch.setattr(nix.stream, "run", fake)
    assert (
        nix._nixpkgs(tmp_path, label=stages.REBUILD.name)
        == "/nix/store/evaluated-nixpkgs"
    )
    argv, options = calls[0]
    assert argv == (
        "nix",
        "eval",
        "--raw",
        "--impure",
        f"{tmp_path / 'src'}#flakeInputs.nixpkgs.outPath",
    )
    assert "cwd" not in options
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.PROTOCOL
    assert options["label"] == "rebuild"
    assert options["check"] is True
    assert "out" not in options and "err" not in options
    assert options["report"] is None
    assert options["stage"] == ""
    child_env = options["env"]
    assert isinstance(child_env, Mapping)
    assert child_env[sudo.NONINTERACTIVE_ENV] == "1"


def test_a_missing_pin_eval_failure_reports_the_concrete_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An eval that cannot answer fails with its concrete error and no placeholder."""
    monkeypatch.delenv(env.PIN_ENV, raising=False)

    def fail(argv: Sequence[str], **options: object) -> process.Completed:
        """Answer a non-zero checked eval with a concrete stderr message."""
        del argv
        completed = _completed(1, "error: path does not contain a flake")
        if options.get("check"):
            raise process.CommandFailed(completed)
        return completed

    monkeypatch.setattr(nix.stream, "run", fail)
    with pytest.raises(nix.ApplyError, match="path does not contain a flake"):
        nix._nixpkgs(tmp_path, label=stages.REBUILD.name)


def test_nix_run_returns_completed_and_fatal_caller_raises_command_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run returns the child's Completed and _require propagates it as CommandFailed."""
    completed = process.Completed(
        argv=("nix", "build", "./src#probe"),
        returncode=7,
        stdout="",
        stderr="boom\n",
    )
    monkeypatch.setenv(env.PIN_ENV, "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(nix.stream, "run", lambda argv, **options: completed)
    returned = nix.run(
        tmp_path,
        ("build", "./src#probe"),
        as_root=False,
        prefix=sudo.SUDO_PREFIX,
        label=stages.REBUILD.name,
    )
    assert returned is completed
    with pytest.raises(process.CommandFailed) as raised:
        rebuild._require(returned)
    assert raised.value.completed is completed


def test_expired_is_the_public_store_lock_expiry_callback() -> None:
    """The store-lock expiry callback is public and no private spelling remains."""
    assert callable(nix.expired)
    assert not hasattr(nix, "_expired")
    assert nix.expired.__name__ == "expired"


def test_nix_module_keeps_no_keepalive_or_captured_run() -> None:
    """The detached keepalive and process.run are gone from the module."""
    source = Path(nix.__file__).read_text(encoding="utf-8")
    assert not hasattr(nix, "SudoKeepalive")
    assert not hasattr(nix, "keepalive")
    assert not hasattr(nix, "eval_cache")
    assert "process.run" not in source
    assert "SudoKeepalive" not in source
    assert "/bin/sh" not in source
