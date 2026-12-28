"""Tests that the completion generator renders the single completion file and inventory."""

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from nucleus.core.cli import ROOT_OPTIONS, CommandSpec, Option, Subcommand
from nucleus_check.completions import generate
from tests.scripts_support import capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[4]

"""The managed completion directory."""
_ZSH_DIR = _REPO_ROOT / "src/nucleus_check/completions/zsh"

"""The single generated zsh completion file's name."""
_ZSH_FILE = "_nucleus"

"""The committed CLI specification."""
_SPEC = _REPO_ROOT / "src/nucleus_check/completions/nucleus-cli-spec.json"

"""A subcommand description carrying quotes, a dollar sign, and an apostrophe."""
_METACHAR_DESCRIPTION = """Strip a file's "$HOME" metadata"""

"""Tests that need zsh skip when no zsh is on PATH."""
_NO_ZSH = pytest.mark.skipif(
    shutil.which("zsh") is None,
    reason="zsh is not on PATH",
)


def test_module_entry_point_checks_the_tracked_tree() -> None:
    """``python -m nucleus_check.completions.generate --check`` runs the check."""
    completed = capture(
        (sys.executable, "-m", "nucleus_check.completions.generate", "--check"),
        cwd=_REPO_ROOT,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output
    assert "all generated completion files match the tree" in output


def _completion_text(root: Path) -> str:
    """Return the rendered single completion file's text for ``root``."""
    rendered = generate.render_all(root)
    assert set(rendered) == {_ZSH_FILE}
    return rendered[_ZSH_FILE]


def test_render_reproduces_the_single_committed_file() -> None:
    """Regenerating emits exactly the bytes the tree carries, and no fewer."""
    text = _completion_text(_REPO_ROOT)
    assert (_ZSH_DIR / _ZSH_FILE).read_text(encoding="utf-8") == text
    committed = tuple(
        sorted(path.name for path in _ZSH_DIR.glob("_nucleus*") if path.is_file())
    )
    assert committed == (_ZSH_FILE,)


def test_generated_file_has_one_compdef_and_the_banner() -> None:
    """The single file opens with ``#compdef nucleus`` and the generated banner."""
    text = _completion_text(_REPO_ROOT)
    lines = text.splitlines()
    assert lines[0] == "#compdef nucleus"
    assert generate._BANNER in lines
    assert sum(1 for line in lines if line.startswith("#compdef")) == 1


def test_every_spec_command_has_one_function_and_one_dispatch_entry() -> None:
    """Every spec command is an embedded function and appears in the dispatcher list."""
    spec = json.loads(_SPEC.read_text(encoding="utf-8"))
    names = tuple(app["name"] for app in spec["apps"])
    text = _completion_text(_REPO_ROOT)
    for name in names:
        assert text.count(f"_nucleus_{name}() {{") == 1
    match = re.search(r"^_nucleus_commands=\(([^)]*)\)$", text, re.MULTILINE)
    assert match is not None
    assert tuple(match.group(1).split()) == names
    assert "_describe -t commands 'nucleus command' _nucleus_commands" in text


def test_dispatcher_shifts_and_restores_words_and_current() -> None:
    """The dispatcher shifts before calling the body and restores both after it."""
    text = _completion_text(_REPO_ROOT)
    ordered = (
        "local -a _nucleus_root_flags",
        "_nucleus_root_flags=(",
        "local _nucleus_word=2",
        "while (( _nucleus_word < CURRENT )); do",
        "if (( _nucleus_word >= CURRENT )); then",
        "local _nucleus_command=$words[_nucleus_word]",
        '_nucleus_saved_words=("${words[@]}")',
        'words=("${words[@]:1}")',
        "(( CURRENT-- ))",
        "_nucleus_${_nucleus_command}",
        'words=("${_nucleus_saved_words[@]}")',
        "CURRENT=$_nucleus_saved_current",
    )
    lines = text.splitlines()
    positions = [lines.index(line) for line in ordered]
    assert positions == sorted(positions)


def test_check_passes_and_names_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The tree is current, so check mode reports success."""
    assert generate.main(("--check",)) == 0
    assert "all generated completion files match the tree" in capsys.readouterr().out


def _copy_tree(tmp_path: Path) -> Path:
    """Copy the committed spec, profile, and completions into a scratch root."""
    for relative in (
        "src/nucleus_check/completions/nucleus-cli-spec.json",
        "src/nucleus_utils/shell/profile.ps1.in",
    ):
        source = _REPO_ROOT / relative
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    zsh = tmp_path / "src/nucleus_check/completions/zsh"
    zsh.mkdir(parents=True)
    for path in _ZSH_DIR.iterdir():
        if path.is_file():
            (zsh / path.name).write_bytes(path.read_bytes())
    return tmp_path


def test_render_inventory_reproduces_the_profile_region() -> None:
    """Regenerating emits exactly the inventory bytes the profile carries."""
    profile = (_REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in").read_text(
        encoding="utf-8"
    )
    begin = profile.index(generate._INVENTORY_BEGIN) + len(generate._INVENTORY_BEGIN)
    end = profile.index(generate._INVENTORY_END)

    assert profile[begin:end] == "\n" + generate.render_inventory(_REPO_ROOT, "\n")


def test_check_reports_a_stale_flag_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A flag the spec does not imply fails check mode and names the profile."""
    root = _copy_tree(tmp_path)
    profile = root / "src/nucleus_utils/shell/profile.ps1.in"
    text = profile.read_text(encoding="utf-8")
    assert "'--ollama-profile'," in text
    profile.write_text(
        text.replace("'--ollama-profile',", "'--ollama-profile-retired',", 1),
        encoding="utf-8",
    )
    monkeypatch.setattr(generate, "_root", lambda: root)

    assert generate.main(("--check",)) == 1
    assert "flag inventory differs" in capsys.readouterr().err


def test_generate_refreshes_the_inventory_in_the_profile_line_endings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Generation rewrites the region and leaves the file's CRLF endings alone."""
    root = _copy_tree(tmp_path)
    profile = root / "src/nucleus_utils/shell/profile.ps1.in"
    stale = f"{generate._INVENTORY_BEGIN}\r\n# stale\r\n{generate._INVENTORY_END}\r\n"
    profile.write_bytes(stale.encode("utf-8"))
    monkeypatch.setattr(generate, "_root", lambda: root)

    assert generate.main(("generate",)) == 0
    refreshed = profile.read_bytes().decode("utf-8")
    assert "# stale" not in refreshed
    assert "$nucleusAiFlags = @(" in refreshed
    assert refreshed.count("\n") == refreshed.count("\r\n")


def test_generate_refuses_a_profile_without_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A profile that carries no region fails before any file is written."""
    root = _copy_tree(tmp_path)
    (root / "src/nucleus_utils/shell/profile.ps1.in").write_text(
        "# no region\n", encoding="utf-8"
    )
    (root / "src/nucleus_check/completions/zsh").rename(root / "zsh-arrived")
    monkeypatch.setattr(generate, "_root", lambda: root)

    with pytest.raises(ValueError, match="inventory markers not found"):
        generate.main(("generate",))
    assert not (root / "src/nucleus_check/completions/zsh").exists()


def test_check_reports_a_stale_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file whose bytes drifted is named and fails the check."""
    root = _copy_tree(tmp_path)
    (root / "src/nucleus_check/completions/zsh" / _ZSH_FILE).write_text(
        "drift\n", encoding="utf-8"
    )
    monkeypatch.setattr(generate, "_root", lambda: root)

    assert generate.main(("--check",)) == 1
    assert _ZSH_FILE in capsys.readouterr().err


def test_check_reports_a_file_the_generator_does_not_produce(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An extra per-command file in the managed directory is named as unproduced."""
    root = _copy_tree(tmp_path)
    (root / "src/nucleus_check/completions/zsh/_nucleus-orphan").write_text(
        "# stale\n", encoding="utf-8"
    )
    monkeypatch.setattr(generate, "_root", lambda: root)

    assert generate.main(("--check",)) == 1
    assert "_nucleus-orphan" in capsys.readouterr().err


def test_unknown_argument_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported flag exits 2 and says which one."""
    assert generate.main(("--nope",)) == 2
    assert "--nope" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("command", "source", "expected"),
    (
        (
            "update",
            "sections",
            "_call_program 'sections' nucleus update lockfile --list-sections",
        ),
        ("check", "steps", "_call_program 'steps' nucleus check --list-steps"),
        (
            "vm",
            "vm-ids",
            "_call_program 'vm-ids' nucleus vm list --json | jq -r '.[].id'",
        ),
        ("logs", "log-names", "_call_program 'log-names' nucleus logs --list-logs"),
        (
            "config",
            "config-keys",
            "_call_program 'config-keys' nucleus config list --json | jq -r 'keys[]'",
        ),
        (
            "cloud",
            "replicas",
            "_call_program 'replicas' nucleus cloud --list-replicas",
        ),
        (
            "ai",
            "profiles",
            (
                "_call_program 'profiles' nucleus ai list --json | "
                "jq -r '.profiles[]?.profile // empty'"
            ),
        ),
        (
            "svc",
            "endpoints",
            (
                "_call_program 'endpoints' nucleus svc endpoint --list-endpoints "
                '"$words[2]"'
            ),
        ),
    ),
)
def test_provider_actions_use_the_nucleus_command_word(
    command: str, source: str, expected: str
) -> None:
    """Every provider action calls the new ``nucleus <command>`` spelling."""
    action = generate.provider_action(command, source)
    assert action == expected
    assert "nucleus-" not in action


def test_dynamic_providers_emit_nucleus_command_word_calls() -> None:
    """Every dynamic provider calls ``nucleus <command>`` without shell redirection."""
    text = _completion_text(_REPO_ROOT)
    expected = (
        "_call_program 'sections' nucleus update lockfile --list-sections",
        "_call_program 'steps' nucleus check --list-steps",
        "_call_program 'steps' nucleus test --list-steps",
        "_call_program 'vm-ids' nucleus vm list --json | jq -r '.[].id'",
        "_call_program 'log-names' nucleus logs --list-logs",
        "_call_program 'config-keys' nucleus config list --json | jq -r 'keys[]'",
        "_call_program 'replicas' nucleus cloud --list-replicas",
        (
            "_call_program 'profiles' nucleus ai list --json | "
            "jq -r '.profiles[]?.profile // empty'"
        ),
        "_call_program 'endpoints' nucleus svc endpoint --list-endpoints \"$words[2]\"",
    )
    missing = tuple(provider for provider in expected if provider not in text)
    assert not missing, missing
    assert "2>/dev/null" not in text
    assert "|| true" not in text
    assert re.search(r"(?<![A-Za-z0-9_-])nucleus-[a-z][a-z0-9-]*", text) is None


def test_shared_service_helper_is_emitted_once_before_the_commands() -> None:
    """The service helper appears once and asks ``nucleus svc``."""
    text = _completion_text(_REPO_ROOT)
    assert text.count("_nucleus_svc_services() {") == 1
    helper = text.index("_nucleus_svc_services() {")
    assert helper < text.index("_nucleus_svc() {")
    assert "nucleus svc --list-services" in text
    assert "nucleus svc logs --json" in text
    assert "services.json" not in text


def test_escape_spec_text_escapes_zsh_metacharacters() -> None:
    """Escaping covers quotes, dollars, backslashes, backticks, and apostrophes."""
    assert generate.escape_spec_text("a'b\"c$d\\e`f") == "a'\\''b\\\"c\\$d\\\\e\\`f"


def _metacharacter_spec() -> CommandSpec:
    """Return a one-command live spec whose description carries metacharacters."""
    return CommandSpec(
        name="demo",
        summary="Metacharacter fixture.",
        description="Metacharacter fixture.",
        options=(
            Option(
                long="--mode",
                short=None,
                dest="mode",
                takes_value=False,
                help=_METACHAR_DESCRIPTION,
            ),
        ),
        subcommands=(
            Subcommand(
                name="run",
                summary=_METACHAR_DESCRIPTION,
                handler="run",
                options=(
                    Option(
                        long="--mode",
                        short=None,
                        dest="mode",
                        takes_value=False,
                        help=_METACHAR_DESCRIPTION,
                    ),
                ),
            ),
        ),
    )


def test_metacharacter_description_is_escaped_in_generated_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A description with shell metacharacters appears escaped, not raw."""
    monkeypatch.setattr(generate, "live_specs", lambda root: (_metacharacter_spec(),))
    text = _completion_text(tmp_path)
    assert generate.escape_spec_text(_METACHAR_DESCRIPTION) in text
    assert _METACHAR_DESCRIPTION not in text


@_NO_ZSH
def test_metacharacter_description_file_passes_zsh_syntax(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The generated file with a metacharacter description parses under ``zsh -n``."""
    zsh = require_tool("zsh")
    monkeypatch.setattr(generate, "live_specs", lambda root: (_metacharacter_spec(),))
    path = tmp_path / _ZSH_FILE
    path.write_text(_completion_text(tmp_path), encoding="utf-8")
    completed = capture((zsh, "-f", "-n", str(path)), cwd=_REPO_ROOT)
    assert completed.returncode == 0, completed.stderr.strip()


def test_render_spec_carries_root_flags_from_the_shared_declaration() -> None:
    """The rendered spec rootFlags match the shared root options."""
    document = json.loads(generate.render_spec(_REPO_ROOT))
    root_flags = document["rootFlags"]
    assert [flag["long"] for flag in root_flags] == [
        option.long for option in ROOT_OPTIONS
    ]
    assert root_flags[0]["takesValue"] is False
    assert root_flags[0]["description"] == ROOT_OPTIONS[0].help


def test_completion_handles_root_flags_before_the_command() -> None:
    """The generated zsh completion skips root flags before resolving a command."""
    text = _completion_text(_REPO_ROOT)
    assert "_nucleus_root_flags=(" in text
    for option in ROOT_OPTIONS:
        assert option.long in text
    assert "_nucleus_word" in text
    assert "_nucleus_word < CURRENT" in text


@_NO_ZSH
def test_zsh_dispatcher_strips_leading_root_flags_before_the_command_body(
    tmp_path: Path,
) -> None:
    """The body sees the command at ``words[1]`` even after a leading root flag."""
    zsh = require_tool("zsh")
    text = (_ZSH_DIR / _ZSH_FILE).read_text(encoding="utf-8")
    script = (
        "_arguments() {\n"
        '  print -r -- "body:${words[1]}:${words[2]}:${#words}"\n'
        "  return 0\n"
        "}\n"
        "_describe() { return 0; }\n"
        "function _nucleus_test_runner() {\n"
        f"{text}\n"
        "}\n"
        "words=('nucleus' '--non-interactive' 'ai' 'sync' '')\n"
        "CURRENT=5\n"
        "_nucleus_test_runner\n"
    )
    path = tmp_path / "dispatch.zsh"
    path.write_text(script, encoding="utf-8")
    completed = capture((zsh, "-f", str(path)), cwd=_REPO_ROOT)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().splitlines() == ["body:ai:sync:3"]


def test_render_inventory_emits_the_root_flag_inventory() -> None:
    """The Python generated inventory includes the root flags array."""
    inventory = generate.render_inventory(_REPO_ROOT, "\n")
    assert "$nucleusRootFlags = @(" in inventory
    for option in ROOT_OPTIONS:
        assert f"'{option.long}'" in inventory


def test_check_reports_a_stale_root_flag_inventory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A drifted root flag in the profile fails check mode and names the profile."""
    root = _copy_tree(tmp_path)
    profile = root / "src/nucleus_utils/shell/profile.ps1.in"
    text = profile.read_text(encoding="utf-8")
    replacement = ROOT_OPTIONS[0].long + "-retired"
    assert f"'{ROOT_OPTIONS[0].long}'" in text
    profile.write_text(
        text.replace(f"'{ROOT_OPTIONS[0].long}'", f"'{replacement}'", 1),
        encoding="utf-8",
    )
    monkeypatch.setattr(generate, "_root", lambda: root)

    assert generate.main(("--check",)) == 1
    assert "flag inventory differs" in capsys.readouterr().err
