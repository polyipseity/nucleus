"""Behaviour of the ``nucleus_packages`` dispatch table."""

from collections.abc import Sequence
from types import MappingProxyType

import pytest

from nucleus import Invocation
from nucleus_packages import _VERBS, console, main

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

"""The usage line in the verbs' declared order."""
_USAGE = (
    "usage: nucleus packages [-h|--help] {"
    "init-rustup|install-bun-packages|install-cargo-binstall-packages|"
    "install-pi-packages|install-pwsh-module|install-uv-tools|"
    "install-vagrant-plugins|sync-rv|update-nix-index|verify-archiving-stack}"
)


def _invoke(argv: Sequence[str]) -> int:
    """Run ``main`` with ``argv`` as a top-level ``nucleus packages`` invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


def test_the_table_names_every_retired_verb() -> None:
    """Nix names these ten tokens by store path, so a rename must be deliberate."""
    assert set(_VERBS) == _VERBS_EXPECTED


def test_help_prints_only_the_usage_line(capsys: pytest.CaptureFixture[str]) -> None:
    """``-h`` and ``--help`` print the usage line on stdout and exit 0."""
    for flag in ("-h", "--help"):
        assert _invoke((flag,)) == 0
        captured = capsys.readouterr()
        assert captured.out == _USAGE + "\n"
        assert captured.err == ""


def test_an_unknown_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb must not converge nothing and report success."""
    assert _invoke(("install-bun-package",)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert _USAGE in captured.err


def test_a_missing_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """The wrapper always passes a verb; a bare call is still a caller mistake."""
    assert _invoke(()) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert _USAGE in captured.err


def test_the_arguments_after_the_verb_reach_it_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The positional contract belongs to the verb, so the table forwards it whole."""
    seen: list[tuple[str, ...]] = []

    def verb(argv: Sequence[str]) -> int:
        """Record the arguments and report success."""
        seen.append(tuple(argv))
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
    assert seen == [("/nix/rustup", "/nix/jq")]


def test_a_reported_failure_becomes_the_exit_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``console.error`` writes its line once and its status reaches the caller."""

    def verb(_argv: Sequence[str]) -> int:
        """Report a failure the way every verb does."""
        console.error("boom", label="rustup", code=4)

    monkeypatch.setattr(
        "nucleus_packages._VERBS", MappingProxyType({"init-rustup": verb})
    )

    assert _invoke(("init-rustup",)) == 4
    assert capsys.readouterr().err.count("boom") == 1
