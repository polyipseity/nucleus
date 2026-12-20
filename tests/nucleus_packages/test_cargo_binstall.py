"""Behaviour of ``install-cargo-binstall-packages``."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus_packages import locks, main

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(argv: Sequence[str]) -> int:
    """Run the package dispatcher over ``argv`` as a top-level invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


"""A ``cargo install --list`` answer for a crate installed at ``version``."""


def _listing(crate: str, version: str) -> str:
    """Return the two lines ``cargo install --list`` prints for one crate."""
    return f"{crate} v{version}:\n    {crate}\n"


class _Runner:
    """A ``process.run`` stand-in that records argv, environment, and canned answers."""

    def __init__(self) -> None:
        """Start with no recorded calls and no canned answers."""
        self.calls: list[tuple[str, ...]] = []
        self.environments: list[Mapping[str, str] | None] = []
        self.answers: dict[tuple[str, ...], process.Completed] = {}

    def run(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Record the call and answer with the canned result for its argv."""
        del check
        call = tuple(argv)
        self.calls.append(call)
        self.environments.append(env)
        return self.answers.get(call, process.Completed(call, 0, "", ""))


def _runner(monkeypatch: pytest.MonkeyPatch) -> _Runner:
    """Replace ``process.run`` with the recorder and return it."""
    runner = _Runner()
    monkeypatch.setattr(process, "run", runner.run)
    return runner


def _lockfile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, document: Mapping[str, object]
) -> None:
    """Point the lockfile lookup at ``document`` in ``tmp_path``."""
    path = tmp_path / "lockfile.json"
    path.write_text(json.dumps(document))
    monkeypatch.setattr(
        locks, "discover", lambda: locks.Paths(tmp_path, path, None, None)
    )


def _argv(tmp_path: Path, desired: object, *, sccache: str | None = None) -> list[str]:
    """Return the argv Nix builds for one convergence run."""
    argv = [
        "install-cargo-binstall-packages",
        "/nix/jq",
        "/nix/awk",
        json.dumps(desired),
        str(tmp_path / "cargo"),
        str(tmp_path / "cargo-binstall"),
    ]
    if sccache is not None:
        argv.append(sccache)
    return argv


def test_it_installs_a_pinned_crate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The pin turns into a single ``crate@version`` token."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {"cargo-cache": "0.8.3"}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "cargo-cache"}])) == 0
    assert runner.calls == [
        ("cargo", "install", "--list"),
        (
            str(tmp_path / "cargo-binstall"),
            "--no-confirm",
            "cargo-cache@0.8.3",
        ),
    ]


def test_a_git_pin_installs_from_the_revision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A repository pin is a ``--git``/``--rev``/crate triple, not one token."""
    _lockfile(
        monkeypatch,
        tmp_path,
        {"cargo-binstall": {"tool": {"source": "https://example/tool", "rev": "abc"}}},
    )
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "tool"}])) == 0
    assert runner.calls[1] == (
        str(tmp_path / "cargo-binstall"),
        "--no-confirm",
        "--git",
        "https://example/tool",
        "--rev",
        "abc",
        "tool",
    )


def test_a_drifted_version_is_reinstalled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Reconciliation is version-aware, so a stale crate is replaced."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {"cargo-cache": "0.8.3"}})
    runner = _runner(monkeypatch)
    listing = ("cargo", "install", "--list")
    runner.answers[listing] = process.Completed(
        listing, 0, _listing("cargo-cache", "0.8.0"), ""
    )

    assert _invoke(_argv(tmp_path, [{"name": "cargo-cache"}])) == 0
    assert runner.calls[1][-1] == "cargo-cache@0.8.3"


def test_a_converged_host_reports_a_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A crate already at its pin is neither reinstalled nor uninstalled."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {"cargo-cache": "0.8.3"}})
    runner = _runner(monkeypatch)
    listing = ("cargo", "install", "--list")
    runner.answers[listing] = process.Completed(
        listing, 0, _listing("cargo-cache", "0.8.3"), ""
    )

    assert _invoke(_argv(tmp_path, [{"name": "cargo-cache"}])) == 0
    assert runner.calls == [listing]
    assert "all managed packages already converged" in capsys.readouterr().out


def test_an_unmanaged_crate_is_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Anything installed but undesired is removed through bare ``cargo``."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {}})
    runner = _runner(monkeypatch)
    listing = ("cargo", "install", "--list")
    runner.answers[listing] = process.Completed(
        listing, 0, _listing("stale-tool", "1.0.0"), ""
    )

    assert _invoke(_argv(tmp_path, [])) == 0
    assert runner.calls == [listing, ("cargo", "uninstall", "stale-tool")]
    assert "'stale-tool' removed" in capsys.readouterr().out


def test_sccache_becomes_the_rustc_wrapper(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """cargo-binstall's compile fallback needs an absolute wrapper path."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [], sccache="/nix/store/x/sccache")) == 0
    environment = runner.environments[0]
    assert environment is not None
    assert environment["RUSTC_WRAPPER"] == "/nix/store/x/sccache"
    assert str(tmp_path) in environment["PATH"]


def test_an_omitted_sccache_leaves_the_wrapper_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The sixth argument is optional, and its absence must not unset anything else."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [])) == 0
    environment = runner.environments[0]
    assert environment is not None
    assert "RUSTC_WRAPPER" not in environment


def test_a_missing_cargo_binstall_argument_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty fifth argument means Nix resolved nothing to install with."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {}})
    runner = _runner(monkeypatch)
    argv = _argv(tmp_path, [])
    argv[5] = ""

    assert _invoke(argv) == 1
    assert runner.calls == []
    assert "arg 5) is required" in capsys.readouterr().err


def test_a_failed_install_returns_the_child_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``set -e`` ended the run at the failing cargo-binstall."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {}})
    runner = _runner(monkeypatch)
    install = (str(tmp_path / "cargo-binstall"), "--no-confirm", "tool")
    runner.answers[install] = process.Completed(install, 2, "", "no crate")

    assert _invoke(_argv(tmp_path, [{"name": "tool"}])) == 2
    assert "failed" in capsys.readouterr().err


def test_a_malformed_desired_list_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-object desired entry fails cleanly instead of escaping as TypeError."""
    _lockfile(monkeypatch, tmp_path, {"cargo-binstall": {}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, ["not-an-object"])) == 1
    assert runner.calls == []
    assert (
        "could not parse the desired cargo-binstall crate list"
        in capsys.readouterr().err
    )
