"""Behaviour of ``install-uv-tools``: the specs, the flake pin, and the removal."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process, stream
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
    """Replace ``stream.run`` with a recorder and return its call log."""
    calls: list[tuple[str, ...]] = []
    answers = {} if results is None else dict(results)

    def fake(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record one call and answer with the canned result for its argv."""
        call = tuple(argv)
        calls.append(call)
        return answers.get(call, process.Completed(call, 0, "", ""))

    monkeypatch.setattr(stream, "run", fake)
    return calls


def _checkout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    lockfile: Mapping[str, object] | None = None,
    flake_lock: Mapping[str, object] | None = None,
) -> None:
    """Point the checkout lookup at the documents given, or at nothing."""
    pinned = None
    if lockfile is not None:
        pinned = tmp_path / "lockfile.json"
        pinned.write_text(json.dumps(lockfile))
    locked = None
    if flake_lock is not None:
        locked = tmp_path / "flake.lock"
        locked.write_text(json.dumps(flake_lock))
    monkeypatch.setattr(
        locks, "discover", lambda: locks.Paths(tmp_path, pinned, None, locked)
    )


def _argv(desired: object) -> tuple[str, ...]:
    """Return the argv Nix builds for one convergence run."""
    return (
        "install-uv-tools",
        "/nix/uv",
        "/nix/awk",
        "/nix/grep",
        "/nix/jq",
        json.dumps(desired),
    )


def test_it_installs_a_pinned_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A string pin becomes a ``==`` requirement, with builds disabled."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"ruff": "0.17.7"}})
    calls = _capture(monkeypatch)

    assert _invoke(_argv([{"name": "ruff"}])) == 0
    assert calls == [
        ("/nix/uv", "tool", "list"),
        ("/nix/uv", "tool", "install", "--no-build", "ruff==0.17.7"),
    ]


def test_a_flake_pin_resolves_through_the_flake_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``flake:<node>`` is never duplicated into the consolidated lockfile."""
    _checkout(
        monkeypatch,
        tmp_path,
        lockfile={"uv": {}},
        flake_lock={
            "nodes": {
                "nixpkgs": {
                    "locked": {
                        "type": "github",
                        "owner": "NixOS",
                        "repo": "nixpkgs",
                        "rev": "abc123",
                    }
                }
            }
        },
    )
    calls = _capture(monkeypatch)

    assert _invoke(_argv([{"name": "toolkit", "pin": "flake:nixpkgs"}])) == 0
    assert calls[1][-1] == "toolkit @ git+https://github.com/NixOS/nixpkgs@abc123"


def test_extras_attach_to_the_distribution_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """pip spells extras beside the name, not beside the pin."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"toolkit": "1.2.0"}})
    calls = _capture(monkeypatch)

    assert _invoke(_argv([{"name": "toolkit", "extras": "cli,extra"}])) == 0
    assert calls[1][-1] == "toolkit[cli,extra]==1.2.0"


def test_extras_follow_the_name_of_a_direct_reference(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``name[extras] @ url`` is the only valid direct-reference spelling."""
    _checkout(
        monkeypatch,
        tmp_path,
        lockfile={"uv": {}},
        flake_lock={
            "nodes": {
                "tool": {
                    "locked": {
                        "type": "git",
                        "url": "https://example/tool",
                        "rev": "abc",
                    }
                },
            }
        },
    )
    calls = _capture(monkeypatch)

    assert (
        _invoke(_argv([{"name": "toolkit", "pin": "flake:tool", "extras": "cli"}])) == 0
    )
    assert calls[1][-1] == "toolkit[cli] @ git+https://example/tool@abc"


def test_a_python_version_is_installed_before_any_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """uv owns the interpreter, so the tool install names it by version."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"toolkit": "1.0"}})
    calls = _capture(monkeypatch)

    assert _invoke(_argv([{"name": "toolkit", "python": "3.13"}])) == 0
    assert calls[0] == ("/nix/uv", "python", "list", "--only-installed")
    assert calls[1] == ("/nix/uv", "python", "install", "3.13")
    assert calls[3] == (
        "/nix/uv",
        "tool",
        "install",
        "--no-build",
        "--python",
        "3.13",
        "toolkit==1.0",
    )


def test_an_installed_python_version_is_not_reinstalled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A Python uv already reports installed is skipped, not installed again."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"toolkit": "1.0"}})
    listed = ("/nix/uv", "python", "list", "--only-installed")
    calls = _capture(
        monkeypatch,
        {
            listed: process.Completed(
                listed,
                0,
                "cpython-3.13.15-macos-aarch64-none /Users/demo/.local/bin/python3.13\n",
                "",
            )
        },
    )

    assert _invoke(_argv([{"name": "toolkit", "python": "3.13"}])) == 0
    assert ("/nix/uv", "python", "install", "3.13") not in calls
    assert calls == [
        listed,
        ("/nix/uv", "tool", "list"),
        (
            "/nix/uv",
            "tool",
            "install",
            "--no-build",
            "--python",
            "3.13",
            "toolkit==1.0",
        ),
    ]


def test_a_python_install_is_hidden_and_a_failure_fails_the_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The cosmetic install warning is hidden, while a non-zero install fails."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"toolkit": "1.0"}})
    install = ("/nix/uv", "python", "install", "3.13")
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one invocation, failing the Python install with a diagnostic."""
        call = tuple(argv)
        seen.append((call, options))
        if call == install:
            return process.Completed(
                call,
                7,
                "warning: Failed to patch install name",
                "error: Failed to download cpython\nno interpreter matching 3.13\n",
            )
        return process.Completed(call, 0, "", "")

    monkeypatch.setattr(stream, "run", fake)

    assert _invoke(_argv([{"name": "toolkit", "python": "3.13"}])) == 7
    err = capsys.readouterr().err
    assert (
        "uv: error: '/nix/uv python install 3.13' failed: no interpreter matching 3.13"
    ) in err
    assert "Failed to patch install name" not in err
    options = next(options for argv, options in seen if argv == install)
    assert options["display"] is stream.Display.HIDDEN
    assert options["check"] is False


def test_a_python_install_failure_bounds_the_diagnostic_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A very long stderr line is bounded in the reported install failure."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"toolkit": "1.0"}})
    install = ("/nix/uv", "python", "install", "3.13")
    _capture(
        monkeypatch,
        {install: process.Completed(install, 7, "", f"\n{'x' * 400}\n")},
    )

    assert _invoke(_argv([{"name": "toolkit", "python": "3.13"}])) == 7
    err = capsys.readouterr().err
    assert "x" * 200 not in err
    assert f"{'x' * 197}..." in err


def test_uv_probes_are_hidden(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The Python and tool listings are parsed probes, so they stay out of the log."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"toolkit": "1.0"}})
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one invocation and answer success."""
        call = tuple(argv)
        seen.append((call, options))
        return process.Completed(call, 0, "", "")

    monkeypatch.setattr(stream, "run", fake)

    assert _invoke(_argv([{"name": "toolkit", "python": "3.13"}])) == 0
    for probe in (
        ("/nix/uv", "python", "list", "--only-installed"),
        ("/nix/uv", "tool", "list"),
    ):
        options = next(options for argv, options in seen if argv == probe)
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.PROTOCOL


def test_an_unmanaged_tool_is_uninstalled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only the declared set survives; every other installed tool is uninstalled."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {}})
    listed = ("/nix/uv", "tool", "list")
    calls = _capture(
        monkeypatch, {listed: process.Completed(listed, 0, "stale v1.0.0\n", "")}
    )

    assert _invoke(_argv([])) == 0
    assert calls == [listed, ("/nix/uv", "tool", "uninstall", "stale")]


def test_a_drifted_version_is_reinstalled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The reinstall flag makes uv replace the tool rather than report it present."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"ruff": "0.17.7"}})
    listed = ("/nix/uv", "tool", "list")
    calls = _capture(
        monkeypatch, {listed: process.Completed(listed, 0, "ruff v0.5.0\n", "")}
    )

    assert _invoke(_argv([{"name": "ruff"}])) == 0
    assert calls[1] == (
        "/nix/uv",
        "tool",
        "install",
        "--no-build",
        "--reinstall",
        "ruff==0.17.7",
    )


def test_a_converged_host_reports_a_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is installed when every tool already sits at its pin."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"ruff": "0.17.7"}})
    listed = ("/nix/uv", "tool", "list")
    calls = _capture(
        monkeypatch, {listed: process.Completed(listed, 0, "ruff v0.17.7\n", "")}
    )

    assert _invoke(_argv([{"name": "ruff"}])) == 0
    assert calls == [listed]
    assert "already converged" in capsys.readouterr().out


def test_an_unknown_pin_source_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin the step cannot resolve must not silently install unpinned."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {}})
    _capture(monkeypatch)

    assert _invoke(_argv([{"name": "toolkit", "pin": "homebrew:toolkit"}])) == 1
    assert "unknown pin source 'homebrew:toolkit'" in capsys.readouterr().err


def test_a_flake_pin_without_a_flake_lock_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the lockfile the revision cannot be known."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {}})
    _capture(monkeypatch)

    assert _invoke(_argv([{"name": "toolkit", "pin": "flake:nixpkgs"}])) == 1
    assert "src/flake.lock not found" in capsys.readouterr().err


def test_a_name_with_a_space_is_skipped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The token check keeps a mangled name out of an install argv."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {}})
    calls = _capture(monkeypatch)

    assert _invoke(_argv([{"name": "bad name"}])) == 0
    assert calls == [("/nix/uv", "tool", "list")]
    assert "skipping invalid install token 'bad name'" in capsys.readouterr().out


def test_a_failed_install_returns_the_child_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed install ends the step with the child's status."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {"ruff": "0.17.7"}})
    install = ("/nix/uv", "tool", "install", "--no-build", "ruff==0.17.7")
    _capture(monkeypatch, {install: process.Completed(install, 2, "", "no wheel")})

    assert _invoke(_argv([{"name": "ruff"}])) == 2
    assert "failed" in capsys.readouterr().err


def test_a_missing_argument_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The desired list is the fifth argument and nothing else supplies it."""
    assert _invoke(("install-uv-tools", "/nix/uv")) == 2
    assert "usage: nucleus packages install-uv-tools" in capsys.readouterr().err


def test_a_malformed_desired_list_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-object desired entry fails cleanly instead of escaping as TypeError."""
    _checkout(monkeypatch, tmp_path, lockfile={"uv": {}})
    assert _invoke(_argv(["not-an-object"])) == 1
    assert "could not parse the desired uv tool list" in capsys.readouterr().err
