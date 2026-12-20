"""Pin the executable resolver."""

import pytest

from nucleus_windows import executable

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
