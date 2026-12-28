"""Behaviour of the ``nucleus_packages`` dispatch table."""

from collections.abc import Sequence
from pathlib import Path
from types import MappingProxyType

import pytest

from nucleus import Invocation
from nucleus.core import process, stream, sudo
from nucleus.core.cli import Parsed, render_help
from nucleus_packages import _VERBS, COMMAND_SPEC, console, main

"""Public API of this test module (empty)."""
__all__ = ()

"""The ten verbs the ten retired shell files carried."""
_VERBS_EXPECTED = {
    "init-rustup",
    "install-bun-packages",
    "install-cargo-binstall-packages",
    "install-pi-packages",
    "install-pwsh-module",
    "install-uv-tools",
    "install-vagrant-plugins",
    "sync-rv",
    "update-nix-index",
    "verify-archiving-stack",
}

"""The usage block the shared renderer prints."""
_USAGE = render_help(COMMAND_SPEC)


def _invoke(argv: Sequence[str]) -> int:
    """Run ``main`` with ``argv`` as a top-level ``nucleus packages`` invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


def test_the_table_names_every_retired_verb() -> None:
    """Nix names these ten tokens by store path, so a rename must be deliberate."""
    assert set(_VERBS) == _VERBS_EXPECTED


def test_help_prints_only_the_usage_line(capsys: pytest.CaptureFixture[str]) -> None:
    """``-h`` and ``--help`` print the usage block on stdout and exit 0."""
    for flag in ("-h", "--help"):
        assert _invoke((flag,)) == 0
        captured = capsys.readouterr()
        assert captured.out == _USAGE
        assert captured.err == ""


def test_pre_command_help_is_rendered_by_the_real_packages_handler(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A help occurrence resolved before the command reaches packages dispatch."""
    invocation = Invocation("packages", (), frozenset(), {}, prefix=(("help", True),))
    assert main(invocation) == 0
    captured = capsys.readouterr()
    assert captured.out == _USAGE
    assert captured.err == ""


def test_an_unknown_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb must not converge nothing and report success."""
    assert _invoke(("install-bun-package",)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown command 'install-bun-package'" in captured.err
    assert "usage: nucleus packages" in captured.err


def test_a_bare_invocation_prints_help_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare invocation prints help and exits zero."""
    assert _invoke(()) == 0
    captured = capsys.readouterr()
    assert captured.out == _USAGE
    assert captured.err == ""


def test_the_arguments_after_the_verb_reach_it_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The parsed positional contract reaches the verb unchanged."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def verb(parsed: Parsed) -> int:
        """Record the parsed invocation and report success."""
        seen.append((parsed.command, dict(parsed.values)))
        return 7

    monkeypatch.setattr(
        "nucleus_packages._VERBS",
        MappingProxyType({"init-rustup": verb}),
    )

    assert (
        main(
            Invocation(
                "packages",
                ("init-rustup", "/nix/rustup", "/nix/jq"),
                frozenset(),
                {},
            )
        )
        == 7
    )
    assert seen == [(("init-rustup",), {"rustup": "/nix/rustup", "jq": "/nix/jq"})]


def test_install_pwsh_module_supplies_an_explicit_live_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The packages CLI installs a PowerShell module through a live runner."""
    pwsh = tmp_path / "pwsh"
    pwsh.write_text("", encoding="utf-8")
    pwsh.chmod(0o755)
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the child stream options and report success."""
        calls.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(stream, "run", fake_run)
    assert _invoke(("install-pwsh-module", str(pwsh), "Pester", "5.7.1")) == 0
    assert len(calls) == 1
    argv, options = calls[0]
    assert argv[:3] == (str(pwsh), "-NoProfile", "-Command")
    program = argv[3]
    assert f"$privilegeCommand = '{sudo.SUDO_PREFIX[0]}'" in program
    assert f"$privilegeArgument = '{sudo.SUDO_PREFIX[1]}'" in program
    assert "& $privilegeCommand $privilegeArgument" in program
    assert "__PRIVILEGE_COMMAND__" not in program
    assert "__PRIVILEGE_ARGUMENT__" not in program
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "install-pwsh-module"
    assert options["stage"] == "install-pwsh-module"
    report = options["report"]
    assert isinstance(report, stream.Report)
    assert report.shows("install-pwsh-module")
    assert report.log_path is None


def test_install_pwsh_module_rejects_the_removed_privilege_command_positional(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The central sudo prefix replaces the caller-supplied privilege positional."""
    pwsh = tmp_path / "pwsh"
    pwsh.write_text("", encoding="utf-8")
    pwsh.chmod(0o755)
    calls: list[object] = []
    monkeypatch.setattr(stream, "run", lambda *a, **k: calls.append(a))
    assert (
        _invoke(("install-pwsh-module", str(pwsh), "Pester", "5.7.1", "/usr/bin/sudo"))
        == 2
    )
    assert calls == []
    assert "install-pwsh-module" in capsys.readouterr().err


def test_a_reported_failure_becomes_the_exit_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``console.error`` writes its line once and its status reaches the caller."""

    def verb(_parsed: Parsed) -> int:
        """Report a failure the way every verb does."""
        console.error("boom", label="rustup", code=4)

    monkeypatch.setattr(
        "nucleus_packages._VERBS", MappingProxyType({"init-rustup": verb})
    )

    assert _invoke(("init-rustup", "/nix/rustup")) == 4
    assert capsys.readouterr().err.count("boom") == 1
