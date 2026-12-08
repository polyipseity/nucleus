"""Git and SSH config: the identity payload, the SSH splice, and the backups."""

from pathlib import Path

import pytest

from nucleus_windows import git_ssh_config

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def test_a_complete_payload_yields_the_identity():
    """Name, email, and signing key are all required."""
    text = "name=A\nemail=a@b\nsigningKey=KEY\n"
    assert git_ssh_config.identity(text) == git_ssh_config.Identity("A", "a@b", "KEY")


def test_an_incomplete_payload_yields_nothing():
    """A payload missing the signing key still applies the baseline, so it is None."""
    assert git_ssh_config.identity("name=A\nemail=a@b\n") is None


def test_a_payload_ignores_comments_and_blank_lines():
    """A comment or a blank line is not a key."""
    text = "# why\n\nname=A\nemail=a@b\nsigningKey=K\n"
    assert git_ssh_config.identity(text) == git_ssh_config.Identity("A", "a@b", "K")


def test_an_empty_value_is_incomplete():
    """A present but blank key is not a value."""
    assert git_ssh_config.identity("name =\nemail=a@b\nsigningKey=K\n") is None


def test_the_block_is_appended_with_one_separator():
    """An absent section is added after the user's config."""
    updated = git_ssh_config.converge_ssh_block(["Host other"], "u", enabled=True)
    assert updated == (*("Host other", ""), *git_ssh_config.managed_block("u"))


def test_an_existing_block_is_replaced_not_duplicated():
    """The managed section is swapped in place, keeping the hosts around it."""
    lines = ["Host before", "", "Host github.com", "  HostName old", "", "Host after"]
    updated = git_ssh_config.converge_ssh_block(lines, "u", enabled=True)
    assert updated == (
        "Host before",
        "",
        *git_ssh_config.managed_block("u"),
        "",
        "Host after",
    )


def test_a_blank_line_before_the_next_host_belongs_to_the_separator():
    """The trailing blank is not part of the section, so it is not duplicated."""
    lines = ["Host github.com", "  HostName old", "", "Host after"]
    updated = git_ssh_config.converge_ssh_block(lines, "u", enabled=True)
    assert updated.count("") == 1
    assert updated[-1] == "Host after"


def test_disable_removes_the_section_and_collapses_the_blank_run():
    """Removal leaves no double blank behind."""
    lines = ["Host before", "", "Host github.com", "  HostName x", "", "Host after"]
    updated = git_ssh_config.converge_ssh_block(lines, "u", enabled=False)
    assert updated == ("Host before", "", "Host after")


def test_disable_without_the_section_changes_nothing():
    """A config this step never touched is left byte-identical."""
    lines = ["Host other", "  HostName o"]
    assert git_ssh_config.converge_ssh_block(lines, "u", enabled=False) == tuple(lines)


def test_the_block_names_the_per_user_identity_file():
    """Each user's key file is named after that user."""
    assert "  IdentityFile ~/.ssh/ssh_personal_bob" in git_ssh_config.managed_block(
        "bob"
    )


def test_the_block_carries_every_required_directive():
    """The directives the warning checks are the ones actually written."""
    text = "\n".join(git_ssh_config.managed_block("u"))
    assert all(directive in text for directive in git_ssh_config._REQUIRED)


def test_a_regular_file_is_backed_up_once(tmp_path):
    """The first original wins, so a stale backup is never overwritten."""
    path = tmp_path / "config"
    path.write_text("original")
    assert git_ssh_config._back_up(path)
    path.write_text("later")
    assert git_ssh_config._back_up(path) is False
    assert Path(f"{path}.bak").read_text() == "original"


def test_a_symlink_is_not_backed_up(tmp_path):
    """A managed link is replaced, never preserved as an original."""
    source = tmp_path / "source"
    source.write_text("s")
    path = tmp_path / "config"
    path.symlink_to(source)
    assert git_ssh_config._back_up(path) is False


def test_restore_puts_the_backup_back(tmp_path):
    """The managed link is removed and the original restored."""
    path = tmp_path / "config"
    path.write_text("original")
    git_ssh_config._back_up(path)
    path.symlink_to(tmp_path / "elsewhere")
    assert git_ssh_config.restore(path)
    assert path.read_text() == "original"
    assert not path.is_symlink()


def test_restore_without_a_backup_removes_the_link(tmp_path):
    """A missing backup means the path was managed, so the link simply goes."""
    path = tmp_path / "config"
    path.symlink_to(tmp_path / "elsewhere")
    assert git_ssh_config.restore(path)
    assert not path.exists() and not path.is_symlink()


def test_a_blank_host_is_an_error(tmp_path):
    """A missing host would silently target the wrong config."""
    with pytest.raises(git_ssh_config.GitSshError, match="NUCLEUS_HOST"):
        git_ssh_config.converge(("u",), tmp_path, tmp_path, "  ", enabled=True)


def test_a_missing_user_profile_is_skipped(tmp_path):
    """A profile that does not exist is a warning, not a creation."""
    git_ssh_config.converge(("absent",), tmp_path, tmp_path, "Host", enabled=True)


def test_a_missing_system_source_is_an_error(tmp_path):
    """A silent skip would leave Git's system scope unmanaged."""
    with pytest.raises(git_ssh_config.GitSshError, match="source not found"):
        git_ssh_config.system_link(
            tmp_path / "cmd" / "git.exe", tmp_path, "Host", enabled=True
        )
