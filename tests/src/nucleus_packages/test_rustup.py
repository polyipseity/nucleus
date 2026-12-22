"""Behaviour of ``init-rustup``: the argv it builds and its failure paths."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus.core.jsonio import JSON
from nucleus_packages import locks, main

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(argv: Sequence[str]) -> int:
    """Run the package dispatcher over ``argv`` as a top-level invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


def _capture(
    monkeypatch: pytest.MonkeyPatch,
    results: Mapping[tuple[str, ...], process.Completed] | None = None,
) -> list[tuple[str, ...]]:
    """Replace ``process.run`` with a recorder and return its call log."""
    calls: list[tuple[str, ...]] = []
    answers = {} if results is None else dict(results)

    def fake(
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Record one call and answer with the canned result for its argv."""
        del env, check
        call = tuple(argv)
        calls.append(call)
        return answers.get(call, process.Completed(call, 0, "", ""))

    monkeypatch.setattr(process, "run", fake)
    return calls


def _binary(root: Path) -> str:
    """Create an executable stand-in for the rustup store binary."""
    path = root / "rustup"
    path.write_text("")
    path.chmod(0o755)
    return str(path)


def _lockfile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, document: Mapping[str, JSON]
) -> None:
    """Point the lockfile lookup at ``document`` in ``tmp_path``."""
    lockfile = tmp_path / "lockfile.json"
    lockfile.write_text(json.dumps(document))
    monkeypatch.setattr(
        locks, "discover", lambda: locks.Paths(tmp_path, lockfile, None, None)
    )


def _unlocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report no reachable checkout, which is the unpinned install path."""
    monkeypatch.setattr(locks, "discover", lambda: locks.Paths(None, None, None, None))


def test_it_clears_the_default_and_installs_stable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No default toolchain, so ``rust-toolchain.toml`` stays authoritative."""
    rustup_binary = _binary(tmp_path)
    _unlocked(monkeypatch)
    calls = _capture(monkeypatch)

    assert _invoke(("init-rustup", rustup_binary)) == 0
    assert calls == [
        (rustup_binary, "default", "none"),
        (rustup_binary, "toolchain", "list"),
        (rustup_binary, "toolchain", "install", "stable", "--no-self-update"),
    ]
    assert "default toolchain set to none" in capsys.readouterr().out


def test_a_nightly_pin_is_appended_to_the_spec(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A nightly date suffix is valid, so the pin is the spec."""
    rustup_binary = _binary(tmp_path)
    _lockfile(monkeypatch, tmp_path, {"rustup": {"nightly": "nightly-2026-04-14"}})
    calls = _capture(monkeypatch)

    assert _invoke(("init-rustup", rustup_binary, "/nix/jq")) == 0
    assert calls[-1] == (
        rustup_binary,
        "toolchain",
        "install",
        "nightly-2026-04-14",
        "--no-self-update",
    )


def test_a_rolling_channel_pin_installs_the_bare_channel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """stable and beta reject the archive suffix, so only the channel is passed."""
    rustup_binary = _binary(tmp_path)
    _lockfile(monkeypatch, tmp_path, {"rustup": {"stable": "1.95.0"}})
    calls = _capture(monkeypatch)

    assert _invoke(("init-rustup", rustup_binary)) == 0
    assert calls[-1] == (
        rustup_binary,
        "toolchain",
        "install",
        "stable",
        "--no-self-update",
    )


def test_a_present_toolchain_is_not_reinstalled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``rustup toolchain list`` prefixes the spec it already has."""
    rustup_binary = _binary(tmp_path)
    _unlocked(monkeypatch)
    listed = (rustup_binary, "toolchain", "list")
    calls = _capture(
        monkeypatch,
        {listed: process.Completed(listed, 0, "stable-x86_64-linux (default)\n", "")},
    )

    assert _invoke(("init-rustup", rustup_binary)) == 0
    assert calls == [(rustup_binary, "default", "none"), listed]
    assert "stable toolchain already present" in capsys.readouterr().out


def test_a_missing_binary_is_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """This entry exists to initialise rustup, so its absence fails the step."""
    _unlocked(monkeypatch)
    calls = _capture(monkeypatch)

    assert _invoke(("init-rustup", "/nix/store/none/rustup")) == 1
    assert calls == []
    assert "cannot initialise the Rust toolchain" in capsys.readouterr().err


def test_a_failed_install_returns_the_child_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A child's status is the step's status, as ``set -e`` made it."""
    rustup_binary = _binary(tmp_path)
    _unlocked(monkeypatch)
    install = (
        rustup_binary,
        "toolchain",
        "install",
        "stable",
        "--no-self-update",
    )
    _capture(monkeypatch, {install: process.Completed(install, 3, "", "no network")})

    assert _invoke(("init-rustup", rustup_binary)) == 3
    assert "failed" in capsys.readouterr().err


def test_a_bare_call_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The caller must name the rustup binary it wants initialised."""
    _unlocked(monkeypatch)
    _capture(monkeypatch)

    assert _invoke(("init-rustup",)) == 1
    assert "usage: init-rustup" in capsys.readouterr().err
