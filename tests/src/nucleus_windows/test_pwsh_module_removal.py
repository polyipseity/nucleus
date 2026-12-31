"""Pin the PowerShell module removal helpers against fixed messages and argv."""

import json
import shutil
import sys
from pathlib import Path

import pytest

from nucleus.core import process, stream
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
    monkeypatch.setattr(stream, "run", run)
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
    """A blank Documents folder joins the profile root."""
    monkeypatch.setattr(pwsh_module_removal, "_documents_folder", lambda: "")
    monkeypatch.setenv("HOME", "C:\\Users\\admin")
    assert (
        pwsh_module_removal.current_user_module_path("  ", "Core")
        == "C:\\Users\\admin\\Documents\\PowerShell\\Modules"
    )


def test_current_user_module_path_reads_userprofile_for_desktop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Desktop session's profile root is ``USERPROFILE``, not ``HOME``."""
    monkeypatch.setattr(pwsh_module_removal, "_documents_folder", lambda: "")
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
    monkeypatch.setattr(pwsh_module_removal, "_documents_folder", lambda: "")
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
    """``None`` asks the running account, whose answer is used as given."""
    monkeypatch.setattr(
        pwsh_module_removal,
        "_documents_folder",
        lambda: "C:\\Users\\admin\\Documents",
    )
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
    # WHY: the early return is what this test pins, so it names the platform
    # instead of inheriting the host's, which on Windows would take the other path.
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        stream, "run", lambda *_a, **_o: pytest.fail("nothing runs off Windows")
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
    # WHY: the early return is what this test pins, so it names the platform
    # instead of inheriting the host's, which on Windows would take the other path.
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        stream, "run", lambda *_a, **_o: pytest.fail("nothing runs off Windows")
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
        """Fail the probe with an error the read does not catch separately."""
        raise IsADirectoryError("Is a directory")

    monkeypatch.setattr(Path, "open", open_held)
    assert pwsh_module_removal.get_module_removal_diagnosis(tree, f"'{held}'") == (
        "the file could not be probed (Is a directory); "
        "no cause could be established on this host"
    )


def _lockfile(root: Path, section: object) -> Path:
    """Write a lockfile holding ``section`` under ``psgallery`` and return the root."""
    lockfile = root / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True, exist_ok=True)
    lockfile.write_text(json.dumps({"psgallery": section}), encoding="utf-8")
    return root


def _module_tree(root: Path, scope: str, version: str) -> str:
    """Create one module copy under ``scope`` and return its ``ModuleBase``."""
    base = root / scope / "Pester" / version
    base.mkdir(parents=True)
    return str(base)


def _children(
    monkeypatch: pytest.MonkeyPatch,
    per_user: str,
    *,
    listing: list[tuple[str, str]] | None = None,
    installed_listing: list[tuple[str, str]] | None = None,
    install_ok: bool = True,
) -> list[str]:
    """Answer every ``pwsh`` child, recording the scripts it was asked to run.

    ``installed_listing`` is what the listing after an install answers, and it
    defaults to the pin landing under ``per_user``, which is what a real install
    leaves behind.
    """
    scripts: list[str] = []
    before = list(listing or [])
    after = (
        list(installed_listing)
        if installed_listing is not None
        else [("6.2.0", f"{per_user}\\Pester\\6.2.0")]
    )
    listings = [before, after]

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Answer the listing, install, and unload programs the convergence sends."""
        script = argv[3]
        scripts.append(script)
        completed = _completed(0)
        if "Get-Module -ListAvailable" in script:
            copies = listings.pop(0) if len(listings) > 1 else listings[0]
            completed = _completed(0, "".join(f"{v}|{b}\n" for v, b in copies))
        elif "Install-Module" in script and not install_ok:
            completed = _completed(1)
        return process.Completed(
            argv=argv,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )

    monkeypatch.setattr(stream, "run", run)
    return scripts


def _pins() -> dict[str, str]:
    """Return the single-module fixture section, so one pin cannot hide behind another."""
    return {"Pester": "6.2.0"}


def test_invoke_powershell_module_setup_warns_when_the_lockfile_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A lockfile that is not there is a warning and no child."""
    scripts = _children(monkeypatch, str(tmp_path / "CurrentUserModules"))
    pwsh_module_removal.invoke_powershell_module_setup(repo_root=tmp_path)
    assert scripts == []
    assert capsys.readouterr().err == (
        f"Invoke-PowerShellModuleSetup: warning: lockfile.json not found at "
        f"{tmp_path / 'src' / 'lockfiles' / 'lockfile.json'}\n"
    )


def test_invoke_powershell_module_setup_returns_on_an_empty_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A section with no pins converges nothing and spawns nothing."""
    per_user = str(tmp_path / "CurrentUserModules")
    scripts = _children(monkeypatch, per_user)
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, {}), module_path=per_user
    )
    assert scripts == []


def test_invoke_powershell_module_setup_returns_without_a_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lockfile without ``psgallery`` holds no pins at all."""
    per_user = str(tmp_path / "CurrentUserModules")
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text(json.dumps({"uv": {}}), encoding="utf-8")
    scripts = _children(monkeypatch, per_user)
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=tmp_path, module_path=per_user
    )
    assert scripts == []


def test_invoke_powershell_module_setup_reports_a_pin_without_a_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pin with no version is skipped by name rather than installed."""
    per_user = str(tmp_path / "CurrentUserModules")
    scripts = _children(monkeypatch, per_user)
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, {"Pester": {"hash": "sha256-x"}}),
        module_path=per_user,
    )
    assert scripts == []
    assert capsys.readouterr().err == (
        "Invoke-PowerShellModuleSetup: warning: Pester has no pinned version, "
        "skipping\n"
    )


def test_invoke_powershell_module_setup_installs_a_pin_when_nothing_is_present(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An absent module is installed at the pin and verified under the per-user path."""
    per_user = str(tmp_path / "CurrentUserModules")
    scripts = _children(monkeypatch, per_user)
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    assert scripts[0].startswith("\nGet-Module -ListAvailable -Name 'Pester'")
    assert "-RequiredVersion '6.2.0'" in scripts[1]
    assert scripts[2].startswith("\nGet-Module -ListAvailable -Name 'Pester'")
    assert capsys.readouterr().out == (
        "Invoke-PowerShellModuleSetup: installing Pester version 6.2.0...\n"
        "Invoke-PowerShellModuleSetup: Pester 6.2.0 is installed at CurrentUser "
        "scope\n"
    )


def test_invoke_powershell_module_setup_reads_only_the_version_of_a_hash_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``{version, hash}`` pin installs by version; the hash is never passed on."""
    per_user = str(tmp_path / "CurrentUserModules")
    scripts = _children(monkeypatch, per_user)
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(
            tmp_path, {"Pester": {"hash": "sha256-x", "version": "6.2.0"}}
        ),
        module_path=per_user,
    )
    assert "-RequiredVersion '6.2.0'" in scripts[1]
    assert "sha256" not in scripts[1]


def test_invoke_powershell_module_setup_removes_a_copy_above_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy above the pin goes wherever its scope is, then the pin installs."""
    per_user = str(tmp_path / "CurrentUserModules")
    newer = _module_tree(tmp_path, "MachineModules", "7.0.0")
    _children(monkeypatch, per_user, listing=[("7.0.0", newer)])
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    assert not Path(newer).exists()


def test_invoke_powershell_module_setup_leaves_a_copy_below_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy below the pin outside the per-user path stays; the pin still installs."""
    per_user = str(tmp_path / "CurrentUserModules")
    lower = _module_tree(tmp_path, "MachineModules", "3.4.0")
    _children(monkeypatch, per_user, listing=[("3.4.0", lower)])
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    assert Path(lower).is_dir()


def test_invoke_powershell_module_setup_removes_a_stale_copy_under_the_per_user_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy below the pin under the per-user path is this module's own tree."""
    per_user = str(tmp_path / "CurrentUserModules")
    stale = _module_tree(tmp_path, "CurrentUserModules", "5.9.0")
    _children(monkeypatch, per_user, listing=[("5.9.0", stale)])
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    assert not Path(stale).exists()


def test_invoke_powershell_module_setup_grants_nothing_under_the_per_user_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tree this module owns needs no ownership or attribute change."""
    per_user = str(tmp_path / "CurrentUserModules")
    stale = _module_tree(tmp_path, "CurrentUserModules", "5.9.0")
    _children(monkeypatch, per_user, listing=[("5.9.0", stale)])
    monkeypatch.setattr(
        pwsh_module_removal,
        "enable_module_tree_removal",
        lambda *_a: pytest.fail("our own tree needs no grant"),
    )
    monkeypatch.setattr(
        pwsh_module_removal,
        "clear_module_tree_read_only_attribute",
        lambda *_a: pytest.fail("our own tree needs no attribute change"),
    )
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )


def test_invoke_powershell_module_setup_grants_before_clearing_an_image_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image-owned copy gets the grant, then the attribute clear, then the delete."""
    per_user = str(tmp_path / "CurrentUserModules")
    image = _module_tree(tmp_path, "MachineModules", "6.5.0")
    order: list[str] = []
    _children(monkeypatch, per_user, listing=[("6.5.0", image)])
    monkeypatch.setattr(
        pwsh_module_removal,
        "enable_module_tree_removal",
        lambda path, **kwargs: order.append(f"grant:{path}"),
    )
    monkeypatch.setattr(
        pwsh_module_removal,
        "clear_module_tree_read_only_attribute",
        lambda path, **kwargs: order.append(f"clear:{path}"),
    )
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    assert order == [f"grant:{Path(image)}", f"clear:{Path(image)}"]


def test_invoke_powershell_module_setup_skips_the_install_when_the_pin_is_converged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pin already under the per-user path is spared and needs no install."""
    per_user = str(tmp_path / "CurrentUserModules")
    pin = _module_tree(tmp_path, "CurrentUserModules", "6.2.0")
    scripts = _children(monkeypatch, per_user, listing=[("6.2.0", pin)])
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    assert len(scripts) == 1
    assert Path(pin).is_dir()
    assert capsys.readouterr().out == (
        "Invoke-PowerShellModuleSetup: Pester 6.2.0 already converged at "
        "CurrentUser scope - skipping install\n"
    )


def test_invoke_powershell_module_setup_removes_the_same_version_at_another_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy of the pin at a scope this module does not own outranks the pin."""
    per_user = str(tmp_path / "CurrentUserModules")
    elsewhere = _module_tree(tmp_path, "MachineModules", "6.2.0")
    _children(monkeypatch, per_user, listing=[("6.2.0", elsewhere)])
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    assert not Path(elsewhere).exists()


def test_invoke_powershell_module_setup_unloads_before_deleting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A loaded copy is unloaded first, since its files stay open."""
    per_user = str(tmp_path / "CurrentUserModules")
    newer = _module_tree(tmp_path, "MachineModules", "7.0.0")
    scripts = _children(monkeypatch, per_user, listing=[("7.0.0", newer)])
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )
    unloads = [script for script in scripts if "Remove-Module" in script]
    assert len(unloads) == 1
    assert "-Name 'Pester'" in unloads[0]


def test_invoke_powershell_module_setup_skips_a_copy_already_gone_from_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listed copy that is gone is the converged state, not a failure."""
    per_user = str(tmp_path / "CurrentUserModules")
    gone = str(tmp_path / "MachineModules" / "Pester" / "7.0.0")
    _children(monkeypatch, per_user, listing=[("7.0.0", gone)])
    pwsh_module_removal.invoke_powershell_module_setup(
        repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
    )


def test_invoke_powershell_module_setup_records_a_failed_removal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A refused delete is recorded with its evidence and raised once at the end."""
    per_user = str(tmp_path / "CurrentUserModules")
    stubborn = _module_tree(tmp_path, "MachineModules", "6.5.0")
    _children(monkeypatch, per_user, listing=[("6.5.0", stubborn)])

    def refuse(*_args: object, **_options: object) -> None:
        """Fail the delete the way a denied ``Remove-Item`` does."""
        raise PermissionError("Access is denied")

    monkeypatch.setattr(pwsh_module_removal.shutil, "rmtree", refuse)
    failure = (
        f"Pester 6.5.0 at {Path(stubborn)}: Access is denied. Evidence: no cause "
        "could be established on this host"
    )
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError) as raised:
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
        )
    assert str(raised.value) == (
        "Invoke-PowerShellModuleSetup: module convergence failures: 1, so this "
        "host is not fully converged. Every sweepable copy was still removed and "
        f"every reachable pin still installed. Failures:\r\n{failure}"
    )
    assert capsys.readouterr().err == (
        "Invoke-PowerShellModuleSetup: error: could not remove the Pester 6.5.0 "
        f"copy at {Path(stubborn)}: Access is denied. Evidence: no cause could be "
        "established on this host\n"
    )


def test_invoke_powershell_module_setup_records_a_failed_grant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed grant is recorded against the copy it was about."""
    per_user = str(tmp_path / "CurrentUserModules")
    image = _module_tree(tmp_path, "MachineModules", "6.5.0")
    _children(monkeypatch, per_user, listing=[("6.5.0", image)])

    def refuse(_path: Path, **_kwargs: object) -> None:
        """Fail the grant the way a denied take-ownership does."""
        raise pwsh_module_removal.PwshModuleRemovalError("could not take ownership")

    monkeypatch.setattr(pwsh_module_removal, "enable_module_tree_removal", refuse)
    with pytest.raises(
        pwsh_module_removal.PwshModuleRemovalError,
        match="module convergence failures: 1",
    ):
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
        )
    assert Path(image).is_dir()


def test_invoke_powershell_module_setup_keeps_sweeping_after_a_failed_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused copy does not stop the copies behind it in the listing."""
    per_user = str(tmp_path / "CurrentUserModules")
    real_rmtree = shutil.rmtree
    stubborn = _module_tree(tmp_path, "MachineModules", "6.5.0")
    removable = _module_tree(tmp_path, "MachineModules", "7.0.0")
    _children(
        monkeypatch,
        per_user,
        listing=[("7.0.0", removable), ("6.5.0", stubborn)],
    )

    def refuse(path: Path, **_options: object) -> None:
        """Fail only the stubborn copy, leaving the copy behind it reachable."""
        if str(path) == stubborn:
            raise PermissionError("Access is denied")
        real_rmtree(path)

    monkeypatch.setattr(pwsh_module_removal.shutil, "rmtree", refuse)
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError):
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
        )
    assert not Path(removable).exists()


def test_invoke_powershell_module_setup_installs_the_pin_after_a_failed_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pin is the point of the module, so one refused copy must not cost it."""
    per_user = str(tmp_path / "CurrentUserModules")
    stubborn = _module_tree(tmp_path, "MachineModules", "6.5.0")
    scripts = _children(monkeypatch, per_user, listing=[("6.5.0", stubborn)])

    def refuse(*_args: object, **_options: object) -> None:
        """Fail the delete the way a denied ``Remove-Item`` does."""
        raise PermissionError("Access is denied")

    monkeypatch.setattr(pwsh_module_removal.shutil, "rmtree", refuse)
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError):
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
        )
    assert any("-RequiredVersion '6.2.0'" in script for script in scripts)


def test_invoke_powershell_module_setup_raises_when_the_install_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed install ends the run."""
    per_user = str(tmp_path / "CurrentUserModules")
    _children(monkeypatch, per_user, install_ok=False)
    with pytest.raises(process.CommandFailed) as raised:
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
        )
    assert str(raised.value) == f"{process.executable('pwsh')} exited with status 1"


def test_invoke_powershell_module_setup_records_a_pin_that_did_not_land(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install that reports success without landing is a failure naming what was found."""
    per_user = str(tmp_path / "CurrentUserModules")
    found = str(tmp_path / "MachineModules" / "Pester" / "5.9.0")
    _children(monkeypatch, per_user, installed_listing=[("5.9.0", found)])
    failure = (
        f"Pester 6.2.0: not installed under {per_user} after the install; found: "
        f"5.9.0 at {found}"
    )
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError) as raised:
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
        )
    assert str(raised.value) == (
        "Invoke-PowerShellModuleSetup: module convergence failures: 1, so this "
        "host is not fully converged. Every sweepable copy was still removed and "
        f"every reachable pin still installed. Failures:\r\n{failure}"
    )


def test_invoke_powershell_module_setup_names_an_empty_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pin that did not land with nothing found says so instead of listing nothing."""
    per_user = str(tmp_path / "CurrentUserModules")
    _children(monkeypatch, per_user, installed_listing=[])
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError) as raised:
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path=per_user
        )
    assert "found: no copy of this module" in str(raised.value)


def test_invoke_powershell_module_setup_resolves_a_blank_per_user_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blank override resolves the running account's directory, as no argument did."""
    monkeypatch.setattr(pwsh_module_removal, "_documents_folder", lambda: "")
    monkeypatch.setenv("HOME", str(tmp_path / "profile"))
    _children(monkeypatch, "", installed_listing=[])
    with pytest.raises(pwsh_module_removal.PwshModuleRemovalError) as raised:
        pwsh_module_removal.invoke_powershell_module_setup(
            repo_root=_lockfile(tmp_path, _pins()), module_path="  "
        )
    assert "profile\\Documents\\PowerShell\\Modules" in str(raised.value)
