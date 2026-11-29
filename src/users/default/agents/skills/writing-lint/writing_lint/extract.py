"""Prose extraction for Markdown, code, and data files."""

import ast
import io
import json
import re
import tokenize
import tomllib
from pathlib import Path
from typing import Any

from .config import WritingLintError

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
SKIPPED_DIRECTORIES = frozenset(
    {".git", ".venv", "__pycache__", "dist", "node_modules", "target"}
)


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


def clean_markup(text: str) -> str:
    """Drop markup that carries no reading difficulty."""
    body = text
    body = re.sub(r"```.*?```", " ", body, flags=re.DOTALL)
    body = re.sub(r"~~~.*?~~~", " ", body, flags=re.DOTALL)
    body = re.sub(r"`[^`]*`", " ", body)
    body = re.sub(r"\$\$.*?\$\$", " ", body, flags=re.DOTALL)
    body = re.sub(r"\$[^$]*\$", " ", body)
    body = re.sub(r"<!--.*?-->", " ", body, flags=re.DOTALL)
    body = re.sub(r"<[^>]+>", " ", body)
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", body)
    body = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", body)
    body = re.sub(r"\{@\{(.*?)\}@\}", r"\1", body, flags=re.DOTALL)
    body = re.sub(r"^\s*\|.*$", "", body, flags=re.MULTILINE)
    body = re.sub(r"^\s*[-:]+\s*$", "", body, flags=re.MULTILINE)
    body = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", body, flags=re.MULTILINE)
    return body.replace("|", " ")


def extract_prose(text: str, extension: str) -> str:
    """Return prose with file markup and inline decoration removed."""
    return clean_markup(prose_from_lines(text, extract_prose_lines(text, extension)))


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


def make_warning(kind: str, path: str, detail: str) -> dict[str, str]:
    return {"detail": detail, "kind": kind, "path": path}
