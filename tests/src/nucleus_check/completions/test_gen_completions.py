"""Behavioral tests for the completions generator and its committed outputs.

The generator owns the single zsh completion file under
``src/nucleus_check/completions/zsh`` and the flag inventory inside
``src/nucleus_utils/shell/profile.ps1.in``. These tests pin check-mode idempotency,
command coverage, dynamic provider wiring, the spec-driven flags and
subcommands, shell-metacharacter escaping, flag parity, subcommand lists against
the CLI spec, and the fixture-driven failure modes.
"""

import json
import re
import shutil
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import store
from nucleus.core.cli import ROOT_OPTIONS, CommandSpec, Option, Positional, Subcommand
from nucleus_check.completions import generate
from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The managed zsh completion directory."""
_COMPLETIONS_DIR = REPO_ROOT / "src/nucleus_check/completions/zsh"

"""The single generated zsh completion file."""
_NUCLEUS_ZSH = _COMPLETIONS_DIR / "_nucleus"

"""The committed nucleus command manifest."""
_MANIFEST = REPO_ROOT / "src/nucleus_check/completions/nucleus-apps.json"

"""The committed CLI specification."""
_SPEC = REPO_ROOT / "src/nucleus_check/completions/nucleus-cli-spec.json"

"""The PowerShell profile template carrying the generated inventory."""
_PROFILE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"

"""The minimal profile markers the fixture generator rewrites."""
_PROFILE_MARKERS = (
    "# --- BEGIN GENERATED completer flag inventory ---\n# --- END GENERATED ---\n"
)

"""A subcommand description carrying quotes, a dollar sign, and an apostrophe."""
_METACHAR_DESCRIPTION = """Strip a file's "$HOME" metadata"""

"""Tests that need zsh skip when no zsh is on PATH."""
_NO_ZSH = pytest.mark.skipif(
    shutil.which("zsh") is None,
    reason="zsh is not on PATH",
)

"""Tests that need Nix skip Windows, where Nix is unavailable."""
_NO_NIX_WINDOWS = pytest.mark.skipif(
    sys.platform == "win32", reason="Nix is unavailable on Windows"
)

"""The two platforms the static command map resolves ``apply`` differently on."""
_STATIC_MAP_PLATFORMS = ("darwin", "win32")


def _json_document(path: Path) -> dict[str, object]:
    """Parse a JSON object file and return it with string keys."""
    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AssertionError(f"{path}: cannot read JSON: {error}") from error
    if not isinstance(parsed, dict):
        raise TypeError(f"{path}: expected a JSON object")
    document: dict[str, object] = {}
    for key, value in parsed.items():
        if not isinstance(key, str):
            raise TypeError(f"{path}: expected string keys, got {key!r}")
        document[key] = value
    return document


def _manifest_commands() -> tuple[str, ...]:
    """Return the commands the committed manifest lists, failing when empty."""
    detail = (
        "gen-completions: read nucleus command manifest: could not read nucleus "
        "command list from src/nucleus_check/completions/nucleus-apps.json"
    )
    try:
        document = _json_document(_MANIFEST)
    except (AssertionError, TypeError) as error:
        raise AssertionError(f"{detail}: {error}") from error
    raw = document.get("commands")
    if not isinstance(raw, list):
        raise TypeError(detail)
    commands: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise TypeError(f"{detail}: non-string command {item!r}")
        if item:
            commands.append(item)
    if not commands:
        raise AssertionError(detail)
    return tuple(commands)


def _spec_subcommand_labels(command: str) -> tuple[str, ...]:
    """Return one command's spec subcommand names, sorted as C-locale lines."""
    document = _json_document(_SPEC)
    apps_value = document.get("apps")
    if not isinstance(apps_value, list):
        raise TypeError(f"{_SPEC}: 'apps' must be a list")
    labels: list[str] = []
    for raw_app in apps_value:
        if not isinstance(raw_app, dict):
            continue
        if raw_app.get("name") != command:
            continue
        subcommands = raw_app.get("subcommands")
        if not isinstance(subcommands, list):
            continue
        for raw_subcommand in subcommands:
            if not isinstance(raw_subcommand, dict):
                continue
            name = raw_subcommand.get("name")
            if isinstance(name, str):
                labels.append(name)
    return tuple(sorted(labels))


def _write(path: Path, content: str) -> None:
    """Write UTF-8 text with LF line endings, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _run_generator(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    arguments: Sequence[str] = (),
) -> int:
    """Run the generator against ``root`` and return its exit status."""
    monkeypatch.setattr(generate, "_root", lambda: root)
    return generate.main(tuple(arguments))


def _contains_word(text: str, word: str) -> bool:
    """Return whether ``word`` occurs as a whole word, as ``grep -w`` matches."""
    return (
        re.search(
            rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])",
            text,
        )
        is not None
    )


def _nucleus_text() -> str:
    """Return the committed single zsh completion file's text."""
    return _NUCLEUS_ZSH.read_text(encoding="utf-8")


def _command_body(text: str, command: str) -> str:
    """Return one embedded completion function's lines, empty when absent."""
    header = f"_nucleus_{command}() {{"
    body: list[str] = []
    inside = False
    closed = False
    for line in text.splitlines():
        if not inside:
            if line == header:
                inside = True
            continue
        if line == "}":
            closed = True
            break
        body.append(line)
    return "\n".join(body) if inside and closed else ""


def _command_completion(command: str) -> str:
    """Return the embedded completion body for ``command``."""
    return _command_body(_nucleus_text(), command)


def _spec_command_names() -> tuple[str, ...]:
    """Return the command names the committed CLI spec lists, in spec order."""
    document = _json_document(_SPEC)
    raw = document.get("apps")
    if not isinstance(raw, list):
        raise TypeError(f"{_SPEC}: 'apps' must be a list")
    names: list[str] = []
    for app in raw:
        if not isinstance(app, dict):
            continue
        name = app.get("name")
        if isinstance(name, str) and name:
            names.append(name)
    if not names:
        raise AssertionError(f"{_SPEC}: no command names")
    return tuple(names)


def _generated_zsh_paths() -> tuple[Path, ...]:
    """Return the single generated completion file."""
    return (_NUCLEUS_ZSH,)


@_NO_NIX_WINDOWS
def test_nucleus_command_manifest_matches_flake_derivation() -> None:
    """The committed manifest equals the path built from ``./src#nucleus-apps``."""
    nix = require_tool("nix")
    completed = capture(
        (nix, "build", "--no-link", "--print-out-paths", "./src#nucleus-apps"),
        cwd=REPO_ROOT,
    )
    detail = (
        "gen-completions: nucleus command manifest matches flake derivation: "
        "manifest differs from ./src#nucleus-apps"
    )
    assert completed.returncode == 0, f"{detail}: {completed.stderr.strip()}"
    output_path = completed.stdout.strip()
    assert output_path, f"{detail}: nix printed no output path"
    built = Path(output_path)
    assert built.is_file(), f"{detail}: {built} is not a file"
    assert built.read_bytes() == _MANIFEST.read_bytes(), detail


def test_regeneration_via_check_is_byte_identical(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Check mode exits 0 only when every generated region matches byte for byte."""
    code = _run_generator(monkeypatch, REPO_ROOT, ("--check",))
    captured = capsys.readouterr()
    assert code == 0, (
        "gen-completions: idempotency via --check: regenerated output differs "
        f"from the tracked tree: {captured.out}{captured.err}"
    )


def test_every_spec_command_has_an_embedded_completion_function() -> None:
    """Every spec command has one ``_nucleus_<command>()`` function in ``_nucleus``."""
    text = _nucleus_text()
    failures: list[str] = []
    for command in _spec_command_names():
        if text.count(f"_nucleus_{command}() {{") != 1:
            failures.append(
                "gen-completions: coverage: missing "
                f"src/nucleus_check/completions/zsh/_nucleus function _nucleus_{command}()"
            )
    assert not failures, "\n".join(failures)


def test_only_the_single_nucleus_completion_file_is_committed() -> None:
    """The managed zsh directory carries only the single ``_nucleus`` file."""
    names = tuple(
        sorted(
            path.name for path in _COMPLETIONS_DIR.glob("_nucleus*") if path.is_file()
        )
    )
    assert names == ("_nucleus",), names


def test_generated_files_have_headers() -> None:
    """The generated zsh file carries the GENERATED banner."""
    failures: list[str] = []
    for path in _generated_zsh_paths():
        text = path.read_text(encoding="utf-8")
        if not any(
            line.startswith("# GENERATED by nucleus_check.completions.generate")
            for line in text.splitlines()
        ):
            failures.append(
                f"gen-completions: generated header: {path.name} lacks GENERATED header"
            )
    assert not failures, "\n".join(failures)


@_NO_ZSH
def test_generated_files_pass_zsh_syntax() -> None:
    """The generated zsh file parses under ``zsh -n``."""
    zsh = require_tool("zsh")
    failures: list[str] = []
    for path in _generated_zsh_paths():
        completed = capture((zsh, "-f", "-n", str(path)), cwd=REPO_ROOT)
        if completed.returncode != 0:
            failures.append(
                f"gen-completions: zsh -n: {path.name} syntax error: "
                f"{completed.stderr.strip()}"
            )
    assert not failures, "\n".join(failures)


def test_generated_completion_uses_nucleus_command_word_for_every_provider() -> None:
    """No old ``nucleus-<command>`` executable spelling or provider call remains."""
    text = _nucleus_text()
    old = re.findall(r"(?<![A-Za-z0-9_-])nucleus-[a-z][a-z0-9-]*", text)
    assert not old, old
    providers = [line.strip() for line in text.splitlines() if "_call_program" in line]
    assert providers
    wrong = [
        line
        for line in providers
        if re.search(r"_call_program '[^']*' nucleus [a-z]", line) is None
    ]
    assert not wrong, wrong


def test_update_lockfile_sections_dynamic_wiring() -> None:
    """The update completion completes lockfile sections through the CLI."""
    text = _nucleus_text()
    wired = (
        "_call_program 'sections' nucleus update lockfile --list-sections" in text
        and re.search(
            r"--sections(\[[^]]*\])?:sections( name)?:->sections",
            text,
        )
        is not None
    )
    assert wired, (
        "gen-completions: update lockfile --sections wiring: missing "
        "_call_program/->sections or wrong provider command"
    )


def test_svc_endpoint_has_two_independent_dynamic_providers() -> None:
    """The svc endpoint completion completes services and endpoints separately."""
    text = _nucleus_text()
    wired = (
        "1:service:_nucleus_svc_services" in text
        and "2:name:->endpoints" in text
        and re.search(r"^\s*endpoints\)$", text, re.MULTILINE) is not None
        and re.search(
            r"_call_program .*endpoints.*nucleus svc endpoint --list-endpoints",
            text,
        )
        is not None
    )
    assert wired, (
        "gen-completions: svc endpoint dual providers: missing service/endpoints wiring"
    )


def test_steps_provider_wired_for_check_and_test() -> None:
    """Both check and test complete ``--only-steps`` from their steps provider."""
    check_body = _command_completion("check")
    test_body = _command_completion("test")
    wired = (
        "--only-steps" in check_body
        and "->steps" in check_body
        and "_call_program 'steps' nucleus check --list-steps" in check_body
        and "--only-steps" in test_body
        and "->steps" in test_body
        and "_call_program 'steps' nucleus test --list-steps" in test_body
    )
    assert wired, (
        "gen-completions: steps provider wiring: "
        "missing --only-steps ->steps or steps handler"
    )


def test_services_provider_uses_cli_not_services_json() -> None:
    """The svc service completion asks the CLI, not ``services.json``."""
    text = _nucleus_text()
    assert "nucleus svc --list-services" in text
    assert "nucleus svc logs --json" in text
    assert text.count("_nucleus_svc_services() {") == 1
    assert "services.json" not in text, (
        "gen-completions: services provider source: "
        "services.json still referenced or CLI call missing"
    )


def test_bootstrap_verbose_completion_covers_command_and_deps() -> None:
    """Bootstrap completion offers boolean --verbose on the command and deps."""
    bootstrap_text = _command_completion("bootstrap")
    option = "--verbose[Stream child output while bootstrapping (concise by default).]"
    assert bootstrap_text.count(option) == 2


def test_spec_driven_flags_and_subcommands_are_present() -> None:
    """Key spec flags and subcommands appear and no tool-internal flags leak."""
    text = _nucleus_text()
    apply_text = _command_completion("apply")
    test_text = _command_completion("test")
    utils_text = _command_completion("utils")
    config_text = _command_completion("config")
    leaked_internal = (
        re.search(
            r"'--(arg|argjson|max-time|contimeout|import|all)(\[|:|')",
            text,
        )
        is not None
    )
    present = (
        "--no-ai-sync" in apply_text
        and "--verbose" in apply_text
        and "health-check" in apply_text
        and "audit-store" in apply_text
        and "status" in apply_text
        and re.search(r"'\{\-q,--quiet\}|--quiet", test_text) is not None
        and "--verbose" not in test_text
        and "--fail-fast" in test_text
        and "--only-steps" in test_text
        and "--help" in utils_text
        and "--rm-bak" in utils_text
        and re.search(r"--(arg|argjson)", config_text) is None
        and not leaked_internal
    )
    assert present, (
        "gen-completions: flag extraction: "
        "flag set deviates from the authoritative table"
    )


def test_merged_subcommands_covered_by_parent_completions() -> None:
    """Each merged parent completion enumerates its subcommands, without repair."""
    groups = (
        ("check", ("packer", "sh", "pwsh")),
        ("gc", ("cleanup-nix", "logs", "preferences")),
        ("apply", ("health-check", "audit-store")),
        ("cloud", ("setup", "reset", "sync", "status", "restart")),
        ("update", ("update", "lockfile")),
        (
            "packages",
            (
                "init-rustup",
                "install-bun-packages",
                "install-cargo-binstall-packages",
                "install-pi-packages",
                "install-pwsh-module",
                "install-uv-tools",
                "install-vagrant-plugins",
                "sync-rv",
                "update-nix-index",
                "verify-archiving-stack",
            ),
        ),
    )
    failures: list[str] = []
    for label, words in groups:
        text = _command_completion(label)
        for word in words:
            if not _contains_word(text, word):
                failures.append(f"gen-completions: subcommand: {label} missing {word}")
    cloud_text = _command_completion("cloud")
    if _contains_word(cloud_text, "repair"):
        failures.append(
            "gen-completions: subcommand: cloud still offers the deleted repair"
        )
    assert not failures, "\n".join(failures)


def test_nucleus_dispatcher_lists_commands() -> None:
    """The ``_nucleus`` dispatcher completes ``nucleus <TAB>`` with the spec commands."""
    text = _nucleus_text()
    lines = text.splitlines()
    decorated = bool(lines) and lines[0] == "#compdef nucleus"
    match = re.search(r"^_nucleus_commands=\(([^)]*)\)$", text, re.MULTILINE)
    listed = (
        match is not None and tuple(match.group(1).split()) == _spec_command_names()
    )
    describes = "_describe -t commands 'nucleus command' _nucleus_commands" in text
    assert decorated and listed and describes, (
        "gen-completions: _nucleus dispatcher: "
        "missing #compdef nucleus, command list, or _describe"
    )


def test_root_completion_flags_match_the_shared_declaration() -> None:
    """The spec, zsh dispatch, and profile inventory carry the same root flags."""
    document = _json_document(_SPEC)
    root_flags = document.get("rootFlags")
    assert isinstance(root_flags, list)
    assert [flag["long"] for flag in root_flags] == [
        option.long for option in ROOT_OPTIONS
    ]
    text = _nucleus_text()
    assert "_nucleus_root_flags=(" in text
    for option in ROOT_OPTIONS:
        assert option.long in text
    profile = _PROFILE.read_text(encoding="utf-8")
    assert "$nucleusRootFlags = @(" in profile
    for option in ROOT_OPTIONS:
        assert f"'{option.long}'" in profile


def _metacharacter_spec() -> CommandSpec:
    """Return a live spec whose subcommand summary has shell metacharacters."""
    return CommandSpec(
        name="utils",
        summary="Grouped nucleus user utilities.",
        description="Grouped nucleus user utilities.",
        options=(Option("--help", "-h", "help", False, help="Show usage"),),
        subcommands=(
            Subcommand(
                name="optimize-pdf",
                summary=_METACHAR_DESCRIPTION,
                handler="optimize-pdf",
            ),
        ),
    )


def _write_metacharacter_fixture(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Write the profile markers and install the metacharacter live spec."""
    _write(root / "src/nucleus_utils/shell/profile.ps1.in", _PROFILE_MARKERS)
    monkeypatch.setattr(generate, "live_specs", lambda source: (_metacharacter_spec(),))


def _generate_metacharacter_fixture(
    monkeypatch: pytest.MonkeyPatch, root: Path
) -> Path:
    """Generate the metacharacter fixture repository and return its output file."""
    _write_metacharacter_fixture(monkeypatch, root)
    code = _run_generator(monkeypatch, root, ())
    assert code == 0, (
        "gen-completions: metacharacters in a subcommand description: "
        f"generator exited {code} against the stub repo root"
    )
    return root / "src/nucleus_check/completions/zsh/_nucleus"


def test_metacharacter_description_generates_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A description with shell metacharacters generates without error."""
    output = _generate_metacharacter_fixture(monkeypatch, tmp_path / "repo")
    assert output.is_file(), (
        "gen-completions: metacharacters in a subcommand description: "
        f"generator did not write {output}"
    )


def _decode_generated_description(zsh: str, path: Path) -> str | None:
    """Decode the first subcommand description the generated file declares."""
    text = path.read_text(encoding="utf-8")
    if "1:subcommand:->subcmd" in text:
        block: list[str] = []
        inside = False
        for line in text.splitlines():
            if not inside:
                if "_subcmds=(" in line:
                    inside = True
                    block.append(line)
                continue
            block.append(line)
            if re.match(r"^\s*\)", line):
                break
        if not block:
            return None
        completed = capture(
            (
                zsh,
                "-f",
                "-c",
                (
                    'typeset -a _subcmds; eval "$(cat)"; '
                    'printf "%s\\n" "${_subcmds[1]#*:}"'
                ),
            ),
            cwd=REPO_ROOT,
            input_text="\n".join(block) + "\n",
        )
    else:
        spec_line: str | None = None
        for line in text.splitlines():
            match = re.search(r"'1:subcommand:.*'", line)
            if match is not None:
                spec_line = match.group(0)
                break
        if spec_line is None:
            return None
        script = (
            '  eval "spec=$(cat)"\n'
            '  action="${spec#*:*:}"\n'
            '  eval "ws=( ${action[3,-3]} )"\n'
            '  printf "%s\\n" "${ws[2]}"\n'
        )
        completed = capture(
            (zsh, "-f", "-c", script),
            cwd=REPO_ROOT,
            input_text=spec_line + "\n",
        )
    if completed.returncode != 0:
        return None
    return completed.stdout.rstrip("\n")


@_NO_ZSH
def test_metacharacter_description_survives_quoting_layers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shell metacharacters stay valid zsh and round-trip to the exact text."""
    zsh = require_tool("zsh")
    output = _generate_metacharacter_fixture(monkeypatch, tmp_path / "repo")
    failures: list[str] = []
    syntax = capture((zsh, "-f", "-n", str(output)), cwd=REPO_ROOT)
    if syntax.returncode != 0:
        failures.append(
            f"gen-completions: metacharacter syntax: generated {output} fails "
            f"zsh -n: {syntax.stderr.strip()}"
        )
    decoded = _decode_generated_description(zsh, output)
    if decoded != _METACHAR_DESCRIPTION:
        failures.append(
            "gen-completions: metacharacter round-trip: "
            f"expected '{_METACHAR_DESCRIPTION}', got '{decoded or ''}'"
        )
    assert not failures, "\n".join(failures)


def test_every_referenced_flag_inventory_is_defined() -> None:
    """Every ``$nucleus*Flags`` the profile references is defined in it."""
    text = _PROFILE.read_text(encoding="utf-8")
    refs = tuple(sorted(set(re.findall(r"[$]nucleus[A-Za-z0-9]*Flags", text))))
    undefined = tuple(
        ref
        for ref in refs
        if re.search(
            rf"^\${re.escape(ref.removeprefix('$'))}\s*=",
            text,
            re.MULTILINE,
        )
        is None
    )
    detail = (
        " ".join(undefined) if undefined else "<no $nucleus*Flags references found>"
    )
    assert refs and not undefined, (
        "profile.ps1.in: referenced flag inventories: nothing defines: " + detail
    )


def test_completer_targets_match_the_canonical_command_set() -> None:
    """Every profile completer targets a nucleus app in the manifest."""
    text = _PROFILE.read_text(encoding="utf-8")
    targets = tuple(
        sorted(
            {
                match.group(1)
                for match in re.finditer(
                    r"^Register-ArgumentCompleter -CommandName ([^\s]+)",
                    text,
                    re.MULTILINE,
                )
            }
        )
    )
    expected = tuple(sorted(_manifest_commands()))
    extra = sorted(set(targets) - set(expected))
    missing = sorted(set(expected) - set(targets))
    assert targets == expected, (
        "profile.ps1.in: completer targets: "
        f"extra: {' '.join(extra)} |missing: {' '.join(missing)}"
    )


def test_nucleus_utils_flag_set_agrees_across_pwsh_and_zsh() -> None:
    """The PowerShell inventory and zsh completion carry the same utils flags."""
    lines = _PROFILE.read_text(encoding="utf-8").splitlines()
    start = next(
        (
            index
            for index, line in enumerate(lines)
            if line.startswith("$nucleusUtilsFlags = @(")
        ),
        -1,
    )
    if start < 0:
        ps_block = ""
    else:
        end = next(
            (
                index
                for index in range(start, len(lines))
                if lines[index].startswith(")")
            ),
            len(lines) - 1,
        )
        ps_block = "\n".join(lines[start : end + 1])
    ps_flags = tuple(
        sorted(set(re.findall(r"--[a-z][a-z0-9-]*", ps_block.replace("'", ""))))
    )
    zsh_text = _command_completion("utils")
    zsh_flags = tuple(sorted(set(re.findall(r"--[a-z][a-z0-9-]*", zsh_text))))
    pwsh_only = " ".join(sorted(set(ps_flags) - set(zsh_flags)))
    zsh_only = " ".join(sorted(set(zsh_flags) - set(ps_flags)))
    assert ps_flags and ps_flags == zsh_flags, (
        "gen-completions: nucleus utils pwsh/zsh flag parity: "
        f"pwsh-only: {pwsh_only}|zsh-only: {zsh_only}"
    )


def _tree_snapshot(root: Path) -> dict[str, tuple[int, int, int, int]]:
    """Return each file's inode, mtime, ctime, and size under ``root``."""
    snapshot: dict[str, tuple[int, int, int, int]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        status = path.stat()
        snapshot[path.relative_to(REPO_ROOT).as_posix()] = (
            status.st_ino,
            status.st_mtime_ns,
            status.st_ctime_ns,
            status.st_size,
        )
    return snapshot


@pytest.fixture(scope="module", autouse=True)
def _tracked_tree_untouched() -> Iterator[None]:
    """Assert the module run leaves the tracked completions tree untouched."""
    tree = REPO_ROOT / "src/nucleus_check/completions"
    before = _tree_snapshot(tree)
    yield
    after = _tree_snapshot(tree)
    rewritten = sorted(
        name for name in before.keys() & after.keys() if before[name] != after[name]
    )
    deleted = sorted(before.keys() - after.keys())
    assert not rewritten and not deleted, (
        "gen-completions: suite left the tracked completions tree untouched: "
        "files rewritten during the run: "
        f"{' '.join(rewritten) or 'none'}|files deleted during the run: "
        f"{' '.join(deleted) or 'none'}"
    )


def test_check_leaves_the_tracked_completions_tree_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check mode rewrites no tracked file and deletes none, even identically."""
    tree = REPO_ROOT / "src/nucleus_check/completions"
    before = _tree_snapshot(tree)
    _run_generator(monkeypatch, REPO_ROOT, ("--check",))
    after = _tree_snapshot(tree)
    rewritten = sorted(
        name for name in before.keys() & after.keys() if before[name] != after[name]
    )
    deleted = sorted(before.keys() - after.keys())
    assert not rewritten and not deleted, (
        "gen-completions: tracked tree untouched: "
        "files rewritten during the run: "
        f"{' '.join(rewritten) or 'none'}|files deleted during the run: "
        f"{' '.join(deleted) or 'none'}"
    )


def _completion_subcommand_labels(text: str) -> tuple[str, ...]:
    """Return the top-level subcommand labels from a generated command body."""
    if "1:subcommand:->subcmd" in text:
        collected: list[str] = []
        inside = False
        for line in text.splitlines():
            if not inside:
                if "_subcmds=(" in line:
                    inside = True
                continue
            if re.match(r"^\s*\)", line):
                break
            collected.append(line)
        labels: set[str] = set()
        for line in collected:
            for match in re.finditer(r"'([a-z][a-z0-9-]*):", line):
                labels.add(match.group(1))
        return tuple(sorted(labels))
    labels = set()
    for line in text.splitlines():
        match = re.match(r"^\s*'1:subcommand:\(\((.*)\)\)'.*$", line)
        if match is None:
            continue
        body = re.sub(r'"[^"]*"', "", match.group(1))
        for token in body.split():
            if re.fullmatch(r"[a-z][a-z0-9-]*", token):
                labels.add(token)
    return tuple(sorted(labels))


def _profile_subcommand_labels(command: str) -> tuple[str, ...]:
    """Return the labels of the profile's hand-kept ``$nucleus<Cmd>Commands`` array."""
    pascal = command[:1].upper() + command[1:]
    variable = f"nucleus{pascal}Commands"
    labels: list[str] = []
    for line in _PROFILE.read_text(encoding="utf-8").splitlines():
        if f"${variable} = @(" not in line:
            continue
        labels.extend(match.group(1) for match in re.finditer(r"'([^']+)'", line))
    return tuple(labels)


def _subcommand_diff(
    expected: Sequence[str],
    actual: Sequence[str],
    direction: str = "both",
) -> tuple[str, ...]:
    """Return the sorted one-sided labels in ``expected`` or ``actual``."""
    missing = tuple(sorted(set(expected) - set(actual)))
    surplus = tuple(sorted(set(actual) - set(expected)))
    if direction == "missing":
        return missing
    if direction == "surplus":
        return surplus
    if direction == "both":
        return (*missing, *surplus)
    raise ValueError(f"unknown direction {direction}")


def test_subcommand_diff_reports_each_direction() -> None:
    """The diff helper returns nothing for equal lists and names one-sided labels."""
    assert _subcommand_diff(("a", "b"), ("b", "a")) == ()
    assert _subcommand_diff(("a", "b"), ("a", "b", "c")) == ("c",)
    assert _subcommand_diff(("a", "b"), ("a", "b", "c"), "surplus") == ("c",)
    assert _subcommand_diff(("a", "b", "c"), ("a", "b"), "missing") == ("c",)
    assert _subcommand_diff((), ()) == ()


def test_subcommand_diff_rejects_an_unknown_direction() -> None:
    """An unknown direction is an error rather than a mixed comparison."""
    with pytest.raises(ValueError, match="unknown direction sideways"):
        _subcommand_diff(("a",), ("b",), "sideways")


@pytest.mark.parametrize(
    "command", ("vm", "utils", "config", "gc", "svc", "logs", "packages")
)
def test_ported_command_subcommand_lists_match(command: str) -> None:
    """The spec, generated zsh completion, and profile list the same subcommands."""
    spec = "\n".join(_spec_subcommand_labels(command))
    zsh = "\n".join(_completion_subcommand_labels(_command_completion(command)))
    profile = "\n".join(sorted(_profile_subcommand_labels(command)))
    detail = (
        f"spec: [{' '.join(spec.splitlines())}]|"
        f"zsh: [{' '.join(zsh.splitlines())}]|"
        "profile.ps1.in: "
        f"[{' '.join(profile.splitlines())}]"
    )
    assert spec and spec == zsh and zsh == profile, (
        f"gen-completions: {command} subcommand lists: {detail}"
    )


def _provider_option(long: str, source: str, choices: tuple[str, ...] = ()) -> Option:
    """Return one fixture option carrying a dynamic completion source."""
    return Option(
        long=long,
        short=None,
        dest=long.removeprefix("--").replace("-", "_"),
        takes_value=True,
        choices=choices,
        help="s",
        value_type="string",
        value_source=source,
    )


def _write_provider_fixture(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write the profile markers, install the provider live spec, and return output path."""
    _write(root / "src/nucleus_utils/shell/profile.ps1.in", _PROFILE_MARKERS)
    lockfile = Subcommand(
        name="lockfile",
        summary="provider fixture",
        handler="lockfile",
        options=(
            _provider_option("--sections", "sections"),
            _provider_option("--steps", "steps"),
            _provider_option("--vm", "vm-ids"),
            _provider_option("--log", "log-names"),
            _provider_option("--config", "config-keys"),
            _provider_option("--replica", "replicas"),
            _provider_option("--profile", "profiles"),
            _provider_option("--verdict", "verdicts", ("ok", "bad")),
        ),
        positionals=(
            Positional(name="svc", help="s", value_source="services"),
            Positional(name="endpoint", help="s", value_source="endpoints"),
        ),
    )
    spec = CommandSpec(
        name="prov",
        summary="Provider coverage fixture.",
        description="Provider coverage fixture.",
        subcommands=(lockfile,),
    )
    monkeypatch.setattr(generate, "live_specs", lambda source: (spec,))
    return root / "src/nucleus_check/completions/zsh/_nucleus"


def test_schema_value_source_tokens_have_generator_arms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every schema valueSource token has a representative generator arm."""
    root = tmp_path / "repo"
    output = _write_provider_fixture(root, monkeypatch)
    code = _run_generator(monkeypatch, root, ())
    assert code == 0 and output.is_file(), (
        "gen-completions: schema valueSource generator arms: "
        f"generator failed rc={code}"
    )
    text = output.read_text(encoding="utf-8")
    checks = (
        (
            "sections",
            "->sections" in text and "nucleus prov lockfile --list-sections" in text,
        ),
        ("steps", "->steps" in text and "nucleus prov --list-steps" in text),
        (
            "vm-ids",
            "->vm_ids" in text and "nucleus prov list --json" in text,
        ),
        (
            "log-names",
            "->log_names" in text and "nucleus logs --list-logs" in text,
        ),
        (
            "config-keys",
            "->config_keys" in text and "nucleus prov list --json" in text,
        ),
        (
            "replicas",
            "->replicas" in text and "nucleus prov --list-replicas" in text,
        ),
        (
            "profiles",
            "->profiles" in text
            and "_call_program 'profiles' nucleus prov --list-profiles" in text,
        ),
        ("verdicts", "(ok bad)" in text),
        ("services", "_nucleus_svc_services" in text),
        (
            "endpoints",
            "->endpoints" in text and "nucleus prov endpoint --list-endpoints" in text,
        ),
        (
            "no-old-names",
            re.search(r"(?<![A-Za-z0-9_-])nucleus-[a-z][a-z0-9-]*", text) is None,
        ),
    )
    missing = tuple(name for name, ok in checks if not ok)
    assert not missing, (
        "gen-completions: schema valueSource generator arms: "
        "one or more provider arms missing or invalid: " + ", ".join(missing)
    )


@_NO_ZSH
def test_schema_value_source_fixture_passes_zsh_syntax(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider fixture completion file parses under ``zsh -n``."""
    zsh = require_tool("zsh")
    root = tmp_path / "repo"
    output = _write_provider_fixture(root, monkeypatch)
    code = _run_generator(monkeypatch, root, ())
    assert code == 0 and output.is_file(), (
        "gen-completions: schema valueSource generator arms: "
        f"generator failed rc={code}"
    )
    completed = capture((zsh, "-f", "-n", str(output)), cwd=REPO_ROOT)
    assert completed.returncode == 0, (
        "gen-completions: schema valueSource generator arms: "
        "one or more provider arms missing or invalid: "
        f"zsh -n failed: {completed.stderr.strip()}"
    )


def test_extra_spec_command_fails_check_naming_the_single_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A temporary extra live spec makes check fail naming the generated file."""
    root = tmp_path / "repo"
    target = root / "src/nucleus_check/completions/zsh"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(_COMPLETIONS_DIR, target)
    profile = root / "src/nucleus_utils/shell/profile.ps1.in"
    profile.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_PROFILE, profile)
    original = generate.live_specs(root)
    extra = CommandSpec(
        name="zzz-extra-command",
        summary="Extra command.",
        description="Extra command.",
    )
    monkeypatch.setattr(generate, "live_specs", lambda source: (*original, extra))
    code = _run_generator(monkeypatch, root, ("--check",))
    captured = capsys.readouterr()
    output = captured.out + captured.err
    detail = f"rc={code} output={' | '.join(output.splitlines())}"
    assert code != 0 and "src/nucleus_check/completions/zsh/_nucleus" in output.replace(
        "\\", "/"
    ), f"gen-completions: extra spec command detection: {detail}"
    assert "_nucleus-zzz-extra-command" not in output, detail


def _static_command_names(
    monkeypatch: pytest.MonkeyPatch, modules: Mapping[str, str]
) -> tuple[str, ...]:
    """Return the names ``live_specs`` yields through the given static command map."""
    monkeypatch.setattr(store, "command_modules", lambda: modules)
    return tuple(spec.name for spec in generate.live_specs(REPO_ROOT))


def test_empty_entry_points_fall_back_to_the_static_command_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tree without entry points yields the static map's commands, not none."""
    detail = "gen-completions: static command map fallback"
    static_map = store.command_modules
    installed = tuple(spec.name for spec in generate.live_specs(REPO_ROOT))
    covered = tuple(dict.fromkeys(installed))
    monkeypatch.setattr(generate.metadata, "entry_points", lambda **_kwargs: ())
    assert covered, (
        f"{detail}: the entry points named no command: installed={installed}"
    )
    failures: list[str] = []
    for platform in _STATIC_MAP_PLATFORMS:
        modules = static_map(platform)
        static = _static_command_names(monkeypatch, modules)
        if tuple(dict.fromkeys(static)) != covered:
            failures.append(
                f"{platform}: covered={' '.join(dict.fromkeys(static))} "
                f"expected={' '.join(covered)}"
            )
        # WHY the platform's own answer: ``apply`` is named twice only when the
        # map resolved the command to a module other than the Windows entry,
        # which the Windows map does not, so the count follows the map's answer.
        expected_applies = (
            1 if modules["apply"] == generate._WINDOWS_APPLY_MODULE else 2
        )
        if static.count("apply") != expected_applies:
            failures.append(
                f"{platform}: apply named {static.count('apply')} times, "
                f"expected {expected_applies} for {modules['apply']}"
            )
    assert not failures, f"{detail}: " + "|".join(failures)


def test_no_command_anywhere_raises_instead_of_an_empty_spec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither entry points nor the static map naming a command is an error."""
    monkeypatch.setattr(generate.metadata, "entry_points", lambda **_kwargs: ())
    monkeypatch.setattr(store, "command_modules", dict)
    with pytest.raises(LookupError, match="found no commands"):
        generate.live_specs(REPO_ROOT)


def _count_lines(text: str, needle: str) -> int:
    """Return how many lines of ``text`` contain ``needle``."""
    return sum(1 for line in text.splitlines() if needle in line)


def test_platform_scoped_flags_split_between_zsh_and_pwsh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A posix-only flag stays in zsh and a windows-only flag in the inventory."""
    root = tmp_path / "repo"
    _write(root / "src/nucleus_utils/shell/profile.ps1.in", _PROFILE_MARKERS)
    spec = CommandSpec(
        name="demo",
        summary="Platform fixture.",
        description="Platform fixture.",
        options=(
            Option("--help", "-h", "help", False, help="Show usage"),
            Option(
                "--posix-only",
                None,
                "posix_only",
                False,
                help="POSIX only flag",
                platforms=("posix",),
            ),
            Option(
                "--windows-only",
                None,
                "windows_only",
                False,
                help="Windows only flag",
                platforms=("windows",),
            ),
            Option("--both", None, "both", False, help="Both platforms"),
        ),
    )
    monkeypatch.setattr(generate, "live_specs", lambda source: (spec,))
    code = _run_generator(monkeypatch, root, ())
    zsh_path = root / "src/nucleus_check/completions/zsh/_nucleus"
    zsh_text = zsh_path.read_text(encoding="utf-8") if zsh_path.is_file() else ""
    zsh_ok = (
        code == 0
        and zsh_path.is_file()
        and "--posix-only" in zsh_text
        and "--windows-only" not in zsh_text
        and "--both" in zsh_text
    )
    zsh_detail = (
        f"rc={code} posix={_count_lines(zsh_text, '--posix-only')} "
        f"windows={_count_lines(zsh_text, '--windows-only')}"
    )
    assert zsh_ok, (
        "gen-completions: posix-only flag present in zsh, windows-only absent: "
        + zsh_detail
    )

    profile_path = root / "src/nucleus_utils/shell/profile.ps1.in"
    profile_text = (
        profile_path.read_text(encoding="utf-8") if profile_path.is_file() else ""
    )
    profile_ok = (
        code == 0
        and "--posix-only" not in profile_text
        and "--windows-only" in profile_text
        and "--both" in profile_text
    )
    profile_detail = (
        f"rc={code} posix={_count_lines(profile_text, '--posix-only')} "
        f"windows={_count_lines(profile_text, '--windows-only')}"
    )
    assert profile_ok, (
        "gen-completions: posix-only flag absent from profile, windows-only present: "
        + profile_detail
    )
