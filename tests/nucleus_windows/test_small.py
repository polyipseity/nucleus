"""Pin the symlink delete-protection ACL pair ported into :mod:`nucleus_windows.small`."""

import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import small

"""Public API of this test module (empty)."""
__all__ = ()

"""The link every ACL call in this module is about."""
_LINK = Path("C:/nucleus/user/link")


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _icacls(
    monkeypatch: pytest.MonkeyPatch, *, ok: bool = True
) -> list[tuple[str, ...]]:
    """Answer every ``icacls`` call and record the argv of each."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("USERDOMAIN", "DOMAIN")
    monkeypatch.setenv("USERNAME", "tester")
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command and answer success or a refusal."""
        calls.append(tuple(argv))
        return _completed(0) if ok else _completed(5, "denied")

    monkeypatch.setattr(process, "run", run)
    return calls


def test_set_denies_delete_on_the_link_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """The deny entry carries ``/L``, so it applies to the link and not its target."""
    calls = _icacls(monkeypatch)
    small.set_delete_protection("vscode-config", _LINK)
    assert calls == [("icacls.exe", str(_LINK), "/L", "/deny", "DOMAIN\\tester:(D)")]


def test_remove_clears_the_deny_on_the_link_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The inverse names the bare principal, as ``/remove:d`` takes it."""
    calls = _icacls(monkeypatch)
    small.remove_delete_protection("vscode-config", _LINK)
    assert calls == [("icacls.exe", str(_LINK), "/L", "/remove:d", "DOMAIN\\tester")]


def test_an_unset_domain_leaves_the_leading_backslash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The original interpolated both variables, so an absent domain is not dropped."""
    calls = _icacls(monkeypatch)
    monkeypatch.delenv("USERDOMAIN")
    small.set_delete_protection("vscode-config", _LINK)
    assert calls == [("icacls.exe", str(_LINK), "/L", "/deny", "\\tester:(D)")]


def test_a_refused_apply_reports_and_raises(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A link that would stay unprotected ends the run under its own label."""
    _icacls(monkeypatch, ok=False)
    expected = f"could not apply delete-protection ACL to {_LINK} : denied"
    with pytest.raises(small.SymlinkDeleteProtectionError) as raised:
        small.set_delete_protection("vscode-config", _LINK)
    assert str(raised.value) == expected
    assert capsys.readouterr().err == f"vscode-config: error: {expected}\n"


def test_a_refused_clear_reports_and_raises(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A link that stays protected cannot be replaced, so the update stops here."""
    _icacls(monkeypatch, ok=False)
    expected = (
        f"could not clear delete-protection ACL from {_LINK} before update : denied"
    )
    with pytest.raises(small.SymlinkDeleteProtectionError) as raised:
        small.remove_delete_protection("vscode-config", _LINK)
    assert str(raised.value) == expected
    assert capsys.readouterr().err == f"vscode-config: error: {expected}\n"


@pytest.mark.parametrize(
    ("apply_acl", "action"),
    [
        (small.set_delete_protection, "Apply symlink delete-protection ACL"),
        (small.remove_delete_protection, "Remove symlink delete-protection ACL"),
    ],
)
def test_a_dry_run_reports_and_touches_no_acl(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    apply_acl,
    action: str,
) -> None:
    """The gate reports the operation and spawns nothing, as ``-WhatIf`` did."""
    calls = _icacls(monkeypatch)
    apply_acl("vscode-config", _LINK, dry_run=True)
    assert calls == []
    assert capsys.readouterr().out == (
        f'What if: Performing the operation "{action}" on target "{_LINK}".\n'
    )


@pytest.mark.parametrize(
    "apply_acl",
    [small.set_delete_protection, small.remove_delete_protection],
)
def test_a_host_without_that_security_model_performs_nothing(
    monkeypatch: pytest.MonkeyPatch, apply_acl
) -> None:
    """Only Windows carries a link's own security descriptor, so elsewhere is a no-op."""
    calls = _icacls(monkeypatch)
    monkeypatch.setattr(sys, "platform", "linux")
    apply_acl("vscode-config", _LINK)
    assert calls == []
