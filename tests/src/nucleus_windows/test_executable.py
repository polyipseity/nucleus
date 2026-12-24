"""Pin the executable resolver and the per-tool candidate lookups."""

from pathlib import Path

import pytest

from nucleus_windows import executable, tooling

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_first_existing_candidate_wins(tmp_path) -> None:
    """Order is the whole contract, so a later candidate never displaces one."""
    first = tmp_path / "first.exe"
    second = tmp_path / "second.exe"
    first.write_text("", encoding="utf-8")
    second.write_text("", encoding="utf-8")
    missing = tmp_path / "missing.exe"
    assert executable.resolve("tool", (str(missing), str(first), str(second))) == str(
        first
    )


def test_a_blank_candidate_is_skipped(tmp_path) -> None:
    """A caller may pass a conditional path without filtering it first."""
    real = tmp_path / "real.exe"
    real.write_text("", encoding="utf-8")
    assert executable.resolve("tool", ("", str(real))) == str(real)


def test_no_candidate_is_a_named_error() -> None:
    """The failure names the executable that could not be resolved."""
    with pytest.raises(executable.ExecutableError, match="'sops'"):
        executable.resolve("sops", ("/nonexistent/sops.exe",))


def test_the_error_text_names_the_executable() -> None:
    """A caller matching on the failure text sees the executable name."""
    with pytest.raises(executable.ExecutableError) as raised:
        executable.resolve("sops", ("",))
    assert str(raised.value) == (
        "Unable to resolve managed executable path for 'sops'."
    )


def test_a_directory_candidate_counts_as_existing(tmp_path) -> None:
    """A directory is an existing path, so the existence check counts it."""
    directory = tmp_path / "tool"
    directory.mkdir()
    assert executable.resolve("tool", (str(directory),)) == str(directory)


def _file(path: Path) -> str:
    """Write a stand-in file at ``path`` and return its string form."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return str(path)


def test_sops_prefers_the_winget_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The WinGet package that DSC installs leads the SOPS candidates."""
    local = tmp_path / "local"
    packaged = _file(
        local
        / "Microsoft"
        / "WinGet"
        / "Packages"
        / "SecretsOPerationS.SOPS_1.0"
        / "sops.exe"
    )
    path_copy = _file(tmp_path / "bin" / "sops.exe")
    monkeypatch.setattr(executable.shutil, "which", lambda _name: path_copy)
    assert executable.sops({"LOCALAPPDATA": str(local)}) == packaged


def test_sops_falls_back_to_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host with no WinGet package still resolves a SOPS copy on PATH."""
    local = tmp_path / "local"
    path_copy = _file(tmp_path / "bin" / "sops.exe")
    monkeypatch.setattr(
        executable.shutil,
        "which",
        lambda name: path_copy if name == "sops.exe" else None,
    )
    assert executable.sops({"LOCALAPPDATA": str(local)}) == path_copy


def test_sops_without_a_candidate_is_a_named_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No WinGet package and no PATH entry names the missing executable."""
    monkeypatch.setattr(executable.shutil, "which", lambda _name: None)
    with pytest.raises(executable.ExecutableError, match="'sops'"):
        executable.sops({"LOCALAPPDATA": str(tmp_path)})


def test_sops_without_local_app_data_is_a_hard_error() -> None:
    """The WinGet package lookup needs ``LOCALAPPDATA`` rather than guessing."""
    with pytest.raises(tooling.ToolingError, match="LOCALAPPDATA"):
        executable.sops({})


def test_gpg_follows_program_files_then_x86_then_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The GnuPG candidates keep ProgramFiles ahead of the 32-bit install."""
    program_files = _file(tmp_path / "pf" / "GnuPG" / "bin" / "gpg.exe")
    x86 = _file(tmp_path / "x86" / "GnuPG" / "bin" / "gpg.exe")
    path_copy = _file(tmp_path / "bin" / "gpg.exe")
    monkeypatch.setattr(executable.shutil, "which", lambda _name: path_copy)
    assert (
        executable.gpg(
            {
                "ProgramFiles": str(tmp_path / "pf"),
                "ProgramFiles(x86)": str(tmp_path / "x86"),
            }
        )
        == program_files
    )
    assert executable.gpg({"ProgramFiles(x86)": str(tmp_path / "x86")}) == x86
    assert executable.gpg({}) == path_copy


def test_gpg_without_a_candidate_is_a_named_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No install directory and no PATH entry names the missing gpg."""
    monkeypatch.setattr(executable.shutil, "which", lambda _name: None)
    with pytest.raises(executable.ExecutableError, match="'gpg'"):
        executable.gpg({})


def test_ssh_keygen_follows_system_git_then_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The OpenSSH candidates keep the inbox client ahead of Git's copy."""
    windows = tmp_path / "Windows"
    inbox = _file(windows / "System32" / "OpenSSH" / "ssh-keygen.exe")
    program_files = tmp_path / "pf"
    git = _file(program_files / "Git" / "usr" / "bin" / "ssh-keygen.exe")
    path_copy = _file(tmp_path / "bin" / "ssh-keygen.exe")
    monkeypatch.setattr(executable.shutil, "which", lambda _name: path_copy)
    assert (
        executable.ssh_keygen(
            {"SystemRoot": str(windows), "ProgramFiles": str(program_files)}
        )
        == inbox
    )
    assert (
        executable.ssh_keygen(
            {
                "SystemRoot": str(tmp_path / "empty"),
                "ProgramFiles": str(program_files),
            }
        )
        == git
    )
    assert (
        executable.ssh_keygen(
            {
                "SystemRoot": str(tmp_path / "empty"),
                "ProgramFiles": str(tmp_path / "empty"),
            }
        )
        == path_copy
    )


def test_ssh_keygen_requires_system_root_and_program_files(
    tmp_path: Path,
) -> None:
    """A missing directory variable is a hard error naming the variable."""
    with pytest.raises(executable.ExecutableError, match="SystemRoot"):
        executable.ssh_keygen({"ProgramFiles": str(tmp_path)})
    with pytest.raises(executable.ExecutableError, match="ProgramFiles"):
        executable.ssh_keygen({"SystemRoot": str(tmp_path)})


def test_ssh_keygen_without_a_candidate_is_a_named_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No install directory and no PATH entry names the missing ssh-keygen."""
    monkeypatch.setattr(executable.shutil, "which", lambda _name: None)
    with pytest.raises(executable.ExecutableError, match="'ssh-keygen'"):
        executable.ssh_keygen(
            {"SystemRoot": str(tmp_path), "ProgramFiles": str(tmp_path)}
        )


def test_prek_prefers_the_winget_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A prek bundled by the WinGet package leads the PATH entries."""
    local = tmp_path / "local"
    bundled = _file(
        local / "Microsoft" / "WinGet" / "Packages" / "j178.Prek_1.0" / "prek.exe"
    )
    path_copy = _file(tmp_path / "bin" / "prek.exe")
    monkeypatch.setattr(executable.shutil, "which", lambda _name: path_copy)
    assert executable.prek({"LOCALAPPDATA": str(local)}) == bundled


def test_prek_falls_back_to_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a bundled package the PATH probe picks ``prek.exe`` first."""
    local = tmp_path / "local"
    prefixed = _file(tmp_path / "bin" / "prek.exe")
    bare = _file(tmp_path / "bin" / "prek")
    monkeypatch.setattr(
        executable.shutil,
        "which",
        lambda name: prefixed if name == "prek.exe" else bare,
    )
    assert executable.prek({"LOCALAPPDATA": str(local)}) == prefixed


def test_prek_without_a_candidate_answers_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """prek is optional, so no candidate resolves to an empty string."""
    monkeypatch.setattr(executable.shutil, "which", lambda _name: None)
    assert executable.prek({"LOCALAPPDATA": str(tmp_path)}) == ""


def test_prek_without_local_app_data_is_a_hard_error() -> None:
    """The WinGet package lookup still refuses an unset ``LOCALAPPDATA``."""
    with pytest.raises(tooling.ToolingError, match="LOCALAPPDATA"):
        executable.prek({})
