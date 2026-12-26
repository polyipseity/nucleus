"""Behavioural tests for `nucleus_utils.symlinks`, the two activation verbs."""

import json
from pathlib import Path

import pytest

from nucleus.core.cli import render_help
from nucleus.core.symlinks import (
    ManageAction,
    ManagedPath,
    ManagedSymlinkError,
    SymlinkFlagError,
)
from nucleus_utils import symlinks
from nucleus_utils.spec import COMMAND_SPEC
from tests.src.nucleus_utils.support import invoke_utils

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
    assert invoke_utils(symlinks, ()) == 0
    assert capsys.readouterr().out == render_help(COMMAND_SPEC, command=("symlinks",))

    assert invoke_utils(symlinks, ("--help",)) == 0
    assert capsys.readouterr().out == render_help(COMMAND_SPEC, command=("symlinks",))


def test_unknown_verb_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb never converges nothing silently."""
    assert invoke_utils(symlinks, ("converge",)) == 2

    captured = capsys.readouterr()
    assert "unknown command 'converge'" in captured.err


def test_ensure_link_parents_creates_the_directories_it_is_given(
    tmp_path: Path,
) -> None:
    """The manifest directory and each link's parent directory are created."""
    manifest = tmp_path / "root" / "symlinks.json"
    link = tmp_path / "home" / "data"

    assert (
        invoke_utils(
            symlinks, ("ensure-link-parents", str(manifest), json.dumps([str(link)]))
        )
        == 0
    )

    assert manifest.parent.is_dir()
    assert link.parent.is_dir()


def test_ensure_link_parents_rejects_the_wrong_argument_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A caller that drops an argument gets usage, not a silent success."""
    assert invoke_utils(symlinks, ("ensure-link-parents", "/tmp/manifest")) == 2
    assert capsys.readouterr().err != ""


def test_a_malformed_json_argument_is_reported(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Malformed JSON is an error naming the verb that received it."""
    assert invoke_utils(symlinks, ("ensure-link-parents", "/tmp/m", "[oops")) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith("utils: error: ensure-link-parents: invalid JSON: ")


def test_write_method1_manifest_writes_where_the_arguments_say(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The path argument is the document's destination, not the JSON's."""
    target = tmp_path / "root" / "method1-symlink-manifest.txt"

    assert (
        invoke_utils(
            symlinks, ("write-method1-manifest", str(target), '["/a", "/b with space"]')
        )
        == 0
    )

    assert "/b with space" in target.read_text(encoding="utf-8")
    assert capsys.readouterr().err == ""


def test_write_method1_manifest_reports_a_relative_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal keeps the deployed label and the writer's own message."""
    target = tmp_path / "manifest.txt"

    assert (
        invoke_utils(
            symlinks, ("write-method1-manifest", str(target), '["relative/x"]')
        )
        == 1
    )

    assert capsys.readouterr().err == (
        "utils: error: manifest entry 'relative/x' is not an absolute path\n"
    )


@pytest.mark.parametrize("document", ['"/a"', "[1]"])
def test_a_document_that_is_not_an_array_of_strings_is_reported(
    document: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shape the verb cannot read is an error, never an empty run."""
    assert (
        invoke_utils(symlinks, ("ensure-link-parents", str(tmp_path / "m"), document))
        == 1
    )

    assert capsys.readouterr().err == (
        "utils: error: ensure-link-parents: expected a JSON array of path strings\n"
    )


def test_finalize_reads_the_links_and_writes_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The verb narrows both arguments before the core pass sees them."""
    seen: list[tuple[Path, tuple[str, ...], str]] = []

    def finalize(manifest: Path, links: tuple[str, ...], document: str) -> None:
        """Record the narrowed arguments."""
        seen.append((manifest, links, document))

    monkeypatch.setattr(symlinks, "finalize_managed_links", finalize)
    manifest = tmp_path / "symlinks.json"

    assert (
        invoke_utils(symlinks, ("finalize", str(manifest), '["/a","/b"]', '["/a"]'))
        == 0
    )

    assert seen == [(manifest, ("/a", "/b"), '["/a"]')]


def test_finalize_reports_a_refused_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed protect is an error line, not a silent success."""

    def finalize(_manifest: Path, _links: tuple[str, ...], _document: str) -> None:
        """Refuse the pass."""
        raise ManagedSymlinkError("expected managed symlink at /absent.")

    monkeypatch.setattr(symlinks, "finalize_managed_links", finalize)

    assert invoke_utils(symlinks, ("finalize", str(tmp_path / "m"), "[]", "[]")) == 1
    assert "expected managed symlink at /absent" in capsys.readouterr().err


def test_manage_parses_the_rows_and_dispatches_the_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The writable flag survives the JSON boundary."""
    seen: list[tuple[ManageAction, str, tuple[ManagedPath, ...]]] = []

    def manage(
        action: ManageAction, context: str, rows: tuple[ManagedPath, ...]
    ) -> None:
        """Record the parsed action and rows."""
        seen.append((action, context, rows))

    monkeypatch.setattr(symlinks, "manage_paths", manage)

    assert (
        invoke_utils(
            symlinks,
            (
                "manage",
                "protect",
                "home.nix",
                '[{"path":"/a","writable":true},{"path":"/b"}]',
            ),
        )
        == 0
    )

    assert seen == [
        (
            ManageAction.PROTECT,
            "home.nix",
            (ManagedPath("/a", True), ManagedPath("/b")),
        )
    ]


def test_manage_rejects_an_unknown_action(capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown action never falls through to a write."""
    assert invoke_utils(symlinks, ("manage", "bogus", "ctx", "[]")) == 2

    assert "must be one of: protect, unprotect, verify" in capsys.readouterr().err


@pytest.mark.parametrize(
    "document",
    ['[{"path":1}]', '[{"path":"/a","writable":"yes"}]', '["/a"]', '{"path":"/a"}'],
)
def test_manage_rejects_a_row_shape_it_cannot_read(
    document: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A row without a string path and a boolean writable is an error."""
    assert invoke_utils(symlinks, ("manage", "protect", "ctx", document)) == 1

    assert capsys.readouterr().err.startswith("utils: error: manage:")


def test_provision_clears_the_declared_and_the_published_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The previous manifest still names links this generation dropped."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks, "unprotect_links", lambda links: seen.append(links))
    manifest = tmp_path / "symlinks.json"
    manifest.write_text('["/published"]', encoding="utf-8")

    assert invoke_utils(symlinks, ("provision", str(manifest), '["/declared"]')) == 0

    assert seen == [("/declared", "/published")]


def test_provision_reports_a_manifest_it_cannot_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed manifest is an error naming the file, not an empty pass."""
    manifest = tmp_path / "symlinks.json"
    manifest.write_text("[oops", encoding="utf-8")

    assert invoke_utils(symlinks, ("provision", str(manifest))) == 1

    assert capsys.readouterr().err.startswith(
        f"utils: error: {manifest}: invalid JSON: "
    )


def test_seed_writable_reads_the_host_argument(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The explicit host wins over the environment."""
    seen: list[tuple[Path, str, str]] = []
    monkeypatch.setenv("NUCLEUS_HOST", "NixOS")
    monkeypatch.setattr(
        symlinks,
        "seed_writable_symlink",
        lambda target, relative, host: seen.append((target, relative, host)),
    )
    target = tmp_path / "target"

    assert (
        invoke_utils(symlinks, ("seed-writable", str(target), "src/x", "MacBook")) == 0
    )
    assert seen == [(target, "src/x", "MacBook")]


def test_seed_writable_falls_back_to_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An omitted host argument reads NUCLEUS_HOST."""
    seen: list[tuple[Path, str, str]] = []
    monkeypatch.setenv("NUCLEUS_HOST", "NixOS")
    monkeypatch.setattr(
        symlinks,
        "seed_writable_symlink",
        lambda target, relative, host: seen.append((target, relative, host)),
    )

    assert invoke_utils(symlinks, ("seed-writable", str(tmp_path / "t"), "src/x")) == 0
    assert seen == [(tmp_path / "t", "src/x", "NixOS")]


def test_protect_reports_a_refused_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused flag change exits non-zero, so the activation aborts."""
    monkeypatch.setattr(
        symlinks,
        "protect_symlink",
        lambda _context, _path: (_ for _ in ()).throw(
            SymlinkFlagError("ctx: could not protect symlink /link with uchg")
        ),
    )

    assert invoke_utils(symlinks, ("protect", "ctx", str(tmp_path / "link"))) == 1


def test_ensure_dispatches_the_context_the_source_and_the_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The verb forwards all three arguments in the order it documents."""
    seen: list[tuple[str, Path, Path]] = []
    monkeypatch.setattr(
        symlinks,
        "ensure_symlink",
        lambda context, source, link: seen.append((context, source, link)),
    )
    source = tmp_path / "source"
    link = tmp_path / "link"

    assert invoke_utils(symlinks, ("ensure", "VS Code", str(source), str(link))) == 0
    assert seen == [("VS Code", source, link)]


def test_ensure_reports_a_link_it_will_not_clobber(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real file at the link exits non-zero, so the activation aborts."""
    monkeypatch.setattr(
        symlinks,
        "ensure_symlink",
        lambda _context, _source, link: (_ for _ in ()).throw(
            ManagedSymlinkError(f"{link} exists and is not a symlink")
        ),
    )

    assert invoke_utils(symlinks, ("ensure", "ctx", str(tmp_path / "s"), "/link")) == 1


def test_each_verb_rejects_the_wrong_argument_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A caller that drops an argument gets usage, not a silent success."""
    for args in (
        ("ensure", "ctx", "one"),
        ("finalize", "one"),
        ("manage", "protect", "ctx"),
        ("protect", "ctx"),
        ("unprotect", "ctx"),
        ("provision", "a", "b", "c"),
        ("seed-writable", "only-one"),
    ):
        assert invoke_utils(symlinks, args) == 2
        assert capsys.readouterr().err != ""
