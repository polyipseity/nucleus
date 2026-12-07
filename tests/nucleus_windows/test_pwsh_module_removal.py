"""Pin the PowerShell module removal helpers against fixed messages and argv."""

import sys
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import pwsh_module_removal

"""Public API of this test module (empty)."""
__all__ = ()

"""An image-owned module tree, the copy the removal helpers are pointed at."""
_TREE = Path("C:/Program Files/WindowsPowerShell/Modules/Pester/3.4.0")


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _windows(
    monkeypatch: pytest.MonkeyPatch, results: list[process.Completed]
) -> list[tuple[str, ...]]:
    """Pretend to be Windows and record every child argv, answering ``results``."""
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record ``argv`` and answer the next canned result."""
        calls.append(argv)
        return results.pop(0)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(process, "run", run)
    return calls


def test_current_user_module_path_uses_the_core_leaf() -> None:
    """PowerShell 7 writes below ``PowerShell\\Modules``."""
    assert (
        pwsh_module_removal.current_user_module_path(
            "C:\\Users\\admin\\Documents", "Core"
        )
        == "C:\\Users\\admin\\Documents\\PowerShell\\Modules"
    )


def test_current_user_module_path_uses_the_desktop_leaf() -> None:
    """Windows PowerShell 5.1 writes below ``WindowsPowerShell\\Modules``."""
    assert (
        pwsh_module_removal.current_user_module_path(
            "C:\\Users\\admin\\Documents", "Desktop"
        )
        == "C:\\Users\\admin\\Documents\\WindowsPowerShell\\Modules"
    )


def test_current_user_module_path_falls_back_to_the_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A blank Documents folder joins the profile root, as PowerShellGet does."""
    monkeypatch.setenv("HOME", "C:\\Users\\admin")
    assert (
        pwsh_module_removal.current_user_module_path("  ", "Core")
        == "C:\\Users\\admin\\Documents\\PowerShell\\Modules"
    )


def test_current_user_module_path_reads_userprofile_for_desktop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Desktop session's profile root is ``USERPROFILE``, not ``HOME``."""
    monkeypatch.setenv("HOME", "C:\\ignored")
    monkeypatch.setenv("USERPROFILE", "C:\\Users\\admin")
    assert (
        pwsh_module_removal.current_user_module_path("", "Desktop")
        == "C:\\Users\\admin\\Documents\\WindowsPowerShell\\Modules"
    )


def test_current_user_module_path_errors_when_no_root_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither a Documents folder nor a profile root leaves the path unknown."""
    monkeypatch.delenv("HOME", raising=False)
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError) as raised:
        pwsh_module_removal.current_user_module_path("", "Core")
    assert str(raised.value) == (
        "Get-CurrentUserModulePath: neither the Documents folder nor the user "
        "profile root resolved, so the CurrentUser module path is unknown. "
        "PowerShellEdition='Core'"
    )


def test_current_user_module_path_resolves_the_running_documents_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``None`` asks the running account, which answers nothing off Windows."""
    monkeypatch.setenv("HOME", "C:\\Users\\admin")
    assert (
        pwsh_module_removal.current_user_module_path(None, "Core")
        == "C:\\Users\\admin\\Documents\\PowerShell\\Modules"
    )


def test_current_user_module_path_resolves_the_running_edition() -> None:
    """An unresolved edition selects the Core leaf, the apply's own session."""
    assert (
        pwsh_module_removal.current_user_module_path(
            "C:\\Users\\admin\\Documents", None
        )
        == "C:\\Users\\admin\\Documents\\PowerShell\\Modules"
    )


def test_enable_module_tree_removal_does_nothing_off_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ownership and ACLs are a Windows security model, so no tool is spawned."""
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing runs off Windows")
    )
    pwsh_module_removal.enable_module_tree_removal(_TREE)


def test_enable_module_tree_removal_takes_ownership_then_grants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The grant follows the take-ownership and covers the whole tree."""
    monkeypatch.setenv("USERDOMAIN", "DOMAIN")
    monkeypatch.setenv("USERNAME", "admin")
    calls = _windows(monkeypatch, [_completed(0), _completed(0)])
    pwsh_module_removal.enable_module_tree_removal(_TREE)
    assert calls == [
        ("takeown.exe", "/F", str(_TREE), "/A", "/R", "/D", "Y"),
        ("icacls.exe", str(_TREE), "/grant", "DOMAIN\\admin:(OI)(CI)F", "/T"),
    ]


def test_enable_module_tree_removal_reports_a_failed_take_ownership(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A nonzero take-ownership reports both streams and raises."""
    _windows(monkeypatch, [_completed(1, "denied", "\n")])
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError) as raised:
        pwsh_module_removal.enable_module_tree_removal(_TREE)
    assert str(raised.value) == f"could not take ownership of {_TREE} : denied\n"
    assert capsys.readouterr().err == (
        f"Invoke-PowerShellModuleSetup: error: could not take ownership of "
        f"{_TREE} : denied\n\n"
    )


def test_enable_module_tree_removal_reports_a_failed_grant(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A nonzero grant reports both streams and raises."""
    _windows(monkeypatch, [_completed(0), _completed(1, "", "refused")])
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError) as raised:
        pwsh_module_removal.enable_module_tree_removal(_TREE)
    assert str(raised.value) == f"could not grant delete access to {_TREE} : refused"
    assert capsys.readouterr().err == (
        f"Invoke-PowerShellModuleSetup: error: could not grant delete access to "
        f"{_TREE} : refused\n"
    )


def test_clear_module_tree_read_only_attribute_spawns_attrib(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The clear covers the files inside the tree."""
    calls = _windows(monkeypatch, [_completed(0)])
    pwsh_module_removal.clear_module_tree_read_only_attribute(_TREE)
    assert calls == [("attrib.exe", "-R", str(_TREE), "/S", "/D")]


def test_clear_module_tree_read_only_attribute_warns_without_raising(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A nonzero exit is a warning: the delete may still succeed."""
    _windows(monkeypatch, [_completed(1, "in use")])
    pwsh_module_removal.clear_module_tree_read_only_attribute(_TREE)
    assert capsys.readouterr().err == (
        f"Invoke-PowerShellModuleSetup: warning: could not clear the read-only "
        f"attribute on {_TREE} : in use\n"
    )


def test_clear_module_tree_read_only_attribute_does_nothing_off_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The read-only attribute is a Windows file attribute."""
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing runs off Windows")
    )
    pwsh_module_removal.clear_module_tree_read_only_attribute(_TREE)


def test_get_module_removal_diagnosis_reports_a_missing_directory(
    tmp_path: Path,
) -> None:
    """A directory that is already gone stopped the delete mid-tree."""
    assert pwsh_module_removal.get_module_removal_diagnosis(
        tmp_path / "Pester", ""
    ) == (
        "the directory is already gone, so the delete stopped part way through "
        "the tree; no cause could be established on this host"
    )


def test_get_module_removal_diagnosis_reports_a_read_only_directory(
    tmp_path: Path,
) -> None:
    """A surviving read-only attribute is a cause the probe proved."""
    tree = tmp_path / "Pester"
    tree.mkdir()
    tree.chmod(0o555)
    assert pwsh_module_removal.get_module_removal_diagnosis(tree, "") == (
        "the directory still carries the read-only attribute (ReadOnly, Directory)"
    )


def test_get_module_removal_diagnosis_reports_unreadable_attributes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An attribute read that fails is reported rather than guessed."""
    tree = tmp_path / "Pester"
    tree.mkdir()

    def stat(*_args: object, **_options: object) -> object:
        """Fail the attribute read the way a denied ACL does."""
        raise OSError("Access is denied")

    monkeypatch.setattr(Path, "stat", stat)
    assert pwsh_module_removal.get_module_removal_diagnosis(tree, "") == (
        "the directory attributes could not be read (Access is denied); "
        "no cause could be established on this host"
    )


def test_get_module_removal_diagnosis_reports_a_held_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first single-quoted span names the file a sharing error holds."""
    tree = tmp_path / "Pester"
    tree.mkdir()
    held = tree / "Pester.psm1"
    held.write_text("", encoding="utf-8")

    def open_held(*_args: object, **_options: object) -> object:
        """Fail the write open the way an exclusive holder does."""
        raise OSError("sharing violation")

    monkeypatch.setattr(Path, "open", open_held)
    assert (
        pwsh_module_removal.get_module_removal_diagnosis(
            tree, f"Cannot remove item '{held}': Access to the path is denied."
        )
        == "another process holds an open handle on it"
    )


def test_get_module_removal_diagnosis_reports_a_free_file(tmp_path: Path) -> None:
    """A file that opens exclusively is held by nothing."""
    tree = tmp_path / "Pester"
    tree.mkdir()
    held = tree / "Pester.psm1"
    held.write_text("", encoding="utf-8")
    assert pwsh_module_removal.get_module_removal_diagnosis(tree, f"'{held}'") == (
        "nothing holds the file open exclusively; "
        "no cause could be established on this host"
    )


def test_get_module_removal_diagnosis_skips_a_deleted_file(tmp_path: Path) -> None:
    """A file the error named that is gone is never probed."""
    tree = tmp_path / "Pester"
    tree.mkdir()
    assert (
        pwsh_module_removal.get_module_removal_diagnosis(
            tree, f"Cannot remove '{tree / 'gone.psm1'}'"
        )
        == "no cause could be established on this host"
    )


def test_get_module_removal_diagnosis_reports_a_refused_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused write names both an ACL and a surviving attribute."""
    tree = tmp_path / "Pester"
    tree.mkdir()
    held = tree / "Pester.psm1"
    held.write_text("", encoding="utf-8")

    def open_held(*_args: object, **_options: object) -> object:
        """Fail the write open the way an ACL or attribute does."""
        raise PermissionError("Access is denied")

    monkeypatch.setattr(Path, "open", open_held)
    assert pwsh_module_removal.get_module_removal_diagnosis(tree, f"'{held}'") == (
        "write access to the file was refused, which may come from an ACL or a "
        "surviving read-only attribute"
    )


def test_get_module_removal_diagnosis_reports_an_unprobeable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory where the error named a file is reported as unreadable."""
    tree = tmp_path / "Pester"
    tree.mkdir()
    held = tree / "Pester.psm1"
    held.write_text("", encoding="utf-8")

    def open_held(*_args: object, **_options: object) -> object:
        """Fail the probe with an error the original did not catch separately."""
        raise IsADirectoryError("Is a directory")

    monkeypatch.setattr(Path, "open", open_held)
    assert pwsh_module_removal.get_module_removal_diagnosis(tree, f"'{held}'") == (
        "the file could not be probed (Is a directory); "
        "no cause could be established on this host"
    )
