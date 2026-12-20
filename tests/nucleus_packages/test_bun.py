"""Behaviour of ``install-bun-packages``: the argv it builds and its failures."""

import json
from collections.abc import Callable, Mapping, Sequence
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


class _Runner:
    """A ``process.run`` stand-in that records argv and can lay down a binary."""

    def __init__(self) -> None:
        """Start with no recorded calls and no side effect."""
        self.calls: list[tuple[str, ...]] = []
        self.answers: dict[tuple[str, ...], process.Completed] = {}
        self.effect: Callable[[tuple[str, ...]], None] | None = None

    def run(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Record the call, apply the side effect, and answer with the canned result."""
        del env, check
        call = tuple(argv)
        self.calls.append(call)
        if self.effect is not None:
            self.effect(call)
        return self.answers.get(call, process.Completed(call, 0, "", ""))


def _runner(monkeypatch: pytest.MonkeyPatch) -> _Runner:
    """Replace ``process.run`` with the recorder and return it."""
    runner = _Runner()
    monkeypatch.setattr(process, "run", runner.run)
    return runner


def _binary(root: Path, name: str) -> str:
    """Create an executable stand-in for a store binary and return its path."""
    (root / "store").mkdir(parents=True, exist_ok=True)
    path = root / "store" / name
    path.write_text("")
    path.chmod(0o755)
    return str(path)


def _lockfile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, document: Mapping[str, object]
) -> None:
    """Point the lockfile lookup at ``document`` in ``tmp_path``."""
    path = tmp_path / "lockfile.json"
    path.write_text(json.dumps(document))
    monkeypatch.setattr(
        locks, "discover", lambda: locks.Paths(tmp_path, path, None, None)
    )


def _argv(
    tmp_path: Path, desired: object, *, bun: str | None = None
) -> tuple[str, ...]:
    """Return the argv Nix builds for one convergence run."""
    return (
        "install-bun-packages",
        "/nix/jq",
        bun or _binary(tmp_path, "bun"),
        "/nix/awk",
        _binary(tmp_path, "node-gyp"),
        _binary(tmp_path, "python3"),
        _binary(tmp_path, "make"),
        json.dumps(desired),
    )


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the home directory at ``tmp_path`` so bun's record and bin dir land there.

    WHY ``USERPROFILE`` too: ``pathlib`` expands ``~`` from ``HOME`` on POSIX and
    from ``USERPROFILE`` on Windows, so one without the other left the command
    reading the real profile on the Windows runner.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def _records(home: Path, dependencies: Mapping[str, str]) -> None:
    """Write bun's global record with ``dependencies``."""
    record = home / ".bun" / "install" / "global" / "package.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"dependencies": dict(dependencies)}))


def _links(home: Path, *binaries: str) -> None:
    """Lay down the binaries bun would link into its global bin directory."""
    directory = home / ".bun" / "bin"
    directory.mkdir(parents=True, exist_ok=True)
    for name in binaries:
        (directory / name).write_text("")


def test_it_installs_a_pinned_package_without_lifecycle_scripts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A package outside the allowlist is installed with scripts disabled."""
    home = _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"bun": {"safe-rm": "3.4.1"}})
    runner = _runner(monkeypatch)
    runner.effect = lambda call: _links(home, "safe-rm") if "install" in call else None

    assert _invoke(_argv(tmp_path, [{"name": "safe-rm"}])) == 0
    assert runner.calls == [
        (
            _binary(tmp_path, "bun"),
            "install",
            "-g",
            "--linker",
            "hoisted",
            "--ignore-scripts",
            "safe-rm@3.4.1",
        )
    ]


def test_an_allowlisted_package_runs_its_lifecycle_scripts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The allowlist is the only place a postinstall script may run."""
    home = _home(monkeypatch, tmp_path)
    lockfile = tmp_path / "lockfile.json"
    lockfile.write_text(json.dumps({"bun": {"onnxruntime-node": "1.20.1"}}))
    allowlist = tmp_path / "lifecycle-allowlist.json"
    allowlist.write_text(json.dumps({"onnxruntime-node": {"reason": "native"}}))
    monkeypatch.setattr(
        locks, "discover", lambda: locks.Paths(tmp_path, lockfile, allowlist, None)
    )
    runner = _runner(monkeypatch)
    runner.effect = lambda call: (
        _links(home, "onnxruntime-node") if "install" in call else None
    )

    assert _invoke(_argv(tmp_path, [{"name": "onnxruntime-node"}])) == 0
    assert "--ignore-scripts" not in runner.calls[0]
    assert runner.calls[0][-1] == "onnxruntime-node@1.20.1"


def test_a_git_pin_installs_from_the_revision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A repository pin carries no version, so the revision is the spec."""
    home = _home(monkeypatch, tmp_path)
    _lockfile(
        monkeypatch,
        tmp_path,
        {"bun": {"@scope/tool": {"source": "https://example/tool", "rev": "abc123"}}},
    )
    runner = _runner(monkeypatch)
    runner.effect = lambda call: _links(home, "tool") if "install" in call else None

    assert _invoke(_argv(tmp_path, [{"name": "@scope/tool"}])) == 0
    assert runner.calls[0][-1] == "git+https://example/tool#abc123"


def test_a_drifted_version_is_reinstalled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The recorded version is what the pin is converged against."""
    home = _home(monkeypatch, tmp_path)
    _records(home, {"safe-rm": "3.0.0"})
    _links(home, "safe-rm")
    _lockfile(monkeypatch, tmp_path, {"bun": {"safe-rm": "3.4.1"}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "safe-rm"}])) == 0
    assert runner.calls[0][-1] == "safe-rm@3.4.1"


def test_a_converged_package_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is installed or removed when the record and the pin agree."""
    home = _home(monkeypatch, tmp_path)
    _records(home, {"safe-rm": "3.4.1"})
    _links(home, "safe-rm")
    _lockfile(monkeypatch, tmp_path, {"bun": {"safe-rm": "3.4.1"}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "safe-rm"}])) == 0
    assert runner.calls == []
    assert capsys.readouterr().out == ""


def test_an_unmanaged_package_is_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Global packages this repository never declared are removed, not kept."""
    home = _home(monkeypatch, tmp_path)
    _records(home, {"left-pad": "1.3.0"})
    _lockfile(monkeypatch, tmp_path, {"bun": {}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [])) == 0
    assert runner.calls == [(_binary(tmp_path, "bun"), "remove", "-g", "left-pad")]


def test_an_install_that_links_no_binary_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing binary means the CLI never reaches PATH, which is the point."""
    _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"bun": {"safe-rm": "3.4.1"}})
    _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "safe-rm"}])) == 1
    assert "installed but binary 'safe-rm' not found" in capsys.readouterr().err


def test_a_missing_toolchain_binary_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """node-gyp's Python is a store path, never a PATH lookup."""
    _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"bun": {}})
    runner = _runner(monkeypatch)
    argv = list(_argv(tmp_path, []))
    argv[5] = "/nix/store/none/python3"

    assert _invoke(argv) == 1
    assert runner.calls == []
    assert "node-gyp requires a Python interpreter" in capsys.readouterr().err


def test_a_failed_install_returns_the_child_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``set -e`` ended the run at the failing ``bun install``."""
    _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"bun": {"safe-rm": "3.4.1"}})
    runner = _runner(monkeypatch)
    install = (
        _binary(tmp_path, "bun"),
        "install",
        "-g",
        "--linker",
        "hoisted",
        "--ignore-scripts",
        "safe-rm@3.4.1",
    )
    runner.answers[install] = process.Completed(install, 5, "", "boom")

    assert _invoke(_argv(tmp_path, [{"name": "safe-rm"}])) == 5
    assert "failed" in capsys.readouterr().err


def test_a_missing_argument_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The desired list is the seventh argument and nothing else supplies it."""
    _home(monkeypatch, tmp_path)
    _runner(monkeypatch)

    assert _invoke(("install-bun-packages", "/nix/jq", _binary(tmp_path, "bun"))) == 1
    assert "usage: install-bun-packages" in capsys.readouterr().err


def test_a_malformed_desired_list_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-object desired entry fails cleanly instead of escaping as TypeError."""
    _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"bun": {}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, ["not-an-object"])) == 1
    assert runner.calls == []
    assert "could not parse the desired bun package list" in capsys.readouterr().err
