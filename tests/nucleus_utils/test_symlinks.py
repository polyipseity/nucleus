"""Behavioural tests for `nucleus_utils.symlinks`, the two activation verbs."""

from pathlib import Path

import pytest

from nucleus_utils import symlinks, usage

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable colour so a line is asserted as text rather than as escapes."""
    monkeypatch.setenv("NO_COLOR", "1")


def test_bare_and_help_invocations_print_the_verb_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A first run is discoverable and harmless."""
    assert symlinks.run(()) == 0
    assert capsys.readouterr().out == usage.SYMLINKS

    assert symlinks.run(("--help",)) == 0
    assert capsys.readouterr().out == usage.SYMLINKS


def test_unknown_verb_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb never converges nothing silently."""
    assert symlinks.run(("converge",)) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("utils: error: unknown verb: converge")


def test_ensure_link_parents_creates_the_directories_it_is_given(
    tmp_path: Path,
) -> None:
    """The manifest directory and each link's parent directory are created."""
    manifest = tmp_path / "root" / "symlinks.json"
    link = tmp_path / "home" / "data"

    assert symlinks.run(("ensure-link-parents", str(manifest), f'["{link}"]')) == 0

    assert manifest.parent.is_dir()
    assert link.parent.is_dir()


def test_ensure_link_parents_rejects_the_wrong_argument_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A caller that drops an argument gets usage, not a silent success."""
    assert symlinks.run(("ensure-link-parents", "/tmp/manifest")) == 1
    assert capsys.readouterr().err == usage.SYMLINKS


def test_a_malformed_json_argument_is_reported(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Malformed JSON is an error naming the verb that received it."""
    assert symlinks.run(("ensure-link-parents", "/tmp/m", "[oops")) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("utils: error: ensure-link-parents: invalid JSON: ")


def test_write_method1_manifest_writes_where_the_arguments_say(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The path argument is the document's destination, not the JSON's."""
    target = tmp_path / "root" / "method1-symlink-manifest.txt"

    assert (
        symlinks.run(("write-method1-manifest", str(target), '["/a", "/b with space"]'))
        == 0
    )

    assert "/b with space" in target.read_text(encoding="utf-8")
    assert capsys.readouterr().err == ""


def test_write_method1_manifest_reports_a_relative_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal keeps the deployed label and the writer's own message."""
    target = tmp_path / "manifest.txt"

    assert symlinks.run(("write-method1-manifest", str(target), '["relative/x"]')) == 1

    assert capsys.readouterr().err == (
        "method1-manifest: error: manifest entry 'relative/x' is not an absolute path\n"
    )


@pytest.mark.parametrize("document", ['"/a"', "[1]"])
def test_a_document_that_is_not_an_array_of_strings_is_reported(
    document: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shape the verb cannot read is an error, never an empty run."""
    assert symlinks.run(("ensure-link-parents", str(tmp_path / "m"), document)) == 1

    assert capsys.readouterr().err == (
        "utils: error: ensure-link-parents: expected a JSON array of path strings\n"
    )
