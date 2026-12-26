"""Tests that the completion generator renders the single completion file and inventory."""

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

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


def _write_spec(root: Path, document: object) -> Path:
    """Write a CLI spec under ``root`` and return its path."""
    path = root / "src/nucleus_check/completions/nucleus-cli-spec.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = document if isinstance(document, str) else json.dumps(document)
    path.write_text(text, encoding="utf-8")
    return path


def _provider_spec() -> dict[str, object]:
    """Return a one-command spec using every dynamic completion provider source."""
    return {
        "$schema": "./nucleus-cli-spec.schema.json",
        "apps": [
            {
                "name": "demo",
                "summary": "Provider coverage fixture.",
                "globalFlags": [],
                "subcommands": [
                    {
                        "name": "lockfile",
                        "description": "provider fixture",
                        "flags": [
                            {
                                "long": "--sections",
                                "takesValue": True,
                                "valueType": "string",
                                "valueSource": "sections",
                                "description": "s",
                            },
                            {
                                "long": "--steps",
                                "takesValue": True,
                                "valueType": "string",
                                "valueSource": "steps",
                                "description": "s",
                            },
                            {
                                "long": "--vm",
                                "takesValue": True,
                                "valueType": "string",
                                "valueSource": "vm-ids",
                                "description": "s",
                            },
                            {
                                "long": "--log",
                                "takesValue": True,
                                "valueType": "string",
                                "valueSource": "log-names",
                                "description": "s",
                            },
                            {
                                "long": "--config",
                                "takesValue": True,
                                "valueType": "string",
                                "valueSource": "config-keys",
                                "description": "s",
                            },
                            {
                                "long": "--replica",
                                "takesValue": True,
                                "valueType": "string",
                                "valueSource": "replicas",
                                "description": "s",
                            },
                            {
                                "long": "--profile",
                                "takesValue": True,
                                "valueType": "string",
                                "valueSource": "profiles",
                                "description": "s",
                            },
                        ],
                        "positionals": [
                            {
                                "name": "svc",
                                "valueSource": "services",
                                "description": "s",
                            },
                            {
                                "name": "ep",
                                "valueSource": "endpoints",
                                "description": "s",
                            },
                        ],
                    }
                ],
            },
            {
                "name": "other",
                "summary": "Second provider fixture.",
                "globalFlags": [
                    {
                        "long": "--svc",
                        "takesValue": True,
                        "valueType": "string",
                        "valueSource": "services",
                        "description": "s",
                    }
                ],
                "subcommands": [],
            },
        ],
    }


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
        "if (( CURRENT <= 2 )); then",
        "local _nucleus_command=$words[2]",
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
    assert "'--ai-profile'," in text
    profile.write_text(
        text.replace("'--ai-profile',", "'--ai-profile-retired',", 1), encoding="utf-8"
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


def test_a_missing_spec_is_an_error(tmp_path: Path) -> None:
    """A tree without the CLI spec fails loudly instead of discovering commands elsewhere."""
    with pytest.raises(ValueError, match="nucleus CLI spec not found"):
        generate.read_spec(tmp_path)


def test_an_unreadable_spec_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A spec that cannot be read is reported with its path."""
    spec = _write_spec(tmp_path, {"apps": [{"name": "demo"}]})
    original = Path.read_text

    def deny(self: Path, *args: str, **kwargs: str) -> str:
        """Fail only reads of the spec path to simulate a permission error."""
        if self == spec:
            raise PermissionError("denied")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny)
    with pytest.raises(OSError, match="cannot read nucleus CLI spec"):
        generate.read_spec(tmp_path)


def test_invalid_json_in_the_spec_is_an_error(tmp_path: Path) -> None:
    """Malformed JSON names the spec and the parse failure."""
    _write_spec(tmp_path, "{not json")
    with pytest.raises(ValueError, match="invalid JSON"):
        generate.read_spec(tmp_path)


def test_a_non_object_spec_is_an_error(tmp_path: Path) -> None:
    """A top-level array is not a spec object."""
    _write_spec(tmp_path, [])
    with pytest.raises(TypeError, match="expected a JSON object"):
        generate.read_spec(tmp_path)


def test_a_spec_without_an_apps_list_is_an_error(tmp_path: Path) -> None:
    """A spec object needs an ``apps`` list."""
    _write_spec(tmp_path, {})
    with pytest.raises(TypeError, match="'apps' must be a list"):
        generate.read_spec(tmp_path)


def test_an_empty_apps_list_is_an_error(tmp_path: Path) -> None:
    """An empty ``apps`` list leaves no commands and is rejected."""
    _write_spec(tmp_path, {"apps": []})
    with pytest.raises(ValueError, match="non-empty list"):
        generate.read_spec(tmp_path)


def test_an_app_entry_must_be_an_object_with_a_non_empty_string_name(
    tmp_path: Path,
) -> None:
    """Each app object needs a non-empty string name."""
    cases: tuple[tuple[object, type[Exception], str], ...] = (
        ("demo", TypeError, "every app must be an object"),
        ({}, TypeError, "string 'name'"),
        ({"name": 5}, TypeError, "string 'name'"),
        ({"name": ""}, ValueError, "non-empty 'name'"),
    )
    for app, error, message in cases:
        _write_spec(tmp_path, {"apps": [app]})
        with pytest.raises(error, match=message):
            generate.read_spec(tmp_path)


def test_duplicate_app_names_are_an_error(tmp_path: Path) -> None:
    """The same command name twice is rejected rather than silently merged."""
    _write_spec(tmp_path, {"apps": [{"name": "demo"}, {"name": "demo"}]})
    with pytest.raises(ValueError, match="duplicate app name 'demo'"):
        generate.read_spec(tmp_path)


def test_a_malformed_spec_raises_rather_than_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A spec whose shapes are wrong is an error, never a silent default."""
    root = _copy_tree(tmp_path)
    existing = (root / "src/nucleus_check/completions/zsh" / _ZSH_FILE).read_bytes()
    profile = root / "src/nucleus_utils/shell/profile.ps1.in"
    profile_before = profile.read_bytes()
    _write_spec(root, {"apps": "not-a-list"})
    monkeypatch.setattr(generate, "_root", lambda: root)

    with pytest.raises(TypeError, match="'apps' must be a list"):
        generate.main(("generate",))
    assert (
        root / "src/nucleus_check/completions/zsh" / _ZSH_FILE
    ).read_bytes() == existing
    assert profile.read_bytes() == profile_before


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
                "_call_program 'profiles' nucleus ai list --json 2>/dev/null | "
                "jq -r '.profiles[]?.profile // empty'"
            ),
        ),
        (
            "gc",
            "profiles",
            "_call_program 'profiles' nucleus gc --list-profiles 2>/dev/null || true",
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


def test_dynamic_providers_emit_nucleus_command_word_calls(tmp_path: Path) -> None:
    """The provider fixture wires every dynamic source through ``nucleus <command>``."""
    _write_spec(tmp_path, _provider_spec())
    text = _completion_text(tmp_path)
    expected = (
        "_call_program 'sections' nucleus demo lockfile --list-sections",
        "_call_program 'steps' nucleus demo --list-steps",
        "_call_program 'vm-ids' nucleus demo list --json | jq -r '.[].id'",
        "_call_program 'log-names' nucleus logs --list-logs",
        "_call_program 'config-keys' nucleus demo list --json | jq -r 'keys[]'",
        "_call_program 'replicas' nucleus demo --list-replicas",
        "_call_program 'profiles' nucleus demo --list-profiles 2>/dev/null || true",
        "_call_program 'endpoints' nucleus demo endpoint --list-endpoints \"$words[2]\"",
    )
    missing = tuple(provider for provider in expected if provider not in text)
    assert not missing, missing
    assert re.search(r"(?<![A-Za-z0-9_-])nucleus-[a-z][a-z0-9-]*", text) is None


def test_shared_service_helper_is_emitted_once_before_the_commands(
    tmp_path: Path,
) -> None:
    """The service helper appears once at top level and asks ``nucleus svc``."""
    _write_spec(tmp_path, _provider_spec())
    text = _completion_text(tmp_path)
    assert text.count("_nucleus_svc_services() {") == 1
    helper = text.index("_nucleus_svc_services() {")
    assert helper < text.index("_nucleus_demo() {")
    assert helper < text.index("_nucleus_other() {")
    assert "nucleus svc --list-services" in text
    assert "nucleus svc logs --json" in text
    assert "services.json" not in text


def test_escape_spec_text_escapes_zsh_metacharacters() -> None:
    """Escaping covers quotes, dollars, backslashes, backticks, and apostrophes."""
    assert generate.escape_spec_text("a'b\"c$d\\e`f") == "a'\\''b\\\"c\\$d\\\\e\\`f"


def test_metacharacter_description_is_escaped_in_generated_text(
    tmp_path: Path,
) -> None:
    """A description with shell metacharacters appears escaped, not raw."""
    spec = {
        "$schema": "./nucleus-cli-spec.schema.json",
        "apps": [
            {
                "name": "demo",
                "summary": "Metacharacter fixture.",
                "globalFlags": [],
                "subcommands": [
                    {
                        "name": "run",
                        "description": _METACHAR_DESCRIPTION,
                        "flags": [
                            {
                                "long": "--mode",
                                "takesValue": False,
                                "description": _METACHAR_DESCRIPTION,
                            }
                        ],
                        "positionals": [],
                    }
                ],
            }
        ],
    }
    _write_spec(tmp_path, spec)
    text = _completion_text(tmp_path)
    assert generate.escape_spec_text(_METACHAR_DESCRIPTION) in text
    assert _METACHAR_DESCRIPTION not in text


@_NO_ZSH
def test_metacharacter_description_file_passes_zsh_syntax(tmp_path: Path) -> None:
    """The generated file with a metacharacter description parses under ``zsh -n``."""
    zsh = require_tool("zsh")
    spec = {
        "$schema": "./nucleus-cli-spec.schema.json",
        "apps": [
            {
                "name": "demo",
                "summary": "Metacharacter fixture.",
                "globalFlags": [],
                "subcommands": [
                    {
                        "name": "run",
                        "description": _METACHAR_DESCRIPTION,
                        "flags": [
                            {
                                "long": "--mode",
                                "takesValue": False,
                                "description": _METACHAR_DESCRIPTION,
                            }
                        ],
                        "positionals": [],
                    }
                ],
            }
        ],
    }
    _write_spec(tmp_path, spec)
    path = tmp_path / _ZSH_FILE
    path.write_text(_completion_text(tmp_path), encoding="utf-8")
    completed = capture((zsh, "-f", "-n", str(path)), cwd=_REPO_ROOT)
    assert completed.returncode == 0, completed.stderr.strip()
