"""Behaviour of ``install-vagrant-plugins``: the registry file and its verification."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus_packages import main

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(argv: Sequence[str]) -> int:
    """Run the package dispatcher over ``argv`` as a top-level invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


"""The registry the repository declares, in Vagrant's ``plugins.json`` shape."""
_REGISTRY = json.dumps(
    {
        "version": "1",
        "installed": {"vagrant-libvirt": {"gem_version": "0.12.2"}},
    }
)

"""The listing Vagrant prints once the declared provider loaded."""
_LISTING = "vagrant-libvirt (0.12.2)\n"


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
    """Create an executable stand-in for the vagrant wrapper."""
    (root / "bin").mkdir(parents=True, exist_ok=True)
    path = root / "bin" / "vagrant"
    path.write_text("")
    path.chmod(0o755)
    return str(path)


def _listing(vagrant: str, output: str) -> dict[tuple[str, ...], process.Completed]:
    """Return the canned ``plugin list`` answer for ``vagrant``."""
    call = (vagrant, "plugin", "list")
    return {call: process.Completed(call, 0, output, "")}


def _call(vagrant: str, home: Path, registry: str = _REGISTRY) -> tuple[str, ...]:
    """Return the argv Nix builds for one convergence run."""
    return (
        "install-vagrant-plugins",
        vagrant,
        "/nix/jq",
        "/nix/gawk",
        "/nix/tr",
        str(home),
        registry,
    )


def test_it_writes_the_registry_and_confirms_the_provider_loaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The written file is the canonical byte-stable form of the declared registry."""
    vagrant = _binary(tmp_path)
    home = tmp_path / "vagrant"
    calls = _capture(monkeypatch, _listing(vagrant, _LISTING))

    assert _invoke(_call(vagrant, home)) == 0
    assert calls == [(vagrant, "plugin", "list")]
    written = (home / "plugins.json").read_text()
    assert written == (
        '{"installed":{"vagrant-libvirt":{"gem_version":"0.12.2"}},"version":"1"}\n'
    )
    assert "done" in capsys.readouterr().out


def test_a_provider_that_did_not_load_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider Vagrant cannot resolve fails here, not during ``vagrant up``."""
    vagrant = _binary(tmp_path)
    _capture(monkeypatch, _listing(vagrant, "vagrant-hostmanager (1.8.9)\n"))

    assert _invoke(_call(vagrant, tmp_path / "vagrant")) == 1
    captured = capsys.readouterr()
    assert "provider vagrant-libvirt 0.12.2 did not load" in captured.err
    assert "vagrant-hostmanager 1.8.9" in captured.err


def test_a_registry_without_providers_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty registry would overwrite the file with nothing to verify."""
    vagrant = _binary(tmp_path)
    _capture(monkeypatch)

    empty = json.dumps({"version": "1", "installed": {}})
    assert _invoke(_call(vagrant, tmp_path / "vagrant", empty)) == 1
    assert "declares no providers" in capsys.readouterr().err


def test_a_registry_file_with_an_unmanaged_provider_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider another tool installed must not be dropped by a plain overwrite."""
    vagrant = _binary(tmp_path)
    home = tmp_path / "vagrant"
    home.mkdir()
    (home / "plugins.json").write_text(
        json.dumps(
            {
                "version": "1",
                "installed": {
                    "vagrant-libvirt": {"gem_version": "0.12.2"},
                    "vagrant-hostmanager": {"gem_version": "1.8.9"},
                },
            }
        )
    )
    _capture(monkeypatch, _listing(vagrant, _LISTING))

    assert _invoke(_call(vagrant, home)) == 1
    captured = capsys.readouterr()
    assert "registers providers this repo does not manage" in captured.err
    assert "vagrant-hostmanager" in captured.err


def test_an_unexecutable_vagrant_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The verification needs a wrapper that runs, not just one that exists."""
    _capture(monkeypatch)

    assert _invoke(_call(str(tmp_path / "vagrant"), tmp_path / "home")) == 1
    assert "not executable" in capsys.readouterr().err


def test_a_missing_argument_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The sixth argument is the registry, and nothing else can supply it."""
    assert _invoke(("install-vagrant-plugins", "/bin/vagrant")) == 1
    assert "usage: install-vagrant-plugins" in capsys.readouterr().err
