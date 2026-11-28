#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "jsonschema==4.26.0",
#   "nltk==3.10.4",
#   "textstat==0.7.10",
# ]
# ///
"""Deterministic readability checks for human-facing text."""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import sys
import tokenize
from pathlib import Path
from typing import Any

import jsonschema
import nltk
import textstat
import tomllib

CURRENT_CONFIG_VERSION = 1
MODES = ("files", "stdin", "sweep", "diff", "autofix", "migrate-config")
SCOPES = ("md", "md+code", "all")
MD_EXTENSIONS = frozenset({".md", ".markdown"})
CODE_EXTENSIONS = frozenset(
    {
        ".bash",
        ".c",
        ".cc",
        ".cs",
        ".cpp",
        ".css",
        ".go",
        ".h",
        ".java",
        ".js",
        ".jsx",
        ".kt",
        ".nix",
        ".pl",
        ".ps1",
        ".psm1",
        ".py",
        ".rb",
        ".rs",
        ".scss",
        ".sh",
        ".swift",
        ".ts",
        ".tsx",
        ".zsh",
    }
)
DATA_EXTENSIONS = frozenset({".json", ".jsonc", ".toml", ".yaml", ".yml"})
HASH_COMMENT_EXTENSIONS = frozenset(
    {".bash", ".nix", ".pl", ".ps1", ".psm1", ".rb", ".sh", ".zsh"}
)
SLASH_COMMENT_EXTENSIONS = frozenset(
    {
        ".c",
        ".cc",
        ".cpp",
        ".cs",
        ".css",
        ".go",
        ".h",
        ".java",
        ".js",
        ".jsx",
        ".kt",
        ".rs",
        ".scss",
        ".swift",
        ".ts",
        ".tsx",
    }
)
SUPPRESSION_MARKER = "agents-skill-writing-lint:"
SUPPRESSION_RE = re.compile(
    re.escape(SUPPRESSION_MARKER) + r"\s*([a-z][a-z-]*)\[([^\]]+)\]\s*:\s*(\S.*?)\s*$"
)
SKIPPED_DIRECTORIES = frozenset(
    {".git", ".venv", "__pycache__", "dist", "node_modules", "target"}
)
LONG_SENTENCE_WORDS = 30
FLAGGED_PHRASES = {
    "additionally": "also",
    "in order to": "to",
    "leverage": "use",
    "utilize": "use",
    "utilized": "used",
    "utilizes": "uses",
}
CONFIG_RELATIVE_PATH = Path(".agents/skills/writing-lint/config.json")
SCHEMA_PATH = Path(__file__).with_name("config.schema.json")
BANDS_PATH = Path(__file__).with_name("bands.json")
MINIMUM_SENTENCES = 8
MINIMUM_WORDS = 120
BAND_PROFILES = ("commit-message", "general", "technical-docs")
SCORE_FUNCTIONS = {
    "ari": textstat.automated_readability_index,
    "cli": textstat.coleman_liau_index,
    "dale_chall": textstat.dale_chall_readability_score,
    "flesch": textstat.flesch_reading_ease,
    "fk": textstat.flesch_kincaid_grade,
    "fog": textstat.gunning_fog,
    "smog": textstat.smog_index,
}


class WritingLintError(Exception):
    """A user-correctable failure in the writing-lint CLI."""


def read_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WritingLintError(f"cannot read config {path}: {exc}") from exc
    if not isinstance(config, dict):
        raise WritingLintError(f"config {path} must be a JSON object")
    return config


def validate_config(config: dict[str, Any]) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(config), key=lambda error: list(error.path))
    if errors:
        details = "; ".join(
            f"{'/'.join(str(part) for part in error.path) or 'config'}: {error.message}"
            for error in errors
        )
        raise WritingLintError(f"invalid config: {details}")


def migrate_config(config: dict[str, Any]) -> dict[str, Any]:
    version = config.get("version")
    # WHY the exact type check: bool compares equal to 0, but false is not version 0.
    if version is None or (type(version) is int and version == 0):
        migrated = {key: value for key, value in config.items() if key != "version"}
        migrated["version"] = CURRENT_CONFIG_VERSION
        validate_config(migrated)
        return migrated
    validate_config(config)
    return dict(config)


def require_corpus() -> None:
    # WHY: textstat 0.7.10 calls nltk.download('cmudict', quiet=True) for English
    # syllable counts (textstat/backend/utils/_get_cmudict.py), so a missing
    # corpus would turn a check into a runtime download.
    try:
        nltk.data.find("corpora/cmudict")
    except LookupError as exc:
        raise WritingLintError(
            "cmudict corpus not found; set NLTK_DATA to a directory containing corpora/cmudict"
        ) from exc


def load_bands() -> dict[str, Any]:
    try:
        bands = json.loads(BANDS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WritingLintError(f"cannot read bands {BANDS_PATH}: {exc}") from exc
    if not isinstance(bands, dict) or not isinstance(bands.get("profiles"), dict):
        raise WritingLintError(f"bands {BANDS_PATH} must be an object with profiles")
    return bands["profiles"]


def analyze_text(text: str, profile: str) -> dict[str, Any]:
    # WHY: textstat 0.7.10 downloads cmudict on demand; the corpus probe must
    # finish before any formula can reach that download path.
    require_corpus()
    profiles = load_bands()
    if profile not in profiles:
        raise WritingLintError(f"unknown band profile '{profile}'")
    words = textstat.lexicon_count(text)
    sentences = textstat.sentence_count(text)
    result: dict[str, Any] = {
        "ari": None,
        "band": dict(profiles[profile]),
        "cli": None,
        "dale_chall": None,
        "flesch": None,
        "fk": None,
        "fog": None,
        "gated": words < MINIMUM_WORDS or sentences < MINIMUM_SENTENCES,
        "minimum_sentences": MINIMUM_SENTENCES,
        "minimum_words": MINIMUM_WORDS,
        "profile": profile,
        "scores_within_band": None,
        "sentences": sentences,
        "smog": None,
        "words": words,
    }
    if result["gated"]:
        return result
    for name, formula in SCORE_FUNCTIONS.items():
        result[name] = round(formula(text), 2)
    band = result["band"]
    result["scores_within_band"] = result["flesch"] >= band["flesch_min"] and all(
        result[name] <= band[f"{name}_max"]
        for name in SCORE_FUNCTIONS
        if name != "flesch"
    )
    return result


def normalized_extension(value: str) -> str:
    suffix = value if value.startswith(".") else f".{value}"
    return suffix.lower()


def read_source(path: Path) -> tuple[str, str | None]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise WritingLintError(f"cannot read {path}: {exc}") from exc
    if b"\0" in data:
        return "", "binary-skipped"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return "", "binary-skipped"


def is_table_line(line: str) -> bool:
    stripped = line.strip()
    if stripped.startswith("|"):
        return True
    return "|" in stripped and set(stripped) <= set("|-: \t")


def markdown_prose_lines(text: str) -> list[int]:
    lines = text.splitlines()
    frontmatter_end = 0
    if lines and lines[0].strip() == "---":
        frontmatter_end = 1
        for number, line in enumerate(lines[1:], 2):
            if line.strip() == "---":
                frontmatter_end = number
                break
    prose: list[int] = []
    fence_character = ""
    fence_length = 0
    in_html_comment = False
    for number, line in enumerate(lines, 1):
        stripped = line.strip()
        if number <= frontmatter_end:
            continue
        if fence_character:
            if stripped.startswith(fence_character * fence_length):
                fence_character = ""
            continue
        fence = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence:
            fence_character = fence.group(1)[0]
            fence_length = len(fence.group(1))
            continue
        if in_html_comment:
            if "-->" in line:
                in_html_comment = False
            continue
        if "<!--" in line:
            in_html_comment = "-->" not in line.split("<!--", 1)[1]
            continue
        if is_table_line(line):
            continue
        prose.append(number)
    return prose


def python_prose_lines(text: str) -> list[int]:
    lines = text.splitlines()
    marked: set[int] = set()
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                marked.update(range(token.start[0], token.end[0] + 1))
    except (IndentationError, SyntaxError, tokenize.TokenError):
        pass
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if not isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                continue
            body = node.body
            if not body:
                continue
            first = body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                end = first.end_lineno or first.lineno
                marked.update(range(first.lineno, end + 1))
    return [number for number in range(1, len(lines) + 1) if number in marked]


def comment_prose_lines(text: str, style: str) -> list[int]:
    start_marker = "<#" if style == "powershell" else "/*"
    end_marker = "#>" if style == "powershell" else "*/"
    marked: set[int] = set()
    in_block = False
    for number, line in enumerate(text.splitlines(), 1):
        if in_block:
            marked.add(number)
            in_block = end_marker not in line
            continue
        index = 0
        quote = ""
        while index < len(line):
            character = line[index]
            if quote:
                if character == "\\" and style == "slash":
                    index += 2
                    continue
                if character == quote:
                    quote = ""
                index += 1
                continue
            if character in ("'", '"', "`"):
                quote = character
                index += 1
                continue
            if line.startswith(start_marker, index):
                marked.add(number)
                in_block = end_marker not in line[index + len(start_marker) :]
                break
            if style == "slash" and line.startswith("//", index):
                marked.add(number)
                break
            if style in ("hash", "powershell") and character == "#":
                marked.add(number)
                break
            index += 1
    return sorted(marked)


def strip_json_comments(text: str) -> str:
    output: list[str] = []
    index = 0
    in_string = False
    escaped = False
    while index < len(text):
        character = text[index]
        if in_string:
            output.append(character)
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            index += 1
            continue
        if character == '"':
            in_string = True
            output.append(character)
            index += 1
            continue
        if text.startswith("//", index) or text.startswith("/*", index):
            block = text.startswith("/*", index)
            terminator = "*/" if block else "\n"
            end = text.find(terminator, index + 2)
            end = len(text) if end < 0 else end + (2 if block else 0)
            for position in range(index, end):
                output.append("\n" if text[position] == "\n" else " ")
            index = end
            continue
        output.append(character)
        index += 1
    return "".join(output)


def collect_string_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [
            item for child in value.values() for item in collect_string_values(child)
        ]
    if isinstance(value, list):
        return [item for child in value for item in collect_string_values(child)]
    return []


def data_prose_lines(text: str, extension: str) -> list[int]:
    lines = text.splitlines()
    values: list[str] = []
    if extension in (".json", ".jsonc"):
        source = strip_json_comments(text) if extension == ".jsonc" else text
        try:
            values = collect_string_values(json.loads(source))
        except json.JSONDecodeError:
            return []
    elif extension == ".toml":
        try:
            values = collect_string_values(tomllib.loads(text))
        except tomllib.TOMLDecodeError:
            return []
    else:
        for line in lines:
            if not line.strip() or line.strip().startswith("#"):
                continue
            item = re.match(r"^\s*-\s+(.*)$", line)
            field = re.match(r"^\s*[^:#]+:\s*(.*)$", line)
            if item:
                values.append(item.group(1).strip())
            elif field:
                value_text = field.group(1).split(" #", 1)[0].strip()
                value_text = value_text.strip("'\"")
                if value_text and value_text not in ("|", ">", "|-", ">-"):
                    values.append(value_text)
    located: set[int] = set()
    for value in values:
        for number, line in enumerate(lines, 1):
            if value and value in line:
                located.add(number)
                break
    return sorted(located)


def extract_prose_lines(text: str, extension: str) -> list[int]:
    if extension in MD_EXTENSIONS:
        return markdown_prose_lines(text)
    if extension == ".py":
        return python_prose_lines(text)
    if extension in HASH_COMMENT_EXTENSIONS:
        return comment_prose_lines(
            text, "powershell" if extension in (".ps1", ".psm1") else "hash"
        )
    if extension in SLASH_COMMENT_EXTENSIONS:
        return comment_prose_lines(text, "slash")
    if extension in DATA_EXTENSIONS:
        return data_prose_lines(text, extension)
    return list(range(1, len(text.splitlines()) + 1))


def prose_from_lines(text: str, numbers: list[int]) -> str:
    wanted = set(numbers)
    return "\n".join(
        line for number, line in enumerate(text.splitlines(), 1) if number in wanted
    )


def parse_suppressions(text: str) -> list[dict[str, Any]]:
    suppressions: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if SUPPRESSION_MARKER not in line:
            continue
        # WHY: the HTML comment terminator must not be read as the reason.
        candidate = line.split("-->", 1)[0]
        match = SUPPRESSION_RE.search(candidate)
        if match is None:
            suppressions.append(
                {
                    "detail": "suppression marker has no reason",
                    "line": number,
                    "reason": None,
                    "rule": None,
                    "scope": None,
                    "valid": False,
                }
            )
            continue
        suppressions.append(
            {
                "detail": "reasoned suppression",
                "line": number,
                "reason": match.group(3).strip(),
                "rule": match.group(2),
                "scope": match.group(1),
                "valid": True,
            }
        )
    return suppressions


def analyze_source(
    text: str, extension: str, path: str, profile: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    # WHY: every analysis path must finish the corpus probe before textstat can
    # reach its on-demand nltk.download call.
    require_corpus()
    prose = prose_from_lines(text, extract_prose_lines(text, extension))
    analysis = analyze_text(prose, profile)
    suppressions = parse_suppressions(text)
    findings: list[dict[str, Any]] = []
    for suppression in suppressions:
        if not suppression["valid"]:
            findings.append(
                {
                    "detail": suppression["detail"],
                    "kind": "suppression-without-reason",
                    "line": suppression["line"],
                    "path": path,
                }
            )
    exempt = any(
        item["valid"]
        and item["scope"] in ("ignore-file", "ignore-line")
        and item["rule"] in ("*", "readability")
        for item in suppressions
    )
    if not analysis["gated"] and not analysis["scores_within_band"] and not exempt:
        findings.append(
            {
                "detail": (
                    f"prose outside the {profile} band (flesch={analysis['flesch']})"
                ),
                "kind": "readability",
                "line": None,
                "path": path,
            }
        )
    result = {
        "analysis": analysis,
        "path": path,
        "suppressions": suppressions,
    }
    return result, findings


def make_warning(kind: str, path: str, detail: str) -> dict[str, str]:
    return {"detail": detail, "kind": kind, "path": path}


def selected_extensions(scope: str, extra: list[str]) -> set[str]:
    selected: set[str] = set()
    if scope in ("md", "md+code", "all"):
        selected |= MD_EXTENSIONS
    if scope in ("md+code", "all"):
        selected |= CODE_EXTENSIONS
    if scope == "all":
        selected |= DATA_EXTENSIONS
    return selected | {normalized_extension(item) for item in extra}


def candidate_files(paths: list[str]) -> list[Path]:
    candidates: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_file():
            candidates.append(path)
            continue
        if not path.is_dir():
            raise WritingLintError(f"path does not exist: {raw}")
        for child in path.rglob("*"):
            if not child.is_file():
                continue
            if any(part in SKIPPED_DIRECTORIES for part in child.parts):
                continue
            candidates.append(child)
    return sorted(set(candidates), key=str)


def parse_diff(text: str) -> tuple[list[tuple[str, str]], list[dict[str, str]]]:
    sections: list[tuple[str, str]] = []
    warnings: list[dict[str, str]] = []
    path = "<diff>"
    added: list[str] = []
    for line in text.splitlines():
        if line.startswith("+++ "):
            if added:
                sections.append((path, "\n".join(added)))
            header = line[4:].split("\t", 1)[0].strip()
            path = "<diff>" if header == "/dev/null" else header.removeprefix("b/")
            added = []
            continue
        if line.startswith(("Binary files ", "GIT binary patch")):
            warnings.append(make_warning("binary-skipped", path, "binary diff"))
            continue
        if line.startswith("+") and not line.startswith("+++"):
            added.append(line[1:])
    if added:
        sections.append((path, "\n".join(added)))
    return sections, warnings


def mechanical_line(line: str, extension: str) -> str:
    fixed = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", line.rstrip())
    if extension in MD_EXTENSIONS:
        heading = re.match(r"^(\s{0,3}#{1,6}\s+)(.+)$", fixed)
        if heading and heading.group(2)[0].islower():
            fixed = (
                heading.group(1) + heading.group(2)[0].upper() + heading.group(2)[1:]
            )
        fixed = re.sub(r"^(\s*)[-*+](?=\s)", r"\1-", fixed)
    return fixed


def paragraph_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped or SUPPRESSION_MARKER in line:
        return False
    if re.match(r"^\s{0,3}#{1,6}\s", line):
        return False
    if re.match(r"^\s*[-*+]\s", line):
        return False
    return not (stripped.startswith("|") or re.match(r"^\s*(`{3,}|~{3,})", line))


def split_long_sentences(text: str) -> tuple[str, int]:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    rewritten: list[str] = []
    changes = 0
    for sentence in sentences:
        conjunction = re.search(r",\s+(and|but|so|yet)\s+", sentence)
        if len(sentence.split()) > LONG_SENTENCE_WORDS and conjunction is not None:
            head = sentence[: conjunction.start()].rstrip()
            tail = sentence[conjunction.end() :]
            if (
                len(head.split()) <= LONG_SENTENCE_WORDS
                and len(tail.split()) <= LONG_SENTENCE_WORDS
            ):
                rewritten.append(head + ".")
                rewritten.append(tail[0].upper() + tail[1:])
                changes += 1
                continue
        rewritten.append(sentence)
    return " ".join(rewritten), changes


def conservative_line(line: str) -> tuple[str, int]:
    changes = 0
    for phrase, replacement in FLAGGED_PHRASES.items():
        pattern = re.compile(r"\b" + re.escape(phrase) + r"\b", re.IGNORECASE)

        def replace(match: re.Match[str], replacement: str = replacement) -> str:
            nonlocal changes
            changes += 1
            if match.group(0)[0].isupper():
                return replacement[0].upper() + replacement[1:]
            return replacement

        line = pattern.sub(replace, line)
    line, splits = split_long_sentences(line)
    return line, changes + splits


def apply_fixes(
    text: str, extension: str, allow_conservative: bool
) -> tuple[str, int, int]:
    lines = text.splitlines()
    numbers = set(extract_prose_lines(text, extension))
    updated = list(lines)
    mechanical = 0
    conservative = 0
    for number in sorted(numbers):
        line = lines[number - 1]
        if SUPPRESSION_MARKER in line:
            continue
        fixed = mechanical_line(line, extension)
        if allow_conservative:
            fixed, rewrites = conservative_line(fixed)
            conservative += rewrites
        if fixed != line:
            updated[number - 1] = fixed
            mechanical += 1
    output: list[str] = []
    index = 0
    while index < len(updated):
        number = index + 1
        if (
            extension in MD_EXTENSIONS
            and number in numbers
            and paragraph_line(updated[index])
        ):
            group = [updated[index]]
            following = index + 1
            while (
                following < len(updated)
                and following + 1 in numbers
                and paragraph_line(updated[following])
            ):
                group.append(updated[following])
                following += 1
            if len(group) > 1:
                output.append(" ".join(group))
                mechanical += len(group) - 1
                index = following
                continue
        output.append(updated[index])
        index += 1
    separator = "\r\n" if "\r\n" in text else "\n"
    ending = separator if text.endswith(("\n", "\r")) else ""
    return separator.join(output) + ending, mechanical, conservative


def write_result(config: dict[str, Any], output: Path | None) -> None:
    text = json.dumps(config, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    try:
        if output is None:
            sys.stdout.write(text)
        else:
            output.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise WritingLintError(f"cannot write result: {exc}") from exc


def run_files(paths: list[str], profile: str) -> dict[str, Any]:
    require_corpus()
    findings: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    known = MD_EXTENSIONS | CODE_EXTENSIONS | DATA_EXTENSIONS
    for raw in paths:
        path = Path(raw)
        text, warning_kind = read_source(path)
        if warning_kind is not None:
            warnings.append(
                make_warning(warning_kind, str(path), "binary content skipped")
            )
            continue
        extension = normalized_extension(path.suffix)
        if extension not in known:
            warnings.append(
                make_warning("unknown-format", str(path), "treated as prose")
            )
        result, file_findings = analyze_source(text, extension, str(path), profile)
        results.append(result)
        findings.extend(file_findings)
    return {
        "findings": findings,
        "mode": "files",
        "profile": profile,
        "results": results,
        "warnings": warnings,
    }


def run_stdin(text: str, extension: str, profile: str) -> dict[str, Any]:
    result, findings = analyze_source(text, extension, "<stdin>", profile)
    return {
        "findings": findings,
        "mode": "stdin",
        "profile": profile,
        "results": [result],
        "warnings": [],
    }


def run_sweep(paths: list[str], args: argparse.Namespace) -> dict[str, Any]:
    require_corpus()
    selected = selected_extensions(args.scope, args.ext)
    extra = {normalized_extension(item) for item in args.ext}
    findings: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    for path in candidate_files(paths):
        text, warning_kind = read_source(path)
        if warning_kind is not None:
            warnings.append(
                make_warning(warning_kind, str(path), "binary content skipped")
            )
            continue
        extension = normalized_extension(path.suffix)
        if extension not in selected and args.scope != "all" and extension not in extra:
            continue
        if extension not in MD_EXTENSIONS | CODE_EXTENSIONS | DATA_EXTENSIONS:
            warnings.append(
                make_warning("unknown-format", str(path), "treated as prose")
            )
        result, file_findings = analyze_source(text, extension, str(path), args.profile)
        results.append(result)
        findings.extend(file_findings)
    return {
        "findings": findings,
        "mode": "sweep",
        "profile": args.profile,
        "results": results,
        "warnings": warnings,
    }


def run_diff(text: str, profile: str) -> dict[str, Any]:
    require_corpus()
    sections, warnings = parse_diff(text)
    findings: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    known = MD_EXTENSIONS | CODE_EXTENSIONS | DATA_EXTENSIONS
    for path, added in sections:
        extension = (
            ".md" if path == "<diff>" else normalized_extension(Path(path).suffix)
        )
        if extension not in known:
            warnings.append(make_warning("unknown-format", path, "treated as prose"))
        result, file_findings = analyze_source(added, extension, path, profile)
        results.append(result)
        findings.extend(file_findings)
    return {
        "findings": findings,
        "mode": "diff",
        "profile": profile,
        "results": results,
        "warnings": warnings,
    }


def run_autofix(paths: list[str], args: argparse.Namespace) -> dict[str, Any]:
    require_corpus()
    selected = selected_extensions(args.scope, args.ext)
    extra = {normalized_extension(item) for item in args.ext}
    changed: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    for path in candidate_files(paths):
        text, warning_kind = read_source(path)
        if warning_kind is not None:
            warnings.append(
                make_warning(warning_kind, str(path), "binary content skipped")
            )
            continue
        extension = normalized_extension(path.suffix)
        if extension not in selected and args.scope != "all" and extension not in extra:
            continue
        updated, mechanical, conservative = apply_fixes(
            text, extension, args.conservative
        )
        if updated == text:
            continue
        try:
            path.write_text(updated, encoding="utf-8")
        except OSError as exc:
            raise WritingLintError(f"cannot write {path}: {exc}") from exc
        changed.append(
            {
                "conservative": conservative,
                "mechanical": mechanical,
                "path": str(path),
            }
        )
    return {
        "changed": changed,
        "conservative": args.conservative,
        "mode": "autofix",
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="writing-lint",
        description="Deterministic readability checks for human-facing text.",
        epilog=(
            f"modes: {', '.join(MODES)}\n"
            "diff input: unified diff on stdin, added lines only\n"
            "autofix: mechanical fixes always; --conservative enables rewrites\n"
            f"suppression marker: {SUPPRESSION_MARKER} <rule>: <reason>\n"
            f"per-repo config: {CONFIG_RELATIVE_PATH}"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="files for files/autofix; roots for sweep (default: current directory)",
    )
    parser.add_argument("--mode", choices=MODES, help="operation to run")
    parser.add_argument(
        "--scope",
        choices=SCOPES,
        default="md+code",
        help="sweep/autofix file set (default: %(default)s)",
    )
    parser.add_argument(
        "--ext",
        action="append",
        default=[],
        metavar="EXT",
        help="add an extension to the selected scope (repeatable)",
    )
    parser.add_argument(
        "--as",
        dest="as_extension",
        default=".md",
        metavar="EXT",
        help="virtual extension for stdin extraction (default: %(default)s)",
    )
    parser.add_argument(
        "--conservative",
        action="store_true",
        help="allow conservative rewrites in autofix",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=CONFIG_RELATIVE_PATH,
        help="config file for migrate-config (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write JSON result here instead of stdout",
    )
    parser.add_argument(
        "--check-corpus",
        action="store_true",
        help="verify that NLTK can find the cmudict corpus and exit",
    )
    # WHY: hidden flags keep the documented mode list stable while giving
    # focused tests a deterministic seam for the engine and band profiles.
    parser.add_argument("--analyze", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--profile",
        choices=BAND_PROFILES,
        default="general",
        help="readability band profile (default: %(default)s)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.check_corpus:
            require_corpus()
            return 0
        if args.analyze:
            write_result(analyze_text(sys.stdin.read(), args.profile), None)
            return 0
        if args.mode is None:
            raise WritingLintError("no mode selected; run --help")
        if args.mode == "files":
            if not args.paths:
                raise WritingLintError("files mode needs at least one path")
            write_result(run_files(args.paths, args.profile), args.output)
        elif args.mode == "stdin":
            write_result(
                run_stdin(
                    sys.stdin.read(),
                    normalized_extension(args.as_extension),
                    args.profile,
                ),
                args.output,
            )
        elif args.mode == "sweep":
            write_result(run_sweep(args.paths or ["."], args), args.output)
        elif args.mode == "diff":
            write_result(run_diff(sys.stdin.read(), args.profile), args.output)
        elif args.mode == "autofix":
            if not args.paths:
                raise WritingLintError("autofix mode needs at least one path")
            write_result(run_autofix(args.paths, args), args.output)
        elif args.mode == "migrate-config":
            write_result(migrate_config(read_config(args.config)), args.output)
        else:
            raise WritingLintError(f"mode '{args.mode}' is not available; run --help")
        return 0
    except WritingLintError as exc:
        print(f"writing-lint: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
