"""Behaviour of ``install-pi-packages``: the argv, the drift check, and both patches."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus_packages import locks, main, pi

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(argv: Sequence[str]) -> int:
    """Run the package dispatcher over ``argv`` as a top-level invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


"""The marker that tells the aliases patcher it knows the file's layout."""
_MARKER = 'readManifest(piPackageRoot)?.version === "0.85.0"'

"""The header sentence either patch rewrites."""
_HEADER = "// Only Pi 0.85.0's missing server exports may come from this extension."


class _Runner:
    """A ``process.run`` stand-in that records argv and answers with canned results."""

    def __init__(self) -> None:
        """Start with no recorded calls and no canned answers."""
        self.calls: list[tuple[str, ...]] = []
        self.answers: dict[tuple[str, ...], process.Completed] = {}

    def run(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Record the call and answer with the canned result for its argv."""
        del env, check
        call = tuple(argv)
        self.calls.append(call)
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


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the home directory at ``tmp_path`` so pi's records live there.

    WHY ``USERPROFILE`` too: ``pathlib`` expands ``~`` from ``HOME`` on POSIX and
    from ``USERPROFILE`` on Windows, so one without the other left the command
    reading the real profile on the Windows runner.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _argv(root: Path, desired: object) -> list[str]:
    """Return the argv Nix builds for one convergence run."""
    return [
        "install-pi-packages",
        "/nix/jq",
        _binary(root, "pi"),
        "/nix/awk",
        "/nix/sed",
        json.dumps(desired),
        str(root / "store"),
    ]


def _record(home: Path, dependencies: Mapping[str, str]) -> None:
    """Write pi's install record with ``dependencies``."""
    record = home / ".pi" / "agent" / "npm" / "package.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"dependencies": dict(dependencies)}))


def _extension(home: Path) -> Path:
    """Create the pi-subagents extension directory and return it."""
    root = home / ".pi" / "agent" / "npm" / "node_modules" / "pi-subagents"
    (root / "src" / "runs" / "background").mkdir(parents=True)
    return root


def _aliases_file(root: Path) -> Path:
    """Return the aliases path inside the extension rooted at ``root``."""
    return root / "src" / "runs" / "background" / "runner-aliases.ts"


def test_it_installs_a_pinned_package(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A version pin becomes pi's ``npm:<name>@<version>`` spec."""
    _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"pi": {"pi-memory": "0.4.2"}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "pi-memory"}])) == 0
    assert runner.calls[1] == (
        str(tmp_path / "store" / "pi"),
        "install",
        "npm:pi-memory@0.4.2",
        "--no-approve",
    )


def test_a_git_pin_uses_pis_git_source_form(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """pi rejects ``git+<url>``, so the lockfile's prefix is stripped."""
    _home(monkeypatch, tmp_path)
    _lockfile(
        monkeypatch,
        tmp_path,
        {"pi": {"pi-x": {"source": "git+https://example/x", "rev": "abc"}}},
    )
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "pi-x"}])) == 0
    assert runner.calls[1][2] == "git:https://example/x#abc"


def test_a_recorded_revision_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A revision pin converges on the revision appearing in the record."""
    home = _home(monkeypatch, tmp_path)
    _record(home, {"pi-x": "0.1.0+abc"})
    _lockfile(
        monkeypatch,
        tmp_path,
        {"pi": {"pi-x": {"source": "git+https://example/x", "rev": "abc"}}},
    )
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "pi-x"}])) == 0
    assert runner.calls[1:] == []


def test_a_recorded_version_at_the_pin_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A released version converges on string equality with the pin."""
    home = _home(monkeypatch, tmp_path)
    _record(home, {"pi-memory": "0.4.2"})
    _lockfile(monkeypatch, tmp_path, {"pi": {"pi-memory": "0.4.2"}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "pi-memory"}])) == 0
    assert runner.calls[1:] == []


def test_a_drifted_version_is_reinstalled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A record below the pin installs the pinned version."""
    home = _home(monkeypatch, tmp_path)
    _record(home, {"pi-memory": "0.4.0"})
    _lockfile(monkeypatch, tmp_path, {"pi": {"pi-memory": "0.4.2"}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "pi-memory"}])) == 0
    assert runner.calls[1][2] == "npm:pi-memory@0.4.2"


def test_an_unwanted_package_is_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Removal is zap-style: anything undeclared goes."""
    home = _home(monkeypatch, tmp_path)
    _record(home, {"stale": "1.0.0"})
    _lockfile(monkeypatch, tmp_path, {"pi": {}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [])) == 0
    assert runner.calls[1][1:] == ("remove", "npm:stale")


def test_a_settings_spec_is_not_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A scoped spec keeps its leading ``@`` and loses only its version suffix.

    WHY it still reinstalls: only the install record carries versions, so a
    settings-only package has no comparable version and is installed again.
    """
    home = _home(monkeypatch, tmp_path)
    settings = home / ".pi" / "agent" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"packages": ["npm:@scope/pkg@1.2.3"]}))
    _lockfile(monkeypatch, tmp_path, {"pi": {"@scope/pkg": "1.2.3"}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [{"name": "@scope/pkg"}])) == 0
    assert [call[1] for call in runner.calls[1:]] == ["install"]
    assert runner.calls[1][2] == "npm:@scope/pkg@1.2.3"


def test_an_unrunnable_bun_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """pi spawns ``bun`` for every npm install, so it must be runnable."""
    _home(monkeypatch, tmp_path)
    runner = _runner(monkeypatch)
    version = (str(tmp_path / "store" / "bun"), "--version")
    runner.answers[version] = process.Completed(version, 1, "", "")

    assert _invoke(_argv(tmp_path, [])) == 1
    assert "is not runnable" in capsys.readouterr().err


def test_the_aliases_patch_replaces_the_old_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The old range goes, the widened fallback lands, and the header matches."""
    home = _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"pi": {}})
    _runner(monkeypatch)
    aliases = _aliases_file(_extension(home))
    lines = [f"line {number}\n" for number in range(1, 151)]
    lines[5] = _HEADER + "\n"
    lines[135] = f"  {_MARKER}\n"
    aliases.write_text("".join(lines))

    assert _invoke(_argv(tmp_path, [])) == 0
    text = aliases.read_text()
    assert pi._SUPPLEMENT_BLOCK in text
    assert "line 133\n" not in text
    assert "line 148\n" in text
    assert "Supplement any missing host peer" in text
    assert "Only Pi 0.85.0's" not in text


def test_the_aliases_patch_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The marker lives inside the replaced range, so a second run changes nothing."""
    home = _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"pi": {}})
    _runner(monkeypatch)
    aliases = _aliases_file(_extension(home))
    lines = [f"line {number}\n" for number in range(1, 151)]
    lines[135] = f"  {_MARKER}\n"
    aliases.write_text("".join(lines))

    assert _invoke(_argv(tmp_path, [])) == 0
    once = aliases.read_text()
    assert _invoke(_argv(tmp_path, [])) == 0
    assert aliases.read_text() == once


def test_the_preload_patch_generalises_the_interceptor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Both the guard and the header move to the widened form."""
    home = _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"pi": {}})
    _runner(monkeypatch)
    preload = _extension(home) / "runner-server-preload.mjs"
    preload.write_text(
        "// Only loaded when the parent supplies Pi 0.85.0's missing server exports.\n"
        'if (specifier === "@earendil-works/pi-server" || '
        'specifier === "@earendil-works/pi-server/unix") {\n'
        "}\n"
    )

    assert _invoke(_argv(tmp_path, [])) == 0
    text = preload.read_text()
    assert text.startswith("// Intercept all supplemented host peer specifiers")
    assert "if (aliases[specifier]) {" in text
    assert "pi-server/unix" not in text


def test_a_missing_extension_is_not_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host that installs no pi-subagents has nothing to patch."""
    _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"pi": {}})
    _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, [])) == 0
    assert "patched" not in capsys.readouterr().out


def test_a_missing_argument_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The bun directory is the sixth argument and nothing else supplies it."""
    _home(monkeypatch, tmp_path)
    _runner(monkeypatch)

    assert _invoke(("install-pi-packages", "/nix/jq", _binary(tmp_path, "pi"))) == 1
    assert "usage: install-pi-packages" in capsys.readouterr().err


def test_a_malformed_desired_list_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-object desired entry fails cleanly instead of escaping as TypeError."""
    _home(monkeypatch, tmp_path)
    _lockfile(monkeypatch, tmp_path, {"pi": {}})
    runner = _runner(monkeypatch)

    assert _invoke(_argv(tmp_path, ["not-an-object"])) == 1
    assert runner.calls == [
        (str(tmp_path / "store" / "bun"), "--version"),
    ]
    assert "could not parse the desired pi package list" in capsys.readouterr().err
