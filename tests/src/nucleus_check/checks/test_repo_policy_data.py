"""Tests for step 13: the data-driven repository policy rules.

Each test builds a ``tmp_path`` tree and calls the rule or the scan it exercises,
so the repository's own files never decide a result. The end-to-end cases pin the
step's whole output on a clean fixture, in the step's rule order.

The dummy-key fixture is composed at run time: the live step scans this file too,
so a literal key here would be a finding against the policy's own test.
"""

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import stream
from nucleus.core.process import Completed
from nucleus.core.steps import Mode
from nucleus_check import instruction_byte_cap
from nucleus_check.checks import policy_paths, registered, repo_policy_data
from nucleus_check.policy import Tree, TreeError
from nucleus_utils import cli as symlinks_cli
from nucleus_utils import symlinks
from tests.src.nucleus_check.checks._steps import completed, make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""The dummy key fixtures, composed so this file is not its own finding."""
_KEY_PREFIX = "sk-"

"""One unregistered key: the prefix plus a body the registry never declares.

WHY the long body: a literal is key-shaped only with the body a real key carries,
so a short one is a documented shape rather than a key and is not a finding.
"""
_UNREGISTERED = _KEY_PREFIX + "nuc-" + "a" * 64

"""The repository root these tests read the live tree through."""
_REPO_ROOT = Path(__file__).resolve().parents[4]

"""The registry the release-age fixtures use."""
_RELEASE_AGES = "src/nucleus_check/release-ages.json"

"""The registry the upstream-workaround fixtures use."""
_UPSTREAM = ".agents/skills/nucleus-platform/references/upstream-workarounds.md"

"""The instruction file the agents fixtures fill."""
_INSTRUCTIONS = ".agents/instructions/policy.instructions.md"

"""A complete frontmatter block, which every agents fixture starts from."""
_FRONTMATTER = (
    '---\ndescription: "Use when testing."\nname: fixture-policy\napplyTo: "**"\n---\n'
)

"""The step's rule titles, in the order the rule table declares them."""
_RULE_ORDER = (
    "dummy key uniformity",
    "agents policy",
    "instruction byte cap",
    "embedded content enforcement",
    "PowerShell here-string enforcement",
    "method-1 symlink resolution",
    "release age uniformity",
    "upstream workaround staleness",
)


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _write(root: Path, name: str, text: str) -> None:
    """Write one text file under ``root``, creating its parent."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tree(root: Path) -> Tree:
    """Return the tree the rules read ``root`` through."""
    return Tree(root=root, environment={}, timeout=None)


def _stub_children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tracked: tuple[str, ...] = (),
) -> list[tuple[str, ...]]:
    """Answer git from the fixture, recording every argv.

    ``rev-parse`` reports the root as outside a work tree, which is the deny
    list's contract for a plain directory, so a walked list is not filtered.
    """
    calls: list[tuple[str, ...]] = []

    def fake_run(
        argv: Sequence[str],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and answer the child the step started."""
        recorded = tuple(argv)
        calls.append(recorded)
        if "ls-files" in recorded:
            return completed(stdout="".join(f"{path}\n" for path in tracked))
        if "rev-parse" in recorded:
            return completed(stdout="false\n")
        raise AssertionError(f"unexpected child: {recorded}")

    monkeypatch.setattr(stream, "run", fake_run)
    return calls


def _registry(root: Path, *values: str) -> None:
    """Write a dummy-key registry that declares exactly ``values``."""
    declared = ", ".join(
        f'"key{number}": {{"value": "{value}"}}' for number, value in enumerate(values)
    )
    _write(
        root, "src/nucleus_check/dummy-keys.json", f'{{"dummyKeys": {{{declared}}}}}\n'
    )


def _heredoc(opener: str, count: int, closer: str) -> str:
    """Return one heredoc whose body holds ``count`` content lines."""
    lines = [opener, *(f"content {number}" for number in range(count)), closer]
    return "\n".join(lines) + "\n"


def _here_string(opener: str, count: int, closer: str) -> str:
    """Return one here-string whose body holds ``count`` content lines."""
    lines = [opener, *(f"content {number}" for number in range(count)), closer]
    return "\n".join(lines) + "\n"


def _written(count: int) -> str:
    """Return a here-string written to disk with ``count`` content lines."""
    return _here_string('Set-Content -Path out.txt -Value @"', count, '"@')


def _release_fixture(
    root: Path,
    *,
    declared: int = 432000,
    bunfig: str = "432000",
    uv: str = "P5D",
    settings: str | None = None,
    lock: bool = True,
) -> None:
    """Write a release-age declaration that agrees with its consumers.

    The two pin lists agree by default, because the pi parity rule compares them
    in both directions; a case that wants a finding passes ``settings`` without
    ``lock``, or a lock pin with no settings entry.
    """
    _write(
        root,
        _RELEASE_AGES,
        f'{{"bun": {{"minimumReleaseAge": {declared}}}, '
        f'"uv": {{"minimumReleaseAge": {declared}}}}}\n',
    )
    for name in (
        "src/users/default/bun/bunfig.toml",
        "src/users/default/pi/npm/bunfig.toml",
    ):
        _write(root, name, f"minimumReleaseAge = {bunfig}\n")
    _write(root, "src/users/default/uv/uv.toml", f'exclude-newer = "{uv}"\n')
    packages = "[]" if settings is None else f'["{settings}"]'
    _write(root, "src/users/default/pi/settings.json", f'{{"packages": {packages}}}\n')
    pins = '{"probe": "1.0.0"}' if lock and settings is not None else "{}"
    _write(root, "src/lockfiles/lockfile.json", f'{{"pi": {pins}}}\n')


# --- dummy key uniformity -----------------------------------------------------


def test_a_dummy_literal_must_be_registered(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The unregistered literal is reported with the registry it must be added to."""
    _write(tmp_path, "notes.md", f"{_UNREGISTERED}\n")
    _registry(tmp_path)
    _stub_children(monkeypatch, tracked=("notes.md",))
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._dummy_key_uniformity(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.out == ""
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: unregistered dummy API key literal "
        f"'{_UNREGISTERED}' at notes.md:1 (register it in "
        "src/nucleus_check/dummy-keys.json or use a registered value)\n"
        "check[13 Repository policy (data-driven)]: error: dummy key uniformity check failed with 1 error(s)\n"
    )


def test_a_key_whose_base64_body_branches_early_is_still_found(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A base64 body holding ``+`` or ``/`` is a key, not four characters of noise.

    The documented shape is the prefix followed by 64 base64 characters, and that
    alphabet is wider than ``[A-Za-z0-9-]``. A run of plain alphanumerics cannot
    prove the boundary, because roughly two keys in five branch into a wider
    character within the first sixteen.
    """
    key = _KEY_PREFIX + "nuc-ab/cd+ef" + "A" * 53
    _write(tmp_path, "notes.md", f"{key}\n")
    _registry(tmp_path)
    _stub_children(monkeypatch, tracked=("notes.md",))
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._dummy_key_uniformity(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert f"'{key}' at notes.md:1" in captured.err


def test_a_registered_dummy_literal_passes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A value the registry declares produces no finding."""
    _write(tmp_path, "notes.md", f"{_UNREGISTERED}\n")
    _registry(tmp_path, _UNREGISTERED)
    _stub_children(monkeypatch, tracked=("notes.md",))
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._dummy_key_uniformity(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert (
        captured.out
        == "check[13 Repository policy (data-driven)]: dummy key uniformity policy passed.\n"
    )
    assert captured.err == ""


def test_a_missing_registry_fails_naming_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent registry is a hard error, not a vacuous pass."""
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._dummy_key_uniformity(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: dummy-key registry not found at "
        "src/nucleus_check/dummy-keys.json\n"
    )


def test_every_match_on_one_line_is_its_own_finding(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Each match on one line is its own finding, so two literals are two findings."""
    _write(tmp_path, "notes.md", f"{_UNREGISTERED} {_UNREGISTERED}\n")
    _registry(tmp_path)
    _stub_children(monkeypatch, tracked=("notes.md",))

    findings = repo_policy_data._dummy_findings(
        _tree(tmp_path), frozenset(), ("notes.md",)
    )

    assert [finding.line for finding in findings] == [1, 1]


def test_the_dummy_scan_skips_secrets_fixtures_and_schemas(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The structural exclusions keep the scan off files that are other concerns'."""
    for name in (
        "src/secrets/one.md",
        "vendor/two.md",
        "tests/fixtures/three.md",
        "src/nucleus_check/dummy-keys.schema.json",
    ):
        _write(tmp_path, name, f"{_UNREGISTERED}\n")
    _registry(tmp_path)
    _stub_children(
        monkeypatch,
        tracked=(
            "src/secrets/one.md",
            "vendor/two.md",
            "tests/fixtures/three.md",
            "src/nucleus_check/dummy-keys.schema.json",
        ),
    )

    findings = repo_policy_data._dummy_findings(
        _tree(tmp_path),
        frozenset(),
        repo_policy_data._dummy_files(
            make_context(tmp_path, number=13), _tree(tmp_path), ()
        ),
    )

    assert findings == ()


def test_a_listed_file_the_tree_lacks_is_a_finding(tmp_path: Path) -> None:
    """A listed file the tree does not hold is reported as missing."""
    findings = repo_policy_data._dummy_findings(
        _tree(tmp_path), frozenset(), ("gone.md",)
    )

    assert [finding.message for finding in findings] == [
        "gone.md: listed file does not exist"
    ]


def test_a_listed_directory_is_not_a_missing_file(tmp_path: Path) -> None:
    """``git ls-files`` lists tracked symlinks, and a link to a directory is no text.

    ``.opencode/agents`` is such a link in this repository, so a rule that called
    every non-regular path missing would fail the step on a clean tree.
    """
    (tmp_path / "agents").mkdir()
    (tmp_path / "link").symlink_to("agents")

    findings = repo_policy_data._dummy_findings(_tree(tmp_path), frozenset(), ("link",))

    assert findings == ()


# --- agents policy ------------------------------------------------------------


def test_agents_policy_passes_valid_frontmatter_and_links(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A complete block and a resolving link print both pass lines."""
    _write(tmp_path, _INSTRUCTIONS, _FRONTMATTER)
    _write(
        tmp_path,
        "AGENTS.md",
        "Read [policy](.agents/instructions/policy.instructions.md).\n",
    )
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._agents_policy(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == (
        "check[13 Repository policy (data-driven)]: AGENTS.md instruction links resolve.\n"
        "check[13 Repository policy (data-driven)]: agents policy passed.\n"
    )
    assert captured.err == ""


def test_agents_policy_reports_a_missing_opener(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file whose first line is not ``---`` reports the opener and nothing else."""
    _write(tmp_path, _INSTRUCTIONS, 'description: "Use when testing."\n')
    _write(tmp_path, "AGENTS.md", "Repository instructions.\n")
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._agents_policy(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        f"check[13 Repository policy (data-driven)]: error: {_INSTRUCTIONS}: missing YAML frontmatter "
        "opener\n"
        "check[13 Repository policy (data-driven)]: error: agents policy check failed with 1 error(s)\n"
    )


def test_agents_policy_reports_each_missing_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A block without the three fields reports one error per field."""
    _write(tmp_path, _INSTRUCTIONS, "---\ndescription: Nope\n---\n")
    _write(tmp_path, "AGENTS.md", "Repository instructions.\n")
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._agents_policy(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        f"check[13 Repository policy (data-driven)]: error: {_INSTRUCTIONS}: description must start with "
        '"Use when"\n'
        f"check[13 Repository policy (data-driven)]: error: {_INSTRUCTIONS}: missing name frontmatter "
        "field\n"
        f"check[13 Repository policy (data-driven)]: error: {_INSTRUCTIONS}: missing applyTo frontmatter "
        "field\n"
        "check[13 Repository policy (data-driven)]: error: agents policy check failed with 3 error(s)\n"
    )


def test_agents_policy_reports_a_dangling_instruction_link(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A link to an instruction the tree lacks is named under one header."""
    _write(tmp_path, "AGENTS.md", "[gone](.agents/instructions/gone.instructions.md)\n")
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._agents_policy(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: AGENTS.md references missing instruction files:\n"
        "check[13 Repository policy (data-driven)]: error:   .agents/instructions/gone.instructions.md\n"
        "check[13 Repository policy (data-driven)]: error: agents policy check failed with 1 error(s)\n"
    )


def test_agents_policy_reports_a_missing_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An index that is not there is an error naming it, never a resolving pass."""
    _write(tmp_path, _INSTRUCTIONS, _FRONTMATTER)
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._agents_policy(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.out == ""
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: AGENTS.md: not found\n"
        "check[13 Repository policy (data-driven)]: error: agents policy check failed with 1 error(s)\n"
    )


def test_the_frontmatter_reader_strips_the_quotes_the_awk_stripped() -> None:
    """A quoted value loses one quote at each end and keeps its inner text."""
    lines = ("---", 'description: "Use when quoted"', "---")

    assert (
        repo_policy_data._frontmatter_field(lines, "description") == "Use when quoted"
    )


# --- instruction byte cap -----------------------------------------------------


def test_the_byte_cap_echoes_the_validator_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A passing validator's own line is the step's message."""
    _stub_children(monkeypatch)
    monkeypatch.setattr(
        instruction_byte_cap,
        "check",
        lambda _root: instruction_byte_cap.CapResult(
            instruction_byte_cap.CapLevel.OK,
            "instruction byte cap: 81523/100000 bytes",
        ),
    )
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._instruction_byte_cap(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert (
        captured.out
        == "check[13 Repository policy (data-driven)]: instruction byte cap: 81523/100000 bytes\n"
    )
    assert captured.err == ""


def test_the_byte_cap_info_band_prints_its_detail_and_passes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An informational over-95,000 total is a normal step message, not a failure."""
    _stub_children(monkeypatch)
    monkeypatch.setattr(
        instruction_byte_cap,
        "check",
        lambda _root: instruction_byte_cap.CapResult(
            instruction_byte_cap.CapLevel.INFO,
            "instruction byte cap: 96000/100000 bytes (info: above 95000)",
        ),
    )
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._instruction_byte_cap(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == (
        "check[13 Repository policy (data-driven)]: instruction byte cap: "
        "96000/100000 bytes (info: above 95000)\n"
    )
    assert captured.err == ""


def test_the_byte_cap_warning_band_warns_and_still_passes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An over-99,000 total warns without failing the check step."""
    _stub_children(monkeypatch)
    monkeypatch.setattr(
        instruction_byte_cap,
        "check",
        lambda _root: instruction_byte_cap.CapResult(
            instruction_byte_cap.CapLevel.WARNING,
            "instruction byte cap: 99500/100000 bytes (warning: above 99000)",
        ),
    )
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._instruction_byte_cap(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == ""
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: warning: instruction byte cap: "
        "99500/100000 bytes (warning: above 99000)\n"
    )


def test_the_byte_cap_reports_each_validator_line_then_its_summary(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing validator's line becomes an error, followed by the step's summary."""
    _stub_children(monkeypatch)
    monkeypatch.setattr(
        instruction_byte_cap,
        "check",
        lambda _root: instruction_byte_cap.CapResult(
            instruction_byte_cap.CapLevel.ERROR,
            "instruction byte cap: 100001 bytes exceeds 100000 bytes",
        ),
    )
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._instruction_byte_cap(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: instruction byte cap: 100001 bytes exceeds "
        "100000 bytes\n"
        "check[13 Repository policy (data-driven)]: error: instruction byte cap failed.\n"
    )


# --- embedded content enforcement ---------------------------------------------


def _heredoc_file(tmp_path: Path, text: str) -> tuple[str, ...]:
    """Write one ``probe.sh`` and return the file list the scan reads."""
    _write(tmp_path, "probe.sh", text)
    return ("probe.sh",)


def test_a_heredoc_at_the_cap_passes(tmp_path: Path) -> None:
    """Exactly 30 content lines is inside the cap."""
    files = _heredoc_file(tmp_path, _heredoc("<<EOF", 30, "EOF"))

    assert repo_policy_data._heredoc_findings(_tree(tmp_path), files) == ()


def test_a_heredoc_one_line_past_the_cap_fails(tmp_path: Path) -> None:
    """The 31st content line is the first finding."""
    files = _heredoc_file(tmp_path, _heredoc("<<EOF", 31, "EOF"))

    findings = repo_policy_data._heredoc_findings(_tree(tmp_path), files)

    assert [finding.message for finding in findings] == [
        "probe.sh:1: heredoc EOF has 31 content lines (limit 30)"
    ]


def test_a_dash_heredoc_closes_on_an_indented_line(tmp_path: Path) -> None:
    """``<<-`` allows leading tabs, which a 30-line body needs to pass."""
    text = _heredoc("<<-EOF", 30, "\tEOF")

    files = _heredoc_file(tmp_path, text)

    assert repo_policy_data._heredoc_findings(_tree(tmp_path), files) == ()


def test_a_quoted_heredoc_is_tagged_by_its_bare_word(tmp_path: Path) -> None:
    """A quoted delimiter is stripped to the word, so the bare closer ends it."""
    text = _heredoc("<<'EOF'", 31, "EOF")

    files = _heredoc_file(tmp_path, text)

    findings = repo_policy_data._heredoc_findings(_tree(tmp_path), files)

    assert [finding.message for finding in findings] == [
        "probe.sh:1: heredoc EOF has 31 content lines (limit 30)"
    ]


def test_a_second_heredoc_is_counted_from_its_own_opener(tmp_path: Path) -> None:
    """Two clean heredocs are both inspected, each with its own body count."""
    text = _heredoc("<<EOF", 2, "EOF") + _heredoc("<<END", 31, "END")

    files = _heredoc_file(tmp_path, text)

    findings = repo_policy_data._heredoc_findings(_tree(tmp_path), files)

    assert [finding.message for finding in findings] == [
        "probe.sh:5: heredoc END has 31 content lines (limit 30)"
    ]


def test_a_listed_script_the_tree_lacks_is_a_finding(tmp_path: Path) -> None:
    """A scoped path that names no script is a finding, not a silent pass."""
    findings = repo_policy_data._heredoc_findings(_tree(tmp_path), ("gone.sh",))

    assert [finding.message for finding in findings] == [
        "gone.sh: listed file does not exist"
    ]


# --- PowerShell here-string enforcement ---------------------------------------


def _here_report(tmp_path: Path, text: str):
    """Write one ``probe.ps1`` and return the scan's report."""
    _write(tmp_path, "probe.ps1", text)
    return repo_policy_data._here_string_report(_tree(tmp_path), ("probe.ps1",))


def test_a_here_string_at_the_cap_passes(tmp_path: Path) -> None:
    """Exactly 10 content lines is inside the cap."""
    collected = _here_report(tmp_path, _written(10))

    assert collected.findings == ()
    assert collected.matched == 0


def test_a_here_string_one_line_past_the_cap_fails(tmp_path: Path) -> None:
    """The 11th content line is the first finding."""
    collected = _here_report(tmp_path, _written(11))

    assert [finding.message for finding in collected.findings] == [
        (
            "probe.ps1:1: here-string with 11 content lines (limit 10) — extract to "
            "a shared file per the embedded-content policy"
        )
    ]


def test_an_interop_block_at_the_cap_passes(tmp_path: Path) -> None:
    """A C# interop block is exempt up to 25 content lines."""
    collected = _here_report(tmp_path, _here_string('Add-Type @"', 25, '"@'))

    assert collected.findings == ()


def test_an_interop_block_one_line_past_the_cap_fails(tmp_path: Path) -> None:
    """The 26th content line of an interop block is reported at its own cap."""
    collected = _here_report(tmp_path, _here_string('Add-Type @"', 26, '"@'))

    assert [finding.message for finding in collected.findings] == [
        (
            "probe.ps1:1: here-string with 26 content lines (limit 25) — extract to "
            "a shared file per the embedded-content policy"
        )
    ]


def test_an_interop_marker_on_the_line_above_raises_the_cap(tmp_path: Path) -> None:
    """The interop marker may sit on the continuation line above the opener."""
    text = "Add-Type -TypeDefinition `\n" + _here_string('@"', 26, '"@')

    collected = _here_report(tmp_path, text)

    assert [finding.line for finding in collected.findings] == [2]


def test_a_here_string_that_is_not_file_content_is_ignored(tmp_path: Path) -> None:
    """Script text handed to a subprocess is not a file, so it has no cap."""
    text = _here_string('$scriptText = @"', 12, '"@ | Write-Output')

    assert _here_report(tmp_path, text).findings == ()


def test_the_pipeline_form_counts_as_a_disk_write(tmp_path: Path) -> None:
    """``@"... "@ | Set-Content`` names the write command on the closing line."""
    text = _here_string('$wrapper = @"', 11, '"@ | Set-Content -Path out.ps1')

    assert [finding.line for finding in _here_report(tmp_path, text).findings] == [1]


def test_a_member_write_counts_as_a_disk_write(tmp_path: Path) -> None:
    """``[IO.File]::WriteAllText`` writes the block to disk."""
    text = _here_string('[IO.File]::WriteAllText($outPath, @"', 11, '"@)')

    assert [finding.line for finding in _here_report(tmp_path, text).findings] == [1]


def test_a_single_quoted_closer_is_counted(tmp_path: Path) -> None:
    """The closing mark follows the opener's quote character."""
    text = _here_string("Set-Content -Path out.txt -Value @'", 11, "'@")

    assert [finding.line for finding in _here_report(tmp_path, text).findings] == [1]


def test_crlf_line_endings_do_not_hide_the_body(tmp_path: Path) -> None:
    """A .ps1 file is CRLF; the closing mark starts the line either way."""
    text = _written(11).replace("\n", "\r\n")

    assert [finding.line for finding in _here_report(tmp_path, text).findings] == [1]


def test_an_unclosed_here_string_is_left_to_the_lint_step(tmp_path: Path) -> None:
    """An unclosed here-string is a syntax error, so the scan says nothing."""
    text = 'Set-Content -Path out.txt -Value @"\ncontent line\n'

    assert _here_report(tmp_path, text).findings == ()


def test_two_oversized_here_strings_are_both_reported(tmp_path: Path) -> None:
    """Each opener is its own site, in file order."""
    text = _written(11) + _here_string('Set-Content -Path b.txt -Value @"', 12, '"@')

    collected = _here_report(tmp_path, text)

    assert [finding.line for finding in collected.findings] == [1, 14]


def test_a_listed_here_string_file_the_tree_lacks_is_a_finding(
    tmp_path: Path,
) -> None:
    """The missing name is reported, and only present files are read for citations."""
    collected = repo_policy_data._here_string_report(_tree(tmp_path), ("gone.ps1",))

    assert [finding.message for finding in collected.findings] == [
        "gone.ps1: listed file does not exist"
    ]


def _cited(gap: int, count: int = 11) -> str:
    """Return an 11-line here-string with a citation ``gap`` lines above it."""
    lines = ["# check-suppress:embedded-content: fixture justification"]
    lines += [f"# filler {number}" for number in range(gap - 1)]
    return "\n".join(lines) + "\n" + _written(count)


def test_a_citation_exempts_the_site_but_still_counts(tmp_path: Path) -> None:
    """An accepted here-string is quiet and remains a match, not a clean pass."""
    collected = _here_report(tmp_path, _cited(1))

    assert collected.findings == ()
    assert collected.matched == 1
    assert collected.totals.suppressed == 1


def test_a_citation_covers_a_later_site_inside_its_window(tmp_path: Path) -> None:
    """The window is line distance, so a site below another block is still covered."""
    text = (
        "# check-suppress:embedded-content: fixture justification\n"
        + _written(2)
        + _written(11)
    )

    collected = _here_report(tmp_path, text)

    assert collected.findings == ()
    assert collected.matched == 1
    assert collected.totals.suppressed == 1


def test_a_citation_ten_lines_above_exempts_the_site(tmp_path: Path) -> None:
    """The citation window includes the tenth line above the opener."""
    assert _here_report(tmp_path, _cited(10)).findings == ()


def test_a_citation_eleven_lines_above_does_not_exempt_the_site(
    tmp_path: Path,
) -> None:
    """The window stops at ten lines above the opener."""
    assert [
        finding.line for finding in _here_report(tmp_path, _cited(11)).findings
    ] == [12]


def test_the_whole_tree_heredoc_list_keeps_the_walkers_absolute_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The whole-tree walk resolves from the checkout root, so its paths are absolute."""
    _write(tmp_path, "src/nucleus_utils/shell/probe.sh", _heredoc("<<EOF", 31, "EOF"))
    _stub_children(monkeypatch)
    context = make_context(tmp_path, number=13)

    files = repo_policy_data._shell_scripts(context, _tree(tmp_path), ())

    assert files == (f"{tmp_path}/src/nucleus_utils/shell/probe.sh",)


def test_the_shell_script_list_scans_every_script_under_the_shell_package(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Both runs read every shell script under ``src/nucleus_utils/shell``, whatever its name."""
    leaf = "src/nucleus_utils/shell/11-repo-policy-grep.sh"
    _write(tmp_path, leaf, ":\n")
    _write(tmp_path, "src/nucleus_utils/shell/probe.sh", ":\n")
    _stub_children(monkeypatch)
    tree = _tree(tmp_path)

    scoped = repo_policy_data._shell_scripts(
        make_context(tmp_path, number=13, has_args=True), tree, (leaf,)
    )
    walked = repo_policy_data._shell_scripts(
        make_context(tmp_path, number=13), tree, ()
    )

    assert scoped == (leaf,)
    assert sorted(walked) == sorted(
        (f"{tmp_path}/{leaf}", f"{tmp_path}/src/nucleus_utils/shell/probe.sh")
    )


def test_the_shell_script_list_scans_android_guest_payloads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Guest shell payloads join the heredoc scan in both scoped and whole-tree runs."""
    leaf = "src/nucleus_vm/Android/payloads/fake-wifi-boot.sh"
    _write(tmp_path, leaf, ":\n")
    _stub_children(monkeypatch)
    tree = _tree(tmp_path)

    scoped = repo_policy_data._shell_scripts(
        make_context(tmp_path, number=13, has_args=True), tree, (leaf,)
    )
    walked = repo_policy_data._shell_scripts(
        make_context(tmp_path, number=13), tree, ()
    )

    assert scoped == (leaf,)
    assert walked == (f"{tmp_path}/{leaf}",)


def test_a_long_heredoc_in_a_guest_payload_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An oversized heredoc in a guest payload is an embedded-content finding."""
    path = "src/nucleus_vm/Android/payloads/long.sh"
    _write(tmp_path, path, _heredoc("<<EOF", 31, "EOF"))
    context = make_context(tmp_path, number=13, has_args=True)

    failed = repo_policy_data._embedded_content(context, _tree(tmp_path), (path,))

    captured = capsys.readouterr()
    assert failed
    assert f"{path}:1: heredoc EOF has 31 content lines (limit 30)" in captured.err


def test_the_here_string_rule_advises_extraction(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A reported here-string prints its finding, then the extraction advice."""
    _write(tmp_path, "probe.ps1", _written(11))
    context = make_context(
        tmp_path, number=13, has_args=True, powershell_paths=("probe.ps1",)
    )

    failed = repo_policy_data._here_string(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert "here-string with 11 content lines" in captured.err
    assert captured.out == (
        "check[13 Repository policy (data-driven)]:   Extract here-strings above 10 content lines to "
        "shared files — see "
        ".agents/instructions/embedded-content.instructions.md.\n"
    )


# --- method-1 symlink resolution ----------------------------------------------

"""The deployed method-1 manifest belongs to the POSIX activation, so Windows has none.

WHY: an entry is a POSIX absolute path written by ``write_method1_manifest``, and
the store prefix the rule refuses is ``/nix/store/``. Windows deploys its links
through ``nucleus_windows`` and writes no manifest, so the rule reports a skip
there and these cases have nothing to audit.
"""
_posix = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the method-1 symlink manifest is a POSIX activation artifact",
)


def _manifest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *entries: str) -> Path:
    """Write the deployed manifest under a fixture user root and return the tree."""
    root = tmp_path / "user-root"
    root.mkdir()
    (root / "method1-symlink-manifest.txt").write_text(
        "".join(f"{entry}\n" for entry in entries), encoding="utf-8"
    )
    monkeypatch.setattr(repo_policy_data, "_user_root", lambda: root)
    tree = tmp_path / "repo"
    tree.mkdir()
    return tree


@_posix
def test_a_live_repo_link_verifies(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A link that resolves into the live repo root is verified and counted."""
    tree = _manifest(monkeypatch, tmp_path)
    (tree / "src").mkdir()
    link = tmp_path / "live-link"
    link.symlink_to(tree / "src")
    (tmp_path / "user-root" / "method1-symlink-manifest.txt").write_text(
        f"{link}\n", encoding="utf-8"
    )
    context = make_context(tree, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tree), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == (
        f"check[13 Repository policy (data-driven)]: verified 1 method-1 symlink(s) resolve to live repo "
        f"root ({tree})\n"
    )
    assert captured.err == ""


@_posix
def test_a_store_snapshot_link_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A link into a read-only ``-source`` snapshot is a violation."""
    tree = _manifest(monkeypatch, tmp_path)
    link = tmp_path / "stale-link"
    link.symlink_to("/nix/store/aaaa-source/src")
    (tmp_path / "user-root" / "method1-symlink-manifest.txt").write_text(
        f"{link}\n", encoding="utf-8"
    )
    context = make_context(tree, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tree), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        f"check[13 Repository policy (data-driven)]: error: method-1 symlink '{link}' resolves to "
        "read-only store snapshot: /nix/store/aaaa-source/src\n"
        "check[13 Repository policy (data-driven)]: error: 1 method-1 symlink(s) resolve to a read-only "
        "store snapshot instead of the live repo root\n"
    )


@_posix
def test_a_walked_directory_is_audited_one_level_deep(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A directory entry contributes its own symlinks, and nothing deeper."""
    tree = _manifest(monkeypatch, tmp_path)
    walked = tmp_path / "tree"
    walked.mkdir()
    inside = walked / "inside-link"
    inside.symlink_to("/nix/store/bbbb-source/x")
    nested = walked / "nested"
    nested.mkdir()
    (nested / "deeper").symlink_to("/nix/store/cccc-source/y")
    (tmp_path / "user-root" / "method1-symlink-manifest.txt").write_text(
        f"{walked}\n", encoding="utf-8"
    )
    context = make_context(tree, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tree), ())

    captured = capsys.readouterr()
    assert failed
    assert str(inside) in captured.err
    assert "cccc-source" not in captured.err


@_posix
def test_a_plain_store_target_warns_and_a_non_symlink_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-snapshot store target warns; a plain file entry is never a link."""
    tree = _manifest(monkeypatch, tmp_path)
    (tree / "src").mkdir()
    plain = tmp_path / "plain-file"
    plain.write_text("", encoding="utf-8")
    stored = tmp_path / "hm-deployed"
    stored.symlink_to("/nix/store/cccc-home-manager-files/x")
    live = tmp_path / "live-link"
    live.symlink_to(tree / "src")
    (tmp_path / "user-root" / "method1-symlink-manifest.txt").write_text(
        f"{plain}\n{stored}\n{live}\n", encoding="utf-8"
    )
    context = make_context(tree, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tree), ())

    captured = capsys.readouterr()
    assert not failed
    assert stored.as_posix() in captured.err
    assert "warning: method-1 symlink" in captured.err
    assert "verified 2 method-1 symlink(s)" in captured.out


@_posix
def test_a_link_outside_the_repo_root_warns(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An explicit entry pointing elsewhere is a warning, not a failure."""
    tree = _manifest(monkeypatch, tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "explicit"
    link.symlink_to(outside)
    (tmp_path / "user-root" / "method1-symlink-manifest.txt").write_text(
        f"{link}\n", encoding="utf-8"
    )
    context = make_context(tree, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tree), ())

    captured = capsys.readouterr()
    assert not failed
    assert "resolves outside live repo root" in captured.err


def test_a_non_absolute_manifest_entry_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A relative entry is reported, and the rule still reads as a pass.

    The violation is counted but the checked-link count stays at zero, and the
    zero-count branch returns success, so the message and the verdict differ.
    """
    tree = _manifest(monkeypatch, tmp_path, "relative/link")
    context = make_context(tree, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tree), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: method-1 manifest entry 'relative/link' is not "
        "an absolute path\n"
    )
    assert captured.out == (
        "check[13 Repository policy (data-driven)]: 0 deployed method-1 symlinks among the manifest "
        "entries — nothing to verify.\n"
    )


def test_an_absent_manifest_is_a_clean_no_op(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host without the manifest prints the skip line and passes."""
    monkeypatch.setattr(repo_policy_data, "_user_root", lambda: tmp_path / "user-root")
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == (
        "check[13 Repository policy (data-driven)]: no method-1 symlink manifest found — skipping.\n"
    )


def test_a_comment_only_manifest_reports_nothing_to_verify(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A manifest with no entries is the deployed "nothing to verify" path."""
    tree = _manifest(monkeypatch, tmp_path, "# fixture")
    context = make_context(tree, number=13)

    failed = repo_policy_data._method1_symlinks(context, _tree(tree), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == (
        "check[13 Repository policy (data-driven)]: 0 deployed method-1 symlinks among the manifest "
        "entries — nothing to verify.\n"
    )


def test_home_nix_publishes_the_manifest_roots() -> None:
    """The manifest the rule reads is the one the home module writes."""
    text = (_REPO_ROOT / "src/nucleus/home.nix").read_text(encoding="utf-8")

    for marker in (
        "method1ManifestPaths",
        "method1-symlink-manifest.txt",
        "writeMethod1SymlinkManifest",
        '"${resolvedHomeDirectory}/.agents"',
        '"${resolvedHomeDirectory}/data"',
        "nucleusUserRoot",
    ):
        assert marker in text


def test_the_manifest_writer_is_reachable_from_the_activation() -> None:
    """The deployed manifest has one writer, and the activation reaches it."""
    home = (_REPO_ROOT / "src/nucleus/home.nix").read_text(encoding="utf-8")

    assert (
        '"${nucleusApps.nucleus}/bin/nucleus" utils symlinks write-method1-manifest'
        in home
    )
    assert symlinks_cli._SUBCOMMANDS["symlinks"] is symlinks.run


# --- release age uniformity ---------------------------------------------------


def test_release_age_rule_reads_the_shared_release_ages_path() -> None:
    """The data rule checks the release-ages file at the shared policy path."""
    assert repo_policy_data._RELEASE_AGES == policy_paths.RELEASE_AGES


def _release_report(tmp_path: Path, *, online: bool = False) -> bool:
    """Run the release-age rule against the fixture already written."""
    context = make_context(tmp_path, number=13, online=online)
    return repo_policy_data._release_age_uniformity(context, _tree(tmp_path), ())


def test_matching_release_ages_and_pins_pass(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Aligned declarations and consumers report nothing, and lock pins alone are silent."""
    _release_fixture(tmp_path)

    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == ""
    assert captured.err == ""


def test_a_bun_release_age_mismatch_is_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bunfig that disagrees with the declaration names both values."""
    _release_fixture(tmp_path, bunfig="10080")

    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: release age mismatch: "
        "src/users/default/bun/bunfig.toml has minimumReleaseAge=10080, "
        "declaration has 432000\n"
        "check[13 Repository policy (data-driven)]: error: release age mismatch: "
        "src/users/default/pi/npm/bunfig.toml has minimumReleaseAge=10080, "
        "declaration has 432000\n"
    )


def test_a_uv_release_age_mismatch_is_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The uv declaration is seconds, and the file states whole days."""
    _release_fixture(tmp_path, uv="P6D")

    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: release age mismatch: uv.toml has "
        "exclude-newer=P6D, declaration converts to P5D\n"
    )


def test_pi_pins_that_disagree_are_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A settings pin the lockfile never carried is reported."""
    _release_fixture(tmp_path, settings="npm:probe@1.0.0", lock=False)

    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: pi parity: settings.json packages do not match "
        "lockfile.json pi pins\n"
    )


def test_an_aligned_settings_pin_passes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both sides are read, so a pin the lockfile also carries is agreement.

    The rule compares the sorted ``npm:`` pins in ``settings.json`` against the
    lockfile's pi pins.
    """
    _release_fixture(tmp_path, settings="npm:probe@1.0.0")

    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert not failed
    assert "pi parity" not in captured.err


def test_a_lockfile_pin_with_no_settings_entry_is_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pin only the lockfile carries is drift the other direction."""
    _release_fixture(tmp_path)
    _write(tmp_path, "src/lockfiles/lockfile.json", '{"pi": {"probe": "1.0.0"}}\n')

    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: pi parity: settings.json packages do not match "
        "lockfile.json pi pins\n"
    )


def test_a_settings_file_without_a_packages_key_stays_quiet(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A settings file with no ``packages`` key compares as the empty pin set."""
    _release_fixture(tmp_path)
    _write(tmp_path, "src/users/default/pi/settings.json", "{}\n")

    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == ""
    assert captured.err == ""


def test_a_missing_release_age_declaration_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The declaration is the rule's subject, so its absence is an error."""
    failed = _release_report(tmp_path)

    captured = capsys.readouterr()
    assert failed
    assert (
        captured.err
        == "check[13 Repository policy (data-driven)]: error: release-ages.json not found\n"
    )


def test_the_online_probe_reports_what_it_did_not_do(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--online`` prints the skipped-probe notice, and nothing else reports."""
    _release_fixture(tmp_path)

    failed = _release_report(tmp_path, online=True)

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == (
        "check[13 Repository policy (data-driven)]: release age pin check (online mode) - skipped: "
        "requires network access to npm registry\n"
    )


# --- upstream workaround staleness --------------------------------------------


def test_listed_registry_paths_that_exist_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry whose paths all exist prints nothing and passes."""
    _write(tmp_path, "src/nucleus/present.nix", "")
    _write(tmp_path, _UPSTREAM, "| W01 | src/nucleus/present.nix | probe |\n")
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._upstream_workarounds(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.out == ""
    assert captured.err == ""


def test_a_missing_registry_path_fails_and_names_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A row pointing at a path the tree lacks is reported with the path."""
    _write(tmp_path, _UPSTREAM, "| W01 | src/nucleus/present.nix | probe |\n")
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._upstream_workarounds(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: upstream workarounds registry references "
        "missing path: src/nucleus/present.nix\n"
    )


def test_a_trailing_period_is_stripped_before_the_probe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sentence-ending period in the location column is not part of the path."""
    _write(tmp_path, "src/nucleus/present.nix", "")
    _write(tmp_path, _UPSTREAM, "| W01 | src/nucleus/present.nix. | probe |\n")
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._upstream_workarounds(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.err == ""


def test_an_absent_registry_fails_instead_of_passing_vacuously(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing registry is an error, not an empty pass."""
    context = make_context(tmp_path, number=13)

    failed = repo_policy_data._upstream_workarounds(context, _tree(tmp_path), ())

    captured = capsys.readouterr()
    assert failed
    assert captured.err == (
        "check[13 Repository policy (data-driven)]: error: upstream workarounds registry not found: "
        f"{_UPSTREAM}\n"
    )


def test_the_live_upstream_registry_still_resolves(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every path the repository's own registry names exists."""
    context = make_context(_REPO_ROOT, number=13)

    failed = repo_policy_data._upstream_workarounds(context, _tree(_REPO_ROOT), ())

    captured = capsys.readouterr()
    assert not failed
    assert captured.err == ""


# --- the step -----------------------------------------------------------------


def test_the_rule_table_reports_rules_in_declared_order() -> None:
    """The rule table reports rules in the order the step declares them."""
    assert tuple(title for title, _ in repo_policy_data._RULES) == _RULE_ORDER


def test_step_13_registers_under_its_step_number_and_mode() -> None:
    """Step 13 keeps the number, display name, and ``any`` mode it declares."""
    step = next(step for step in registered() if step.number == 13)

    assert step.name == "Repository policy (data-driven)"
    assert step.mode is Mode.ANY


def _clean_tree(tmp_path: Path) -> None:
    """Write a tree on which every rule passes."""
    _registry(tmp_path)
    _write(tmp_path, "AGENTS.md", "Repository instructions.\n")
    _write(
        tmp_path,
        _UPSTREAM,
        "| W01 | src/nucleus/present.nix | probe |\n",
    )
    _write(tmp_path, "src/nucleus/present.nix", "")
    _release_fixture(tmp_path)


def test_the_step_passes_a_clean_tree_in_the_declared_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A clean tree runs all eight rules and prints the step's full output."""
    _clean_tree(tmp_path)
    _stub_children(monkeypatch)
    monkeypatch.setattr(
        instruction_byte_cap,
        "check",
        lambda _root: instruction_byte_cap.CapResult(
            instruction_byte_cap.CapLevel.OK,
            "instruction byte cap: 81523/100000 bytes",
        ),
    )
    monkeypatch.setattr(repo_policy_data, "_user_root", lambda: tmp_path / "user-root")
    context = make_context(tmp_path, number=13)

    code = repo_policy_data.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == (
        "check[13 Repository policy (data-driven)]: --- dummy key uniformity ---\n"
        "check[13 Repository policy (data-driven)]: dummy key uniformity policy passed.\n"
        "check[13 Repository policy (data-driven)]: --- agents policy ---\n"
        "check[13 Repository policy (data-driven)]: AGENTS.md instruction links resolve.\n"
        "check[13 Repository policy (data-driven)]: agents policy passed.\n"
        "check[13 Repository policy (data-driven)]: --- instruction byte cap ---\n"
        "check[13 Repository policy (data-driven)]: instruction byte cap: 81523/100000 bytes\n"
        "check[13 Repository policy (data-driven)]: --- embedded content enforcement ---\n"
        "check[13 Repository policy (data-driven)]: no embedded-content heredoc violations found.\n"
        "check[13 Repository policy (data-driven)]: --- PowerShell here-string enforcement ---\n"
        "check[13 Repository policy (data-driven)]: no PowerShell here-string violations found.\n"
        "check[13 Repository policy (data-driven)]: --- method-1 symlink resolution ---\n"
        "check[13 Repository policy (data-driven)]: no method-1 symlink manifest found — skipping.\n"
        "check[13 Repository policy (data-driven)]: --- release age uniformity ---\n"
        "check[13 Repository policy (data-driven)]: --- upstream workaround staleness ---\n"
        "check[13 Repository policy (data-driven)]: repository policy (data-driven) passed.\n"
    )
    assert captured.err == ""


def test_the_step_fails_and_keeps_checking_after_a_rule_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing rule does not stop the next one, and the verdict names the step."""
    _clean_tree(tmp_path)
    _write(tmp_path, "notes.md", f"{_UNREGISTERED}\n")
    _stub_children(monkeypatch, tracked=("notes.md",))
    monkeypatch.setattr(repo_policy_data, "_user_root", lambda: tmp_path / "user-root")
    context = make_context(tmp_path, number=13)

    code = repo_policy_data.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert "dummy key uniformity check failed with 1 error(s)" in captured.err
    assert "--- agents policy ---" in captured.out
    assert captured.err.endswith(
        "check[13 Repository policy (data-driven)]: error: repository policy (data-driven) check failed\n"
    )


def test_the_step_reports_a_rule_that_cannot_read_its_data(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Malformed data is one rule's error, and the remaining rules still run."""
    _clean_tree(tmp_path)
    _write(tmp_path, _RELEASE_AGES, "not json\n")
    _stub_children(monkeypatch)
    monkeypatch.setattr(repo_policy_data, "_user_root", lambda: tmp_path / "user-root")
    context = make_context(tmp_path, number=13)

    code = repo_policy_data.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert "invalid JSON" in captured.err
    assert "--- upstream workaround staleness ---" in captured.out


def test_the_step_keeps_checking_after_a_rule_cannot_read_a_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A file the tree will not hand over fails its own rule, not the whole step."""
    _clean_tree(tmp_path)
    read = Tree.text

    def failing_text(tree: Tree, path: str) -> str:
        """Fail one rule's read the way an unreadable file would."""
        if path == _RELEASE_AGES:
            raise TreeError(f"{path}: cannot be read: permission denied")
        return read(tree, path)

    _stub_children(monkeypatch)
    monkeypatch.setattr(Tree, "text", failing_text)
    monkeypatch.setattr(repo_policy_data, "_user_root", lambda: tmp_path / "user-root")
    context = make_context(tmp_path, number=13)

    code = repo_policy_data.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert (
        "check[13 Repository policy (data-driven)]: error: src/nucleus_check/release-ages.json: cannot be "
        "read: permission denied\n" in captured.err
    )
    assert "--- upstream workaround staleness ---" in captured.out
    assert captured.err.endswith(
        "check[13 Repository policy (data-driven)]: error: repository policy (data-driven) check failed\n"
    )
