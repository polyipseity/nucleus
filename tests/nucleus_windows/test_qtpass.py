"""QtPass's settings and the registry types they become."""

import pytest

from nucleus_windows import qtpass

"""Public API of this module."""
__all__: tuple[str, ...] = ()


@pytest.fixture(name="repo")
def _repo(tmp_path):
    """Return a repo root carrying one user's QtPass overlay."""
    overlay = tmp_path / "src" / "users" / "someuser" / "qtpass"
    overlay.mkdir(parents=True)
    (overlay / "qtpass.json").write_text(
        '{"autoclip": true, "clipboard": 45, "gpgExecutable": "/stale/gpg", "profile": "p"}'
    )
    return tmp_path


def test_a_boolean_becomes_a_dword(repo):
    """A JSON boolean is written as an integer, as the original did."""
    values = {
        value.name: value
        for value in qtpass.settings("someuser", repo, gpg_executable=r"C:\gpg.exe")
    }
    assert values["autoclip"] == qtpass.RegistryValue("autoclip", 1, "dword")


def test_an_integer_becomes_a_dword_and_a_string_becomes_a_string(repo):
    """The Python type decides the registry type."""
    values = {
        value.name: value
        for value in qtpass.settings("someuser", repo, gpg_executable=r"C:\gpg.exe")
    }
    assert values["clipboard"].kind == "dword"
    assert values["profile"].kind == "string"


def test_the_gpg_executable_is_pinned_not_trusted(repo):
    """The overlay's stale path is overwritten by the resolved one."""
    values = {
        value.name: value
        for value in qtpass.settings(
            "someuser", repo, gpg_executable=r"C:\fresh\gpg.exe"
        )
    }
    assert values["gpgExecutable"].value == r"C:\fresh\gpg.exe"


def test_the_values_are_ordered_by_name(repo):
    """The order is stable, so a re-run writes the same sequence."""
    names = [
        value.name for value in qtpass.settings("someuser", repo, gpg_executable="g")
    ]
    assert names == sorted(names)


def test_an_unsupported_value_type_is_an_error(tmp_path):
    """A value the registry cannot carry is refused, never coerced."""
    overlay = tmp_path / "src" / "users" / "someuser" / "qtpass"
    overlay.mkdir(parents=True)
    (overlay / "qtpass.json").write_text('{"nested": {"a": 1}}')
    with pytest.raises(qtpass.QtPassError, match="unsupported type dict"):
        qtpass.settings("someuser", tmp_path, gpg_executable="g")


def test_enabled_writes_every_user(repo):
    """Each managed user gets one write with its own values."""
    written: list[tuple[str, tuple[str, ...]]] = []
    qtpass.converge(
        ({"name": "someuser", "homeDirectory": str(repo)},),
        repo,
        enabled=True,
        gpg_executable=lambda: "g",
        write=lambda user, values: written.append(
            (user, tuple(v.name for v in values))
        ),
    )
    assert written[0][0] == "someuser"
    assert "autoclip" in written[0][1]


def test_disable_removes_the_managed_names(repo):
    """The disable path removes exactly the names the overlay declares."""
    removed: list[tuple[str, tuple[str, ...]]] = []
    qtpass.converge(
        ({"name": "someuser", "homeDirectory": str(repo)},),
        repo,
        enabled=False,
        gpg_executable=lambda: "g",
        remove=lambda user, names: removed.append((user, tuple(names))),
    )
    assert "autoclip" in removed[0][1]


def test_a_user_record_without_a_name_is_an_error(repo):
    """A record that cannot name its user cannot locate a hive."""
    with pytest.raises(qtpass.QtPassError, match="carries no name"):
        qtpass.converge(
            ({"homeDirectory": str(repo)},),
            repo,
            enabled=True,
            gpg_executable=lambda: "g",
            write=lambda user, values: None,
        )


def test_enabled_requires_a_home_directory(repo):
    """A record that cannot name its home cannot locate a hive."""
    with pytest.raises(qtpass.QtPassError, match="carries no homeDirectory"):
        qtpass.converge(
            ({"name": "someuser"},),
            repo,
            enabled=True,
            gpg_executable=lambda: "g",
            write=lambda user, values: None,
        )


def test_the_write_program_unloads_the_hive_in_a_finally(repo):
    """A hive this step loaded is unloaded even when the write fails."""
    values = qtpass.settings("someuser", repo, gpg_executable="g")
    program = qtpass._write_script("someuser", values)
    assert "} finally {" in program
    assert "reg.exe unload" in program


def test_the_remove_program_removes_the_key_once_it_holds_nothing(repo):
    """An emptied key is removed rather than left behind."""
    program = qtpass._remove_script("someuser", ("autoclip",))
    assert "Remove-Item -LiteralPath $key -Force" in program
