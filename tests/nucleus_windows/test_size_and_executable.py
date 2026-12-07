"""Pin the size grammar and the executable resolver."""

import pytest

from nucleus_windows import executable, size

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1kB", 1_000),
        ("1MB", 1_000_000),
        ("1GB", 1_000_000_000),
        ("1TB", 1_000_000_000_000),
        ("1kiB", 1_024),
        ("1MiB", 1_048_576),
        ("1GiB", 1_073_741_824),
        ("1TiB", 1_099_511_627_776),
    ],
)
def test_each_suffix_multiplies_by_its_own_factor(text: str, expected: int) -> None:
    """Decimal prefixes are powers of ten and binary prefixes powers of two."""
    assert size.parse(text) == expected


def test_one_optional_space_is_allowed() -> None:
    """The grammar permits exactly one space, so both spellings agree."""
    assert size.parse("16 GB") == size.parse("16GB")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "GB",
        "16",
        "16GB ",
        " 16GB",
        "16  GB",
        "16gb",
        "16Kb",
        "16KIB",
        "-1GB",
        "1.5GB",
    ],
)
def test_the_grammar_is_case_sensitive_and_bounded(text: str) -> None:
    """A lower-case or misspelled suffix is rejected, never guessed at."""
    with pytest.raises(size.SizeError):
        size.parse(text)


def test_the_error_names_the_rejected_string() -> None:
    """A caller reading the failure learns which value was wrong."""
    with pytest.raises(size.SizeError, match="16XB"):
        size.parse("16XB")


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
    """The failure names the executable, as the PowerShell message did."""
    with pytest.raises(executable.ExecutableError, match="'sops'"):
        executable.resolve("sops", ("/nonexistent/sops.exe",))


def test_the_error_text_is_the_powershell_message_verbatim() -> None:
    """A caller matching on the original's text keeps matching after the port."""
    with pytest.raises(executable.ExecutableError) as raised:
        executable.resolve("sops", ("",))
    assert str(raised.value) == (
        "Unable to resolve managed executable path for 'sops'."
    )


def test_a_directory_candidate_counts_as_existing(tmp_path) -> None:
    """``Test-Path`` is true of a directory, so ``exists`` must agree."""
    directory = tmp_path / "tool"
    directory.mkdir()
    assert executable.resolve("tool", (str(directory),)) == str(directory)
