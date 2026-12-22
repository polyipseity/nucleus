"""Focused tests for the writing-lint skill: CLI modes, corpus, and config.

The skill declares its own exact dependencies in a PEP 723 header, so every
invocation goes through ``uv run --script`` rather than the project interpreter.
``test_pep723_pins_are_exact_and_uv_installs_them`` pins the declared versions
and the installed environment to each other.
"""

import json
import os
import re
import subprocess
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.scripts_support import (
    REPO_ROOT,
    capture,
    environment,
    project_tool,
    require_tool,
    uv_cache_dir,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The writing-lint skill directory."""
_SKILL_DIR = REPO_ROOT / "src/users/default/agents/skills/writing-lint"

"""The skill script entry point."""
_MAIN_PY = _SKILL_DIR / "main.py"

"""The shipped band profiles."""
_BANDS_JSON = _SKILL_DIR / "bands.json"

"""The co-located band profile schema."""
_BANDS_SCHEMA = _SKILL_DIR / "bands.schema.json"

"""The co-located config schema."""
_CONFIG_SCHEMA = _SKILL_DIR / "config.schema.json"

"""The shipped default configuration."""
_DEFAULT_CONFIG = _SKILL_DIR / "config.default.json"

"""The em dash character the punctuation rules flag."""
_EM_DASH = "\u2014"

"""One repeated sentence block of the fixed analysis sample."""
_SAMPLE_BLOCK = (
    "The quick brown fox jumps over the lazy dog. A cat sat on the soft mat today. "
    "The happy child plays with a yellow ball. A good friend can make a hard day easy."
)

"""The 136-word sample used by the readability reference pins."""
_SAMPLE_TEXT = " ".join([_SAMPLE_BLOCK] * 4)

"""A single-sentence input below the scoring thresholds."""
_SHORT_TEXT = "The quick brown fox jumps over the lazy dog."

"""One long all-discourse sentence repeated to trigger readability findings."""
_HARD_SENTENCE = (
    "The extraordinarily perplexing obfuscation necessitates an incomprehensibly "
    "convoluted implementation notwithstanding considerably heterogeneous "
    "considerations."
)

"""The hard-prose sample repeated sixteen times."""
_HARD_TEXT = " ".join([_HARD_SENTENCE] * 16)

"""The cmudict fixture matching the vocabulary of the analysis inputs."""
_CMUDICT = """A 1 AH0
BALL 1 B AO1 L
BROWN 1 B R AW1 N
CAN 1 K AE1 N
CAT 1 K AE1 T
CHILD 1 CH AY1 L D
DAY 1 D EY1
DOG 1 D AO1 G
EASY 1 IY1 Z IY0
FOX 1 F AA1 K S
FRIEND 1 F R EH1 N D
GOOD 1 G UH1 D
HAPPY 1 HH AE1 P IY0
HARD 1 HH AA1 R D
JUMPS 1 JH AH1 M P S
LAZY 1 L EY1 Z IY0
MAKE 1 M EY1 K
MAT 1 M AE1 T
ON 1 AA1 N
OVER 1 OW1 V ER0
PLAYS 1 P L EY1 Z
QUICK 1 K W IH1 K
SAT 1 S AE1 T
SOFT 1 S AA1 F T
THE 1 DH AH0
TODAY 1 T AH0 D EY1
WITH 1 W IH1 DH
YELLOW 1 Y EH1 L OW0
"""

"""The child script that prints installed versions for the declared names."""
_PEP723_VERSION_SCRIPT = (
    "import importlib.metadata as md\n"
    "import sys\n"
    "\n"
    'print("\\n".join(f"{name}=={md.version(name)}" for name in sys.argv[1:]))\n'
)

"""The names that mark dependency artifacts inside the skill tree."""
_DEPENDENCY_ARTIFACT_NAMES = frozenset({".venv", "uv.lock", "__pycache__"})

"""The flat POSIX bootstrap pin file."""
_BOOTSTRAP_POSIX_ENV = REPO_ROOT / "scripts/bootstrap.posix.env"

"""The flat Windows bootstrap pin file."""
_BOOTSTRAP_WINDOWS_ENV = REPO_ROOT / "scripts/bootstrap.windows.env"

"""The flat shared check-only bootstrap pin file."""
_BOOTSTRAP_CHECK_ENV = REPO_ROOT / "scripts/bootstrap.check.env"

"""The seven readability metric names in the report key order."""
_METRIC_KEYS = ("ari", "cli", "dale_chall", "flesch", "fk", "fog", "smog")

"""The six readability metrics that never depend on the SMOG sentence gate."""
_SIX_METRIC_KEYS = ("ari", "cli", "dale_chall", "flesch", "fk", "fog")

"""The mechanical autofix input with doubled spaces and wrapped lines."""
_AUTOFIX_MECHANICAL_INPUT = (
    "#  fix this heading   \n"
    "A  a  b.   \n"
    "\n"
    "-  first\n"
    "*  second\n"
    "\n"
    "hard wrapped\n"
    "paragraph here\n"
)

"""The exact mechanical autofix result."""
_AUTOFIX_MECHANICAL_EXPECTED = (
    "# Fix this heading\nA a b.\n\n- first\n- second\n\nhard wrapped paragraph here\n"
)

"""The conservative autofix input with filler and a run-on sentence."""
_AUTOFIX_CONSERVATIVE_INPUT = (
    "We utilize the tool in order to work.\n"
    "\n"
    "This considerably long sentence includes several clauses, and it continues with "
    "a coordinating conjunction that should probably be divided into two sentences "
    "for clarity and to keep the documentation readable for our readers today.\n"
)

"""The exact conservative autofix result."""
_AUTOFIX_CONSERVATIVE_EXPECTED = (
    "We use the tool to work.\n"
    "\n"
    "This considerably long sentence includes several clauses. It continues with a "
    "coordinating conjunction that should probably be divided into two sentences "
    "for clarity and to keep the documentation readable for our readers today.\n"
)


@dataclass(frozen=True, slots=True)
class _LintEnvironment:
    """Paths for one isolated writing-lint run."""

    home: Path
    nltk_data: Path
    uv_cache: Path


@pytest.fixture(scope="module", name="lint_env")
def fixture_lint_environment(
    tmp_path_factory: pytest.TempPathFactory,
) -> _LintEnvironment:
    """Create an isolated home, corpus fixture, and uv cache for lint runs."""
    root = tmp_path_factory.mktemp("writing-lint")
    home = root / "lint-home"
    home.mkdir(parents=True, exist_ok=True)
    nltk_data = root / "lint-nltk"
    _make_corpus_fixture(nltk_data)
    return _LintEnvironment(
        home=home,
        nltk_data=nltk_data,
        uv_cache=uv_cache_dir(),
    )


def _make_corpus_fixture(data_root: Path) -> None:
    """Write the cmudict corpus fixture under ``data_root``."""
    _write_text(data_root / "corpora/cmudict/cmudict", _CMUDICT)


def _write_text(path: Path, content: str) -> None:
    """Write UTF-8 text with LF endings, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _isolated_environment(
    lint_env: _LintEnvironment,
    *,
    home: Path | None = None,
    nltk_data: Path | None = None,
    pythonpath: Path | None = None,
) -> dict[str, str]:
    """Return a subprocess environment isolated from real home and repo state."""
    selected_home = lint_env.home if home is None else home
    selected_nltk = lint_env.nltk_data if nltk_data is None else nltk_data
    selected_home.mkdir(parents=True, exist_ok=True)
    result = environment(
        HOME=str(selected_home),
        USERPROFILE=str(selected_home),
        XDG_CONFIG_HOME=str(selected_home / ".config"),
        XDG_DATA_HOME=str(selected_home / ".local/share"),
        NLTK_DATA=str(selected_nltk),
        UV_CACHE_DIR=str(lint_env.uv_cache),
        PYTHONDONTWRITEBYTECODE="1",
        VIRTUAL_ENV=None,
    )
    if pythonpath is not None:
        result["PYTHONPATH"] = str(pythonpath)
    return result


def _run_main(
    lint_env: _LintEnvironment,
    arguments: Sequence[str],
    *,
    home: Path | None = None,
    nltk_data: Path | None = None,
    input_text: str | None = None,
    env_overrides: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the skill script through uv with its PEP 723 dependencies.

    ``env_overrides`` replaces variables in the isolated child environment.
    """
    uv = require_tool("uv")
    env = _isolated_environment(lint_env, home=home, nltk_data=nltk_data)
    if env_overrides is not None:
        env.update(env_overrides)
    return capture(
        (uv, "run", "--script", str(_MAIN_PY), *arguments),
        cwd=REPO_ROOT,
        env=env,
        input_text=input_text,
    )


def _run_module(
    lint_env: _LintEnvironment,
    arguments: Sequence[str],
    *,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``python -m writing_lint`` with the script's declared dependencies."""
    uv = require_tool("uv")
    dependencies = _pep723_dependencies()
    with_arguments = tuple(
        argument for dependency in dependencies for argument in ("--with", dependency)
    )
    return capture(
        (
            uv,
            "run",
            "--no-project",
            *with_arguments,
            "python",
            "-m",
            "writing_lint",
            *arguments,
        ),
        cwd=REPO_ROOT,
        env=_isolated_environment(lint_env, pythonpath=_SKILL_DIR),
        input_text=input_text,
    )


def _run_schema_check(
    lint_env: _LintEnvironment,
    instance: Path,
    schema: Path = _BANDS_SCHEMA,
) -> subprocess.CompletedProcess[str]:
    """Validate one JSON instance against its schema with check-jsonschema."""
    return project_tool(
        "check-jsonschema",
        ("--schemafile", str(schema), str(instance)),
        env=_isolated_environment(lint_env),
    )


def _pep723_dependencies() -> tuple[str, ...]:
    """Return the dependencies declared in main.py's PEP 723 block."""
    block: list[str] = []
    inside = False
    for line in _MAIN_PY.read_text(encoding="utf-8").splitlines():
        if line == "# /// script":
            inside = True
            continue
        if line == "# ///" and inside:
            break
        if inside:
            block.append(line[2:] if line.startswith("# ") else line.lstrip("#"))
    raw = tomllib.loads("\n".join(block)).get("dependencies")
    if not isinstance(raw, list) or not raw:
        raise AssertionError(f"no PEP 723 dependencies in {_MAIN_PY}")
    dependencies: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise TypeError(
                f"PEP 723 dependency is not a string in {_MAIN_PY}: {item!r}"
            )
        dependencies.append(item)
    return tuple(dependencies)


def _field(document: Mapping[str, object], key: str, label: str) -> object:
    """Return ``document[key]`` or fail with the label when absent."""
    assert key in document, f"{label}: missing key {key!r}; keys={sorted(document)}"
    return document[key]


def _as_mapping(value: object, label: str) -> dict[str, object]:
    """Return ``value`` as a string-keyed mapping or fail with the label."""
    assert isinstance(value, dict), f"{label}: expected a JSON object, got {value!r}"
    result: dict[str, object] = {}
    for key, item in value.items():
        assert isinstance(key, str), f"{label}: expected string key, got {key!r}"
        result[key] = item
    return result


def _as_list(value: object, label: str) -> list[object]:
    """Return ``value`` as a list or fail with the label."""
    assert isinstance(value, list), f"{label}: expected a JSON array, got {value!r}"
    return list(value)


def _number(value: object, label: str) -> float | int:
    """Return a JSON number or fail with the label."""
    assert isinstance(value, (int, float)), f"{label}: expected a number, got {value!r}"
    return value


def _json_object(text: str, label: str) -> dict[str, object]:
    """Parse a JSON object document or fail with the label."""
    parsed: object = json.loads(text)
    return _as_mapping(parsed, label)


def _result_object(
    completed: subprocess.CompletedProcess[str],
    label: str,
) -> dict[str, object]:
    """Require a zero exit and parse stdout as a JSON object."""
    assert completed.returncode == 0, (
        f"{label}: exit {completed.returncode}; "
        f"stdout=[{completed.stdout}] stderr=[{completed.stderr}]"
    )
    assert completed.stdout.strip(), (
        f"{label}: empty stdout; stderr=[{completed.stderr}]"
    )
    try:
        return _json_object(completed.stdout, label)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"{label}: invalid JSON output: {exc}; "
            f"stdout=[{completed.stdout}] stderr=[{completed.stderr}]"
        ) from exc


def _findings(document: Mapping[str, object], label: str) -> list[dict[str, object]]:
    """Return every finding from a result document as a mapping."""
    items = _as_list(_field(document, "findings", label), f"{label}: findings")
    findings: list[dict[str, object]] = []
    for index, item in enumerate(items):
        findings.append(_as_mapping(item, f"{label}: findings[{index}]"))
    return findings


def _count_findings(document: Mapping[str, object], kind: str) -> int:
    """Count findings of ``kind`` in a result document."""
    return sum(
        1 for finding in _findings(document, "result") if finding.get("kind") == kind
    )


def _finding_kinds(document: Mapping[str, object], label: str) -> tuple[str, ...]:
    """Return the sorted unique finding kinds in a result document."""
    kinds: set[str] = set()
    for finding in _findings(document, label):
        kind = finding.get("kind")
        assert isinstance(kind, str), f"{label}: finding kind is not a string: {kind!r}"
        kinds.add(kind)
    return tuple(sorted(kinds))


def _finding_field_values(
    document: Mapping[str, object],
    kind: str,
    field: str,
) -> tuple[str, ...]:
    """Return one field from every finding of ``kind`` as a string."""
    values: list[str] = []
    for finding in _findings(document, "result"):
        if finding.get("kind") == kind:
            values.append(str(finding.get(field, "")))
    return tuple(values)


def _warning_kinds(document: Mapping[str, object], label: str) -> tuple[str, ...]:
    """Return the sorted unique warning kinds in a result document."""
    warnings = _as_list(_field(document, "warnings", label), f"{label}: warnings")
    kinds: set[str] = set()
    for index, item in enumerate(warnings):
        entry = _as_mapping(item, f"{label}: warnings[{index}]")
        kind = _field(entry, "kind", f"{label}: warnings[{index}]")
        assert isinstance(kind, str), f"{label}: warning kind is not a string: {kind!r}"
        kinds.add(kind)
    return tuple(sorted(kinds))


def _result_basenames(document: Mapping[str, object], label: str) -> tuple[str, ...]:
    """Return the sorted basenames of every analyzed result path."""
    results = _as_list(_field(document, "results", label), f"{label}: results")
    names: list[str] = []
    for index, item in enumerate(results):
        entry = _as_mapping(item, f"{label}: results[{index}]")
        path = _field(entry, "path", f"{label}: results[{index}]")
        assert isinstance(path, str), f"{label}: result path is not a string: {path!r}"
        names.append(os.path.basename(path))
    return tuple(sorted(names))


def _changed_count(document: Mapping[str, object], label: str) -> int:
    """Return the number of changed files in an autofix result."""
    return len(_as_list(_field(document, "changed", label), f"{label}: changed"))


def _first_result(document: Mapping[str, object], label: str) -> dict[str, object]:
    """Return the first result entry of a files-mode result document."""
    results = _as_list(_field(document, "results", label), f"{label}: results")
    assert results, f"{label}: no result entries"
    return _as_mapping(results[0], f"{label}: results[0]")


def _format_fields(
    document: Mapping[str, object],
    keys: Sequence[str],
    label: str,
) -> str:
    """Join result fields with spaces in the requested order."""
    return " ".join(str(_field(document, key, label)) for key in keys)


def _make_bands_fixture(destination: Path, mutation: str) -> None:
    """Write a mutated copy of bands.json for schema-rejection tests."""
    document = _json_object(_BANDS_JSON.read_text(encoding="utf-8"), "bands.json")
    profiles = _as_mapping(_field(document, "profiles", "bands.json"), "profiles")
    general = _as_mapping(_field(profiles, "general", "profiles"), "profiles.general")
    if mutation == "unknown-key":
        general["bogus"] = True
    elif mutation == "missing-threshold":
        del general["ari_max"]
    elif mutation == "missing-profile":
        del profiles["commit-message"]
    elif mutation == "extra-profile":
        profiles["extra"] = dict(general)
    elif mutation == "non-numeric-threshold":
        general["ari_max"] = "6.0"
    else:
        raise AssertionError(f"unknown mutation: {mutation}")
    profiles["general"] = general
    document["profiles"] = profiles
    _write_text(destination, json.dumps(document, sort_keys=True, indent=2) + "\n")


def _make_direction_fixture(destination: Path) -> None:
    """Write a copy of bands.json with the flesch direction flipped."""
    document = _json_object(_BANDS_JSON.read_text(encoding="utf-8"), "bands.json")
    directions = _as_mapping(_field(document, "directions", "bands.json"), "directions")
    directions["flesch"] = "above"
    document["directions"] = directions
    _write_text(destination, json.dumps(document, sort_keys=True, indent=2))


def _dependency_artifacts(root: Path) -> tuple[str, ...]:
    """Return relative paths under ``root`` named after dependency artifacts."""
    artifacts: list[str] = []
    for current, directories, files in os.walk(root):
        for name in (*directories, *files):
            if name in _DEPENDENCY_ARTIFACT_NAMES:
                artifacts.append((Path(current) / name).relative_to(root).as_posix())
    return tuple(sorted(artifacts))


def _flake_bootstrap_block(text: str, marker: str) -> tuple[str, ...]:
    """Return lines from the line naming ``marker`` through the closing ``};``."""
    inside = False
    lines: list[str] = []
    for line in text.splitlines():
        if not inside:
            if marker in line:
                inside = True
                lines.append(line)
            continue
        lines.append(line)
        if "};" in line:
            break
    return tuple(lines)


def _bootstrap_pin_keys(path: Path) -> tuple[str, ...]:
    """Return a flat bootstrap pin file's keys in file order."""
    keys: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, _ = line.partition("=")
        assert separator, f"{path}: bootstrap pin line has no value: {line}"
        keys.append(key)
    return tuple(keys)


def test_help_lists_every_mode_and_the_suppression_marker(
    lint_env: _LintEnvironment,
) -> None:
    """Offline help lists all six modes and the suppression marker."""
    completed = _run_main(lint_env, ("--help",))
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    text = completed.stdout
    for token in (
        "files",
        "stdin",
        "sweep",
        "diff",
        "autofix",
        "migrate-config",
        "agents-skill-writing-lint:",
    ):
        assert token in text, (
            f"offline help lacks {token!r}: stdout=[{text}] stderr=[{completed.stderr}]"
        )


def test_versionless_config_migrates_to_version_one(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A versionless config migrates on stdout without rewriting the source."""
    cfg = tmp_path / "v0.json"
    _write_text(cfg, '{"profile": "technical-docs"}\n')
    original = cfg.read_bytes()
    completed = _run_main(lint_env, ("--mode", "migrate-config", "--config", str(cfg)))
    expected = '{\n  "profile": "technical-docs",\n  "version": 1\n}\n'
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert completed.stdout == expected, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert cfg.read_bytes() == original, "migrate-config rewrote the source file"


def test_version_zero_config_migrates_to_version_one(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """An explicit version 0 config migrates to version 1."""
    cfg = tmp_path / "v0-explicit.json"
    _write_text(cfg, '{"version": 0, "profile": "general"}\n')
    completed = _run_main(lint_env, ("--mode", "migrate-config", "--config", str(cfg)))
    expected = '{\n  "profile": "general",\n  "version": 1\n}\n'
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert completed.stdout == expected, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_current_config_is_unchanged(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A current config passes through unchanged."""
    cfg = tmp_path / "v1.json"
    _write_text(cfg, '{"version": 1, "profile": "commit-message"}\n')
    completed = _run_main(lint_env, ("--mode", "migrate-config", "--config", str(cfg)))
    expected = '{\n  "profile": "commit-message",\n  "version": 1\n}\n'
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert completed.stdout == expected, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_unknown_config_key_is_rejected(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """An unknown config key is rejected and named in the error."""
    cfg = tmp_path / "unknown.json"
    _write_text(cfg, '{"profile": "general", "bogus": true}\n')
    completed = _run_main(lint_env, ("--mode", "migrate-config", "--config", str(cfg)))
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "bogus" in completed.stderr, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_boolean_version_is_rejected(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A boolean version is rejected instead of treated as version 0."""
    cfg = tmp_path / "boolean-version.json"
    _write_text(cfg, '{"version": false}\n')
    completed = _run_main(lint_env, ("--mode", "migrate-config", "--config", str(cfg)))
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "version" in completed.stderr, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_missing_corpus_error_names_nltk_data(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A missing cmudict corpus fails fast with an error naming NLTK_DATA."""
    home = tmp_path / "empty-home"
    data = tmp_path / "empty-nltk"
    home.mkdir(parents=True)
    data.mkdir(parents=True)
    completed = _run_main(lint_env, ("--check-corpus",), home=home, nltk_data=data)
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "NLTK_DATA" in completed.stderr, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_present_corpus_probe_succeeds(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A corpus under NLTK_DATA satisfies the probe."""
    home = tmp_path / "probe-home"
    data = tmp_path / "probe-nltk"
    home.mkdir(parents=True)
    (data / "corpora/cmudict").mkdir(parents=True)
    completed = _run_main(lint_env, ("--check-corpus",), home=home, nltk_data=data)
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_pep723_pins_are_exact_and_uv_installs_them(
    lint_env: _LintEnvironment,
) -> None:
    """The PEP 723 pins are exact and the uv environment installs them."""
    dependencies = _pep723_dependencies()
    floating = tuple(
        dependency
        for dependency in dependencies
        if not re.search(r"==[0-9]", dependency)
    )
    assert not floating, (
        f"floating=[{' '.join(floating)}] declared=[{' '.join(dependencies)}]"
    )
    names = tuple(dependency.split("==", maxsplit=1)[0] for dependency in dependencies)
    uv = require_tool("uv")
    with_arguments = tuple(
        argument for dependency in dependencies for argument in ("--with", dependency)
    )
    completed = capture(
        (
            uv,
            "run",
            "--no-project",
            *with_arguments,
            "python",
            "-c",
            _PEP723_VERSION_SCRIPT,
            *names,
        ),
        cwd=REPO_ROOT,
        env=_isolated_environment(lint_env),
    )
    assert completed.returncode == 0, (
        f"rc={completed.returncode} declared=[{' '.join(dependencies)}] "
        f"stderr=[{completed.stderr}]"
    )
    installed = tuple(sorted(completed.stdout.splitlines()))
    declared = tuple(sorted(dependencies))
    assert installed == declared, (
        f"declared=[{' '.join(declared)}] installed=[{' '.join(installed)}] "
        f"stderr=[{completed.stderr}]"
    )


def test_bootstrap_provisions_uv() -> None:
    """Bootstrap pins uv in both provision files and both runners derive it."""
    flake_text = (REPO_ROOT / "src/flake.nix").read_text(encoding="utf-8")
    posix_keys = _bootstrap_pin_keys(_BOOTSTRAP_POSIX_ENV)
    windows_keys = _bootstrap_pin_keys(_BOOTSTRAP_WINDOWS_ENV)
    check_keys = _bootstrap_pin_keys(_BOOTSTRAP_CHECK_ENV)
    posix_uv_key = "NUCLEUS_UV_VERSION" in posix_keys
    windows_uv_key = "NUCLEUS_UV_VERSION" in windows_keys
    check_without_uv = "NUCLEUS_UV_VERSION" not in check_keys
    mac_block = _flake_bootstrap_block(
        flake_text, "bootstrap-deps = pkgsMac.symlinkJoin"
    )
    linux_block = _flake_bootstrap_block(
        flake_text, "bootstrap-deps = pkgsLinux.symlinkJoin"
    )
    mac_derived = any(
        'bootstrapToolsForPlatform "provision" "darwin"' in line for line in mac_block
    )
    linux_derived = any(
        'bootstrapToolsForPlatform "provision" "linux"' in line for line in linux_block
    )
    assert (
        posix_uv_key
        and windows_uv_key
        and check_without_uv
        and mac_derived
        and linux_derived
    ), (
        f"posix={posix_uv_key} windows={windows_uv_key} check_absent={check_without_uv} "
        f"mac={mac_derived} linux={linux_derived}"
    )


def test_no_dependency_artifacts_in_the_skill_tree() -> None:
    """The skill tree contains no .venv, uv.lock, or __pycache__."""
    artifacts = _dependency_artifacts(_SKILL_DIR)
    assert not artifacts, (
        f"the skill tree contains no .venv, uv.lock, or __pycache__: "
        f"{', '.join(artifacts)}"
    )


def test_analysis_pins_reference_scores_for_the_fixed_sample(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Analysis pins the seven reference scores for the 136-word sample."""
    home = tmp_path / "analyze-home"
    data = tmp_path / "analyze-nltk"
    home.mkdir(parents=True)
    _make_corpus_fixture(data)
    completed = _run_main(
        lint_env,
        ("--analyze",),
        home=home,
        nltk_data=data,
        input_text=f"{_SAMPLE_TEXT}\n",
    )
    document = _result_object(completed, "analysis sample")
    keys = (
        "words",
        "sentences",
        "flesch",
        "fk",
        "fog",
        "smog",
        "cli",
        "ari",
        "dale_chall",
        "gated",
        "profile",
        "scores_within_band",
    )
    actual = _format_fields(document, keys, "analysis sample")
    expected = "136 16 98.68 1.61 3.4 3.13 1.53 0.27 4.99 False general True"
    assert actual == expected, (
        f"actual=[{actual}] expected=[{expected}] stderr=[{completed.stderr}]"
    )


def test_analysis_gates_short_inputs(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Analysis withholds scores below 120 words or 8 sentences."""
    home = tmp_path / "gate-home"
    data = tmp_path / "gate-nltk"
    home.mkdir(parents=True)
    _make_corpus_fixture(data)
    completed = _run_main(
        lint_env,
        ("--analyze",),
        home=home,
        nltk_data=data,
        input_text=f"{_SHORT_TEXT}\n",
    )
    document = _result_object(completed, "short analysis")
    keys = (
        "words",
        "sentences",
        "flesch",
        "fk",
        "fog",
        "smog",
        "cli",
        "ari",
        "dale_chall",
        "gated",
        "minimum_words",
        "minimum_sentences",
    )
    actual = _format_fields(document, keys, "short analysis")
    expected = "9 1 None None None None None None None True 120 8"
    assert actual == expected, (
        f"actual=[{actual}] expected=[{expected}] stderr=[{completed.stderr}]"
    )


def test_analysis_requires_corpus_before_scoring(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Analysis requires the cmudict corpus before scoring."""
    home = tmp_path / "no-corpus-home"
    data = tmp_path / "no-corpus-nltk"
    home.mkdir(parents=True)
    (data / "corpora").mkdir(parents=True)
    completed = _run_main(
        lint_env,
        ("--analyze",),
        home=home,
        nltk_data=data,
        input_text=f"{_SAMPLE_TEXT}\n",
    )
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert completed.stdout == "", (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "NLTK_DATA" in completed.stderr, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_band_profiles_are_ordered_from_tightest_to_loosest() -> None:
    """Band profiles run from commit-message to general to technical-docs."""
    document = _json_object(_BANDS_JSON.read_text(encoding="utf-8"), "bands.json")
    profiles = _as_mapping(_field(document, "profiles", "bands.json"), "profiles")
    commit = _as_mapping(_field(profiles, "commit-message", "profiles"), "commit")
    general = _as_mapping(_field(profiles, "general", "profiles"), "general")
    technical = _as_mapping(
        _field(profiles, "technical-docs", "profiles"), "technical-docs"
    )
    assert set(profiles) == {"commit-message", "general", "technical-docs"}, (
        f"profiles={sorted(profiles)}"
    )
    for key in (
        "ari_max",
        "cli_max",
        "dale_chall_max",
        "fk_max",
        "fog_max",
        "smog_max",
    ):
        tight = _number(_field(commit, key, "commit-message"), f"commit.{key}")
        medium = _number(_field(general, key, "general"), f"general.{key}")
        loose = _number(_field(technical, key, "technical-docs"), f"technical.{key}")
        assert tight < medium < loose, (
            f"{key}: commit={tight} general={medium} technical={loose}"
        )
    tight_flesch = _number(
        _field(commit, "flesch_min", "commit-message"), "commit.flesch_min"
    )
    medium_flesch = _number(
        _field(general, "flesch_min", "general"), "general.flesch_min"
    )
    loose_flesch = _number(
        _field(technical, "flesch_min", "technical-docs"), "technical.flesch_min"
    )
    assert tight_flesch > medium_flesch > loose_flesch, (
        f"flesch_min: commit={tight_flesch} general={medium_flesch} "
        f"technical={loose_flesch}"
    )


def test_analysis_defaults_to_the_general_band(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Analysis defaults to the general band."""
    home = tmp_path / "default-home"
    data = tmp_path / "default-nltk"
    home.mkdir(parents=True)
    _make_corpus_fixture(data)
    completed = _run_main(
        lint_env,
        ("--analyze",),
        home=home,
        nltk_data=data,
        input_text=f"{_SAMPLE_TEXT}\n",
    )
    document = _result_object(completed, "default band")
    band = _as_mapping(_field(document, "band", "default band"), "default band.band")
    actual = " ".join(
        (
            str(_field(document, "profile", "default band")),
            str(_field(band, "flesch_min", "default band.band")),
            str(_field(document, "scores_within_band", "default band")),
        )
    )
    expected = "general 70.0 True"
    assert actual == expected, (
        f"actual=[{actual}] expected=[{expected}] stderr=[{completed.stderr}]"
    )


def test_analysis_selects_the_technical_docs_band(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Analysis selects the looser technical-docs band."""
    home = tmp_path / "technical-home"
    data = tmp_path / "technical-nltk"
    home.mkdir(parents=True)
    _make_corpus_fixture(data)
    completed = _run_main(
        lint_env,
        ("--analyze", "--profile", "technical-docs"),
        home=home,
        nltk_data=data,
        input_text=f"{_SAMPLE_TEXT}\n",
    )
    document = _result_object(completed, "technical-docs band")
    band = _as_mapping(
        _field(document, "band", "technical-docs band"),
        "technical-docs band.band",
    )
    actual = " ".join(
        (
            str(_field(document, "profile", "technical-docs band")),
            str(_field(band, "flesch_min", "technical-docs band.band")),
            str(_field(document, "scores_within_band", "technical-docs band")),
        )
    )
    expected = "technical-docs 60.0 True"
    assert actual == expected, (
        f"actual=[{actual}] expected=[{expected}] stderr=[{completed.stderr}]"
    )


def test_analysis_selects_the_commit_message_band(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Analysis selects the tighter commit-message band."""
    home = tmp_path / "commit-home"
    data = tmp_path / "commit-nltk"
    home.mkdir(parents=True)
    _make_corpus_fixture(data)
    completed = _run_main(
        lint_env,
        ("--analyze", "--profile", "commit-message"),
        home=home,
        nltk_data=data,
        input_text=f"{_SAMPLE_TEXT}\n",
    )
    document = _result_object(completed, "commit-message band")
    band = _as_mapping(
        _field(document, "band", "commit-message band"),
        "commit-message band.band",
    )
    actual = " ".join(
        (
            str(_field(document, "profile", "commit-message band")),
            str(_field(band, "flesch_min", "commit-message band.band")),
            str(_field(document, "scores_within_band", "commit-message band")),
        )
    )
    expected = "commit-message 80.0 False"
    assert actual == expected, (
        f"actual=[{actual}] expected=[{expected}] stderr=[{completed.stderr}]"
    )


def test_bands_json_validates_against_the_co_located_schema(
    lint_env: _LintEnvironment,
) -> None:
    """bands.json validates against its co-located schema."""
    completed = _run_schema_check(lint_env, _BANDS_JSON)
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )


def test_bands_schema_rejects_an_unknown_key(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Bands schema rejects an unknown key and names it."""
    fixture = tmp_path / "bands-unknown.json"
    _make_bands_fixture(fixture, "unknown-key")
    completed = _run_schema_check(lint_env, fixture)
    text = f"{completed.stdout} {completed.stderr}"
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "bogus" in text, f"rc={completed.returncode} output=[{text}]"


def test_bands_schema_rejects_a_missing_threshold(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Bands schema rejects a profile missing a threshold and names it."""
    fixture = tmp_path / "bands-missing-threshold.json"
    _make_bands_fixture(fixture, "missing-threshold")
    completed = _run_schema_check(lint_env, fixture)
    text = f"{completed.stdout} {completed.stderr}"
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "ari_max" in text, f"rc={completed.returncode} output=[{text}]"


def test_bands_schema_rejects_a_missing_profile(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Bands schema requires all three profiles and names the missing one."""
    fixture = tmp_path / "bands-missing-profile.json"
    _make_bands_fixture(fixture, "missing-profile")
    completed = _run_schema_check(lint_env, fixture)
    text = f"{completed.stdout} {completed.stderr}"
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "commit-message" in text, f"rc={completed.returncode} output=[{text}]"


def test_bands_schema_rejects_an_extra_profile(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Bands schema rejects a fourth profile and names it."""
    fixture = tmp_path / "bands-extra-profile.json"
    _make_bands_fixture(fixture, "extra-profile")
    completed = _run_schema_check(lint_env, fixture)
    text = f"{completed.stdout} {completed.stderr}"
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "extra" in text, f"rc={completed.returncode} output=[{text}]"


def test_bands_schema_rejects_a_non_numeric_threshold(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Bands schema rejects a string threshold and names it."""
    fixture = tmp_path / "bands-non-numeric.json"
    _make_bands_fixture(fixture, "non-numeric-threshold")
    completed = _run_schema_check(lint_env, fixture)
    text = f"{completed.stdout} {completed.stderr}"
    assert completed.returncode != 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert "ari_max" in text, f"rc={completed.returncode} output=[{text}]"


def test_help_documents_scope_ext_conservative_and_diff_source(
    lint_env: _LintEnvironment,
) -> None:
    """Help documents scope, ext, conservative, and the diff input contract."""
    completed = _run_main(lint_env, ("--help",))
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    text = completed.stdout
    for token in ("--scope", "--ext", "--conservative", "unified diff"):
        assert token in text, (
            f"help lacks {token!r}: stdout=[{text}] stderr=[{completed.stderr}]"
        )


def test_files_mode_reports_a_readability_finding_for_hard_prose(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Files mode reports one readability finding for hard Markdown prose."""
    notes = tmp_path / "files-mode" / "notes.md"
    _write_text(notes, f"{_HARD_TEXT}\n")
    completed = _run_main(lint_env, ("--mode", "files", str(notes)))
    document = _result_object(completed, "files mode")
    actual = _count_findings(document, "readability")
    assert actual == 1, (
        f"rc={completed.returncode} findings={actual} stderr=[{completed.stderr}]"
    )


def test_stdin_mode_uses_the_named_virtual_extension(
    lint_env: _LintEnvironment,
) -> None:
    """Stdin mode applies the virtual extension to piped text."""
    completed = _run_main(
        lint_env,
        ("--mode", "stdin", "--as", ".md"),
        input_text=f"{_HARD_TEXT}\n",
    )
    document = _result_object(completed, "stdin mode")
    actual = _count_findings(document, "readability")
    assert actual == 1, (
        f"rc={completed.returncode} findings={actual} stderr=[{completed.stderr}]"
    )


def test_diff_mode_analyzes_added_lines_and_names_the_file(
    lint_env: _LintEnvironment,
) -> None:
    """Diff mode analyzes added lines and names the file from the header."""
    lines = [
        "--- a/notes.md",
        "+++ b/notes.md",
        "@@ -0,0 +1,16 @@",
        *(f"+{_HARD_SENTENCE}" for _ in range(16)),
    ]
    completed = _run_main(
        lint_env,
        ("--mode", "diff"),
        input_text="\n".join(lines) + "\n",
    )
    document = _result_object(completed, "diff added")
    readability = [
        finding
        for finding in _findings(document, "diff added")
        if finding.get("kind") == "readability"
    ]
    path = readability[0].get("path") if len(readability) == 1 else "bad"
    assert len(readability) == 1 and path == "notes.md", (
        f"rc={completed.returncode} path={path} stderr=[{completed.stderr}]"
    )


def test_diff_mode_ignores_removed_lines(
    lint_env: _LintEnvironment,
) -> None:
    """Diff mode ignores removed lines."""
    lines = [
        "--- a/notes.md",
        "+++ b/notes.md",
        "@@ -1,16 +0,0 @@",
        *(f"-{_HARD_SENTENCE}" for _ in range(16)),
    ]
    completed = _run_main(
        lint_env,
        ("--mode", "diff"),
        input_text="\n".join(lines) + "\n",
    )
    document = _result_object(completed, "diff removed")
    actual = _count_findings(document, "readability")
    assert actual == 0, (
        f"rc={completed.returncode} findings={actual} stderr=[{completed.stderr}]"
    )


def test_fenced_code_block_with_long_lines_has_no_readability_finding(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A fenced code block with long lines produces no readability finding."""
    notes = tmp_path / "fenced" / "notes.md"
    _write_text(notes, f"# Notes\n```text\n{_HARD_TEXT}\n```\n")
    completed = _run_main(lint_env, ("--mode", "files", str(notes)))
    document = _result_object(completed, "fenced code")
    actual = _count_findings(document, "readability")
    assert actual == 0, (
        f"rc={completed.returncode} findings={actual} stderr=[{completed.stderr}]"
    )


def test_unfenced_hard_lines_have_a_readability_finding(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """The same long lines outside a fence do produce a readability finding."""
    notes = tmp_path / "unfenced" / "notes.md"
    _write_text(notes, f"# Notes\n{_HARD_TEXT}\n")
    completed = _run_main(lint_env, ("--mode", "files", str(notes)))
    document = _result_object(completed, "unfenced code")
    actual = _count_findings(document, "readability")
    assert actual == 1, (
        f"rc={completed.returncode} findings={actual} stderr=[{completed.stderr}]"
    )


def test_python_docstrings_are_analyzed_but_string_literals_are_not(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Code extraction reads docstrings and ignores plain string literals."""
    directory = tmp_path / "code-extract"
    docstring = directory / "docstring.py"
    literal = directory / "literal.py"
    _write_text(docstring, f'"""\n{_HARD_TEXT}\n"""\n')
    _write_text(literal, f'VALUE = "{_HARD_TEXT}"\n')
    completed = _run_main(lint_env, ("--mode", "files", str(docstring), str(literal)))
    document = _result_object(completed, "code extraction")
    findings = _findings(document, "code extraction")
    doc_count = sum(
        1
        for finding in findings
        if finding.get("kind") == "readability"
        and str(finding.get("path", "")).endswith("docstring.py")
    )
    literal_count = sum(
        1
        for finding in findings
        if finding.get("kind") == "readability"
        and str(finding.get("path", "")).endswith("literal.py")
    )
    assert doc_count == 1 and literal_count == 0, (
        f"rc={completed.returncode} docstring={doc_count} "
        f"literal={literal_count} stderr=[{completed.stderr}]"
    )


def test_hash_comment_code_files_are_analyzed(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Hash-comment code files contribute prose from PowerShell and Nix."""
    directory = tmp_path / "hash-comments"
    powershell = directory / "config.ps1"
    nix = directory / "config.nix"
    _write_text(powershell, f"# {_HARD_TEXT}\n")
    _write_text(nix, f"# {_HARD_TEXT}\n")
    completed = _run_main(lint_env, ("--mode", "files", str(powershell), str(nix)))
    document = _result_object(completed, "hash comments")
    findings = _findings(document, "hash comments")
    ps_count = sum(
        1
        for finding in findings
        if finding.get("kind") == "readability"
        and str(finding.get("path", "")).endswith("config.ps1")
    )
    nix_count = sum(
        1
        for finding in findings
        if finding.get("kind") == "readability"
        and str(finding.get("path", "")).endswith("config.nix")
    )
    assert ps_count == 1 and nix_count == 1, (
        f"rc={completed.returncode} powershell={ps_count} nix={nix_count} "
        f"stderr=[{completed.stderr}]"
    )


def test_data_files_contribute_only_prose_valued_fields(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Data extraction reads prose-valued fields."""
    data = tmp_path / "data-extract" / "data.json"
    _write_text(data, json.dumps({"title": "Notes", "description": _HARD_TEXT}))
    completed = _run_main(lint_env, ("--mode", "files", str(data)))
    document = _result_object(completed, "data extraction")
    actual = _count_findings(document, "readability")
    assert actual == 1, (
        f"rc={completed.returncode} findings={actual} stderr=[{completed.stderr}]"
    )


def test_sweep_defaults_to_markdown_and_code(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Sweep defaults to Markdown and code, excluding data files."""
    directory = tmp_path / "sweep-default"
    _write_text(directory / "notes.md", f"{_HARD_TEXT}\n")
    _write_text(directory / "code.py", f"# {_HARD_TEXT}\n")
    _write_text(directory / "data.json", json.dumps({"description": _HARD_TEXT}))
    completed = _run_main(lint_env, ("--mode", "sweep", str(directory)))
    document = _result_object(completed, "sweep default")
    actual = ",".join(_result_basenames(document, "sweep default"))
    assert actual == "code.py,notes.md", (
        f"rc={completed.returncode} paths={actual} stderr=[{completed.stderr}]"
    )


def test_sweep_md_scope_narrows_the_file_set(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Scope md narrows sweep to Markdown."""
    directory = tmp_path / "sweep-scope"
    _write_text(directory / "notes.md", f"{_HARD_TEXT}\n")
    _write_text(directory / "code.py", f"# {_HARD_TEXT}\n")
    completed = _run_main(
        lint_env, ("--mode", "sweep", "--scope", "md", str(directory))
    )
    document = _result_object(completed, "sweep md")
    actual = ",".join(_result_basenames(document, "sweep md"))
    assert actual == "notes.md", (
        f"rc={completed.returncode} paths={actual} stderr=[{completed.stderr}]"
    )


def test_sweep_ext_adds_an_extension_to_the_scope(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Ext adds an extension to the selected sweep scope."""
    directory = tmp_path / "sweep-ext"
    _write_text(directory / "notes.md", f"{_HARD_TEXT}\n")
    _write_text(directory / "notes.rst", f"{_HARD_TEXT}\n")
    completed = _run_main(
        lint_env, ("--mode", "sweep", "--ext", ".rst", str(directory))
    )
    document = _result_object(completed, "sweep ext")
    actual = ",".join(_result_basenames(document, "sweep ext"))
    assert actual == "notes.md,notes.rst", (
        f"rc={completed.returncode} paths={actual} stderr=[{completed.stderr}]"
    )


def test_sweep_all_scope_includes_data_and_unknown_text(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Scope all includes data files and unknown text formats."""
    directory = tmp_path / "sweep-all"
    _write_text(directory / "notes.md", f"{_HARD_TEXT}\n")
    _write_text(directory / "code.py", f"# {_HARD_TEXT}\n")
    _write_text(directory / "notes.rst", f"{_HARD_TEXT}\n")
    _write_text(directory / "data.json", json.dumps({"description": _HARD_TEXT}))
    completed = _run_main(
        lint_env, ("--mode", "sweep", "--scope", "all", str(directory))
    )
    document = _result_object(completed, "sweep all")
    actual = ",".join(_result_basenames(document, "sweep all"))
    assert actual == "code.py,data.json,notes.md,notes.rst", (
        f"rc={completed.returncode} paths={actual} stderr=[{completed.stderr}]"
    )


def test_binary_files_are_skipped_with_a_distinct_warning(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Binary files are skipped with a binary-skipped warning."""
    directory = tmp_path / "binary"
    _write_text(directory / "notes.md", f"{_HARD_TEXT}\n")
    blob = directory / "blob.bin"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(bytes([0, 1, 2, 255]))
    completed = _run_main(
        lint_env, ("--mode", "sweep", "--scope", "all", str(directory))
    )
    document = _result_object(completed, "binary sweep")
    warnings = ",".join(_warning_kinds(document, "binary sweep"))
    paths = ",".join(_result_basenames(document, "binary sweep"))
    assert warnings == "binary-skipped" and paths == "notes.md", (
        f"rc={completed.returncode} warnings={warnings} paths={paths} "
        f"stderr=[{completed.stderr}]"
    )


def test_unknown_text_files_get_their_own_warning_type(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Unknown text files are swept with an unknown-format warning."""
    directory = tmp_path / "unknown-text"
    _write_text(directory / "notes.rst", f"{_HARD_TEXT}\n")
    completed = _run_main(
        lint_env, ("--mode", "sweep", "--scope", "all", str(directory))
    )
    document = _result_object(completed, "unknown text sweep")
    warnings = ",".join(_warning_kinds(document, "unknown text sweep"))
    paths = ",".join(_result_basenames(document, "unknown text sweep"))
    assert warnings == "unknown-format" and paths == "notes.rst", (
        f"rc={completed.returncode} warnings={warnings} paths={paths} "
        f"stderr=[{completed.stderr}]"
    )


def test_suppression_without_reason_is_a_finding(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A suppression marker without a reason is itself a finding."""
    notes = tmp_path / "suppression-bad" / "notes.md"
    _write_text(
        notes,
        f"<!-- agents-skill-writing-lint: ignore-line[readability] -->\n{_HARD_TEXT}\n",
    )
    completed = _run_main(lint_env, ("--mode", "files", str(notes)))
    document = _result_object(completed, "suppression without reason")
    actual = _count_findings(document, "suppression-without-reason")
    assert actual == 1, (
        f"rc={completed.returncode} findings={actual} stderr=[{completed.stderr}]"
    )


def test_empty_reason_html_comment_suppression_is_rejected(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """An empty-reason HTML-comment suppression is rejected."""
    notes = tmp_path / "suppression-empty-reason" / "notes.md"
    _write_text(
        notes,
        "<!-- agents-skill-writing-lint: ignore-file[readability]: -->\n"
        f"{_HARD_TEXT}\n",
    )
    completed = _run_main(lint_env, ("--mode", "files", str(notes)))
    document = _result_object(completed, "empty suppression reason")
    reasons = _count_findings(document, "suppression-without-reason")
    readability = _count_findings(document, "readability")
    assert reasons == 1 and readability == 1, (
        f"rc={completed.returncode} reasons={reasons} readability={readability} "
        f"stderr=[{completed.stderr}]"
    )


def test_suppression_with_reason_exempts_the_readability_finding(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """A reasoned suppression exempts readability and is recorded."""
    notes = tmp_path / "suppression-good" / "notes.md"
    _write_text(
        notes,
        "<!-- agents-skill-writing-lint: ignore-file[readability]: owner approval -->\n"
        f"{_HARD_TEXT}\n",
    )
    completed = _run_main(lint_env, ("--mode", "files", str(notes)))
    document = _result_object(completed, "reasoned suppression")
    readability = _count_findings(document, "readability")
    first = _first_result(document, "reasoned suppression")
    suppressions = _as_list(
        _field(first, "suppressions", "reasoned suppression"),
        "reasoned suppression.suppressions",
    )
    assert readability == 0 and len(suppressions) == 1, (
        f"rc={completed.returncode} readability={readability} "
        f"suppressions={len(suppressions)} stderr=[{completed.stderr}]"
    )


def test_autofix_applies_mechanical_fixes_without_conservative_rewrites(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Autofix applies mechanical fixes without conservative rewrites."""
    notes = tmp_path / "autofix-mechanical" / "notes.md"
    _write_text(notes, _AUTOFIX_MECHANICAL_INPUT)
    completed = _run_main(lint_env, ("--mode", "autofix", str(notes)))
    document = _result_object(completed, "autofix mechanical")
    changed = _changed_count(document, "autofix mechanical")
    actual = notes.read_text(encoding="utf-8")
    assert changed == 1 and actual == _AUTOFIX_MECHANICAL_EXPECTED, (
        f"rc={completed.returncode} changed={changed} "
        f"content=[{actual}] stderr=[{completed.stderr}]"
    )


def test_autofix_is_idempotent(lint_env: _LintEnvironment, tmp_path: Path) -> None:
    """A second autofix pass makes no changes."""
    notes = tmp_path / "autofix-idempotent" / "notes.md"
    _write_text(notes, "Some  text  here.   \n")
    first_completed = _run_main(lint_env, ("--mode", "autofix", str(notes)))
    _result_object(first_completed, "first autofix")
    first = notes.read_text(encoding="utf-8")
    second_completed = _run_main(lint_env, ("--mode", "autofix", str(notes)))
    second = notes.read_text(encoding="utf-8")
    document = _result_object(second_completed, "second autofix")
    changed = _changed_count(document, "second autofix")
    after = notes.read_text(encoding="utf-8")
    assert first == second and changed == 0 and after == "Some text here.\n", (
        f"rc={second_completed.returncode} changed={changed} first=[{first}] "
        f"second=[{second}] stderr=[{second_completed.stderr}]"
    )


def test_autofix_conservative_rewrites_are_explicit_and_idempotent(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Conservative rewrites are explicit and idempotent."""
    directory = tmp_path / "autofix-conservative"
    notes = directory / "notes.md"
    original = directory / "original.md"
    rewritten = directory / "rewritten.md"
    _write_text(notes, _AUTOFIX_CONSERVATIVE_INPUT)
    _write_text(original, _AUTOFIX_CONSERVATIVE_INPUT)
    _run_main(lint_env, ("--mode", "autofix", str(notes)))
    assert notes.read_bytes() == original.read_bytes(), (
        "conservative rewrites require the explicit flag"
    )
    first_completed = _run_main(
        lint_env, ("--mode", "autofix", "--conservative", str(notes))
    )
    _result_object(first_completed, "first conservative autofix")
    actual = notes.read_text(encoding="utf-8")
    rewritten.write_bytes(notes.read_bytes())
    second_completed = _run_main(
        lint_env, ("--mode", "autofix", "--conservative", str(notes))
    )
    document = _result_object(second_completed, "second conservative autofix")
    changed = _changed_count(document, "second conservative autofix")
    assert (
        actual == _AUTOFIX_CONSERVATIVE_EXPECTED
        and changed == 0
        and notes.read_bytes() == rewritten.read_bytes()
    ), (
        f"rc={second_completed.returncode} changed={changed} "
        f"content=[{actual}] stderr=[{second_completed.stderr}]"
    )


def test_autofix_skips_binary_files_with_a_warning(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Autofix skips binary files with a binary-skipped warning."""
    blob = tmp_path / "autofix-binary" / "blob.bin"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(bytes([0, 1, 2, 255]))
    completed = _run_main(lint_env, ("--mode", "autofix", str(blob)))
    document = _result_object(completed, "autofix binary")
    warnings = ",".join(_warning_kinds(document, "autofix binary"))
    changed = _changed_count(document, "autofix binary")
    assert warnings == "binary-skipped" and changed == 0, (
        f"rc={completed.returncode} warnings={warnings} changed={changed} "
        f"stderr=[{completed.stderr}]"
    )


def test_all_seven_metrics_are_present(
    lint_env: _LintEnvironment,
) -> None:
    """Analysis reports all seven readability metrics."""
    completed = _run_main(lint_env, ("--analyze",), input_text=f"{_SAMPLE_TEXT}\n")
    document = _result_object(completed, "seven metrics")
    for key in _METRIC_KEYS:
        value = _field(document, key, "seven metrics")
        assert isinstance(value, (int, float)), (
            f"metric {key} is not numeric: {value!r}; stderr=[{completed.stderr}]"
        )


def test_familiar_word_list_excludes_common_words(
    lint_env: _LintEnvironment,
) -> None:
    """The familiar-word list excludes common words."""
    completed = _run_main(
        lint_env, ("--analyze",), input_text="the cat sat on the mat\n"
    )
    document = _result_object(completed, "familiar words")
    actual = str(_field(document, "difficult_words", "familiar words"))
    assert actual == "0", (
        f"rc={completed.returncode} actual=[{actual}] stderr=[{completed.stderr}]"
    )


def test_syllable_override_keeps_business_simple(
    lint_env: _LintEnvironment,
) -> None:
    """The syllable override keeps business out of complex words."""
    completed = _run_main(lint_env, ("--analyze",), input_text="business\n")
    document = _result_object(completed, "syllable override")
    actual = str(_field(document, "complex_words", "syllable override"))
    assert actual == "0", (
        f"rc={completed.returncode} actual=[{actual}] stderr=[{completed.stderr}]"
    )


def test_smog_is_withheld_below_ten_sentences(
    lint_env: _LintEnvironment,
) -> None:
    """SMOG stays withheld below ten sentences while six metrics remain."""
    sentence = (
        "The quick brown fox jumps over the lazy dog with a yellow ball, "
        "a good friend, a soft mat today."
    )
    completed = _run_main(
        lint_env,
        ("--analyze",),
        input_text="".join(f"{sentence}\n" for _ in range(8)),
    )
    document = _result_object(completed, "smog withheld")
    assert _field(document, "smog", "smog withheld") is None, (
        f"smog was not withheld: {_field(document, 'smog', 'smog withheld')!r}"
    )
    assert _field(document, "gated", "smog withheld") is False, (
        f"input was gated: gated={_field(document, 'gated', 'smog withheld')!r}"
    )
    for key in _SIX_METRIC_KEYS:
        value = _field(document, key, "smog withheld")
        assert isinstance(value, (int, float)), (
            f"metric {key} is not numeric: {value!r}; stderr=[{completed.stderr}]"
        )


def test_withheld_smog_keeps_the_band_verdict(
    lint_env: _LintEnvironment,
) -> None:
    """A withheld SMOG keeps the band verdict on valid input."""
    sentence = "The cat and the dog play with a ball on a soft mat today."
    completed = _run_main(
        lint_env,
        ("--analyze",),
        input_text="".join(f"{sentence}\n" for _ in range(9)),
    )
    document = _result_object(completed, "smog verdict")
    assert _field(document, "smog", "smog verdict") is None, (
        f"smog was not withheld: {_field(document, 'smog', 'smog verdict')!r}"
    )
    assert _field(document, "gated", "smog verdict") is False, (
        f"input was gated: gated={_field(document, 'gated', 'smog verdict')!r}"
    )
    assert _field(document, "scores_within_band", "smog verdict") is True, (
        f"scores_within_band={_field(document, 'scores_within_band', 'smog verdict')!r}"
    )
    for key in _SIX_METRIC_KEYS:
        value = _field(document, key, "smog verdict")
        assert isinstance(value, (int, float)), (
            f"metric {key} is not numeric: {value!r}; stderr=[{completed.stderr}]"
        )


def test_bands_json_declares_direction_for_every_metric() -> None:
    """Bands declare an explicit direction for all seven metrics."""
    document = _json_object(_BANDS_JSON.read_text(encoding="utf-8"), "bands.json")
    directions = _as_mapping(_field(document, "directions", "bands.json"), "directions")
    actual = " ".join(f"{key}:{directions[key]}" for key in sorted(directions))
    expected = "ari:above cli:above dale_chall:above fk:above flesch:below fog:above smog:above"
    assert actual == expected, f"actual=[{actual}] expected=[{expected}]"


def test_band_direction_controls_the_verdict(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Flipping a band direction flips the within-band verdict."""
    fixture = tmp_path / "bands-flipped.json"
    _make_direction_fixture(fixture)
    completed = _run_main(
        lint_env,
        ("--analyze", "--bands", str(fixture)),
        input_text=f"{_SAMPLE_TEXT}\n",
    )
    document = _result_object(completed, "flipped direction")
    actual = str(_field(document, "scores_within_band", "flipped direction"))
    assert actual == "False", (
        f"rc={completed.returncode} actual=[{actual}] stderr=[{completed.stderr}]"
    )


def test_default_config_carries_reference_bands(
    lint_env: _LintEnvironment,
) -> None:
    """The shipped default config carries the reference bands and validates."""
    document = _json_object(
        _DEFAULT_CONFIG.read_text(encoding="utf-8"), "config.default.json"
    )
    bands = _as_mapping(_field(document, "bands", "config.default.json"), "bands")
    parts: list[str] = []
    for key in sorted(bands):
        entry = _as_mapping(bands[key], f"bands.{key}")
        limit = _field(entry, "limit", f"bands.{key}")
        below = _field(entry, "below", f"bands.{key}")
        parts.append(f"{key}:{limit}:{str(below).lower()}")
    actual = " ".join(parts)
    expected = (
        "ari:13.5:false cli:14.5:false dale_chall:8.8:false fk:13.0:false "
        "flesch:35.0:true fog:13.5:false smog:13.0:false"
    )
    completed = _run_schema_check(lint_env, _DEFAULT_CONFIG, _CONFIG_SCHEMA)
    assert completed.returncode == 0 and actual == expected, (
        f"rc={completed.returncode} actual=[{actual}] schema=["
        f"{completed.stdout} {completed.stderr}]"
    )


def test_default_config_merges_under_repo_config(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Repo config merges over shipped defaults without dropping rules."""
    cfg = tmp_path / "merge.json"
    _write_text(cfg, '{"version":1,"rules":{"em-dash":{"severity":"error"}}}\n')
    completed = _run_main(lint_env, ("--effective-config", "--config", str(cfg)))
    document = _result_object(completed, "effective config")
    rules = _as_mapping(
        _field(document, "rules", "effective config"), "effective config.rules"
    )
    ids = ",".join(sorted(rules))
    em_dash = _as_mapping(
        _field(rules, "em-dash", "effective config.rules"), "rules.em-dash"
    )
    ai_filler = _as_mapping(
        _field(rules, "ai-filler", "effective config.rules"), "rules.ai-filler"
    )
    detail = " ".join(
        (
            str(_field(em_dash, "severity", "rules.em-dash")),
            str(_field(em_dash, "threshold", "rules.em-dash")),
            str(_field(ai_filler, "severity", "rules.ai-filler")),
        )
    )
    expected = (
        "ai-filler,em-dash,hedge,long-paragraph,long-sentence,nominalization,"
        "repeated-opening,rule-of-three"
    )
    assert ids == expected and detail == "error 0 warn", (
        f"rc={completed.returncode} ids=[{ids}] detail=[{detail}] "
        f"stderr=[{completed.stderr}]"
    )


def test_rule_severity_controls_findings(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """Rule severity off, warn, and error change the finding output."""
    cfg = tmp_path / "severity.json"
    input_text = f"The result is fast{_EM_DASH}reliable. The team shipped it today.\n"
    results = ""
    for level in ("off", "warn", "error"):
        _write_text(
            cfg,
            f'{{"version":1,"rules":{{"em-dash":{{"severity":"{level}"}}}}}}',
        )
        completed = _run_main(
            lint_env,
            ("--mode", "stdin", "--as", ".md", "--config", str(cfg)),
            input_text=input_text,
        )
        document = _result_object(completed, f"severity {level}")
        values = _finding_field_values(document, "em-dash", "severity")
        actual = ",".join(values) if values else "none"
        results += f" {level}={actual}"
    assert results == " off=none warn=warn error=error", f"results=[{results}]"


def test_vocabulary_rules_flag_filler_and_hedges(
    lint_env: _LintEnvironment,
) -> None:
    """Vocabulary rules flag filler words and hedges."""
    completed = _run_main(
        lint_env,
        ("--mode", "stdin", "--as", ".md"),
        input_text=(
            "We leverage the tool to showcase results. "
            "It might perhaps seem somewhat useful.\n"
        ),
    )
    document = _result_object(completed, "vocabulary rules")
    kinds = _finding_kinds(document, "vocabulary rules")
    assert "ai-filler" in kinds and "hedge" in kinds, (
        f"rc={completed.returncode} kinds=[{','.join(kinds)}] "
        f"stderr=[{completed.stderr}]"
    )


def test_punctuation_rules_flag_dash_and_rule_of_three(
    lint_env: _LintEnvironment,
) -> None:
    """Punctuation rules flag an em dash and a forced group of three."""
    completed = _run_main(
        lint_env,
        ("--mode", "stdin", "--as", ".md"),
        input_text=(
            f"The tool is fast, secure, and reliable{_EM_DASH}adoption grew.\n"
        ),
    )
    document = _result_object(completed, "punctuation rules")
    kinds = _finding_kinds(document, "punctuation rules")
    assert "em-dash" in kinds and "rule-of-three" in kinds, (
        f"rc={completed.returncode} kinds=[{','.join(kinds)}] "
        f"stderr=[{completed.stderr}]"
    )


def test_stdin_reads_utf8_with_non_utf8_stdio_encoding(
    lint_env: _LintEnvironment,
) -> None:
    """Stdin decodes as UTF-8 even when the stdio encoding is not UTF-8."""
    completed = _run_main(
        lint_env,
        ("--mode", "stdin", "--as", ".md"),
        input_text=(
            f"The tool is fast, secure, and reliable{_EM_DASH}adoption grew.\n"
        ),
        env_overrides={"PYTHONIOENCODING": "cp1252"},
    )
    document = _result_object(completed, "utf-8 stdin")
    kinds = _finding_kinds(document, "utf-8 stdin")
    assert "em-dash" in kinds, (
        f"rc={completed.returncode} kinds=[{','.join(kinds)}] "
        f"stderr=[{completed.stderr}]"
    )


def test_structure_rules_flag_four_patterns(
    lint_env: _LintEnvironment,
) -> None:
    """Structure rules flag long units, repeated openings, and nominalizations."""
    long_sentence = (
        "The " + " ".join(["useful"] * 100) + " details are documented here."
    )
    paragraph = (
        f"{long_sentence} The approach needs a second look before release. "
        "The approach also needs a name that fits. "
        "The implementation and configuration required evaluation of optimization."
    )
    completed = _run_main(
        lint_env,
        ("--mode", "stdin", "--as", ".md"),
        input_text=f"{paragraph}\n",
    )
    document = _result_object(completed, "structure rules")
    kinds = _finding_kinds(document, "structure rules")
    for required in (
        "long-sentence",
        "long-paragraph",
        "repeated-opening",
        "nominalization",
    ):
        assert required in kinds, (
            f"rc={completed.returncode} kinds=[{','.join(kinds)}] "
            f"stderr=[{completed.stderr}]"
        )


def test_both_entry_points_agree_on_findings(
    lint_env: _LintEnvironment, tmp_path: Path
) -> None:
    """The script and python -m writing_lint agree on findings."""
    notes = tmp_path / "entry-points" / "notes.md"
    _write_text(notes, f"{_HARD_TEXT}\n")
    script = _run_main(lint_env, ("--mode", "files", str(notes)))
    module = _run_module(lint_env, ("--mode", "files", str(notes)))
    assert (
        script.returncode == 0
        and module.returncode == 0
        and script.stdout == module.stdout
    ), (
        f"rc={script.returncode} module_rc={module.returncode} "
        f"script=[{script.stdout[:160]}] module=[{module.stdout[:160]}] "
        f"stderr=[{module.stderr}]"
    )


def test_abbreviation_aware_sentence_splitting(
    lint_env: _LintEnvironment,
) -> None:
    """Sentence splitting keeps abbreviations intact."""
    completed = _run_main(
        lint_env,
        ("--sentences",),
        input_text="We used e.g. sample data. The next sentence is here.\n",
    )
    assert completed.returncode == 0, (
        f"rc={completed.returncode} stdout=[{completed.stdout}] "
        f"stderr=[{completed.stderr}]"
    )
    assert completed.stdout.strip(), f"empty stdout; stderr=[{completed.stderr}]"
    try:
        parsed: object = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"invalid JSON: {exc}; stdout=[{completed.stdout}] "
            f"stderr=[{completed.stderr}]"
        ) from exc
    sentences = _as_list(parsed, "sentences")
    first = sentences[0] if sentences else None
    actual = f"{len(sentences)} | {first}"
    assert actual == "2 | We used e.g. sample data", (
        f"rc={completed.returncode} actual=[{actual}] stderr=[{completed.stderr}]"
    )


def test_markup_cleaning_removes_links_code_and_tables(
    lint_env: _LintEnvironment,
) -> None:
    """Markdown cleaning keeps link labels but drops code, targets, and tables."""
    markup = (
        "# Notes\n"
        "The [quick fox](https://example.invalid) jumps over the lazy dog.\n"
        "`inline code` and more words here.\n"
        "| col |\n"
        "| --- |\n"
        "| table content stays out |\n"
        "```text\n"
        "fenced content stays out\n"
        "```\n"
    )
    completed = _run_main(lint_env, ("--extract",), input_text=markup)
    document = _result_object(completed, "markup cleaning")
    prose = _field(document, "prose", "markup cleaning")
    assert isinstance(prose, str), f"prose is not a string: {prose!r}"
    excluded = (
        "example.invalid",
        "inline code",
        "table content",
        "fenced content",
    )
    assert "quick fox" in prose and all(item not in prose for item in excluded), (
        f"rc={completed.returncode} prose=[{prose}] stderr=[{completed.stderr}]"
    )
