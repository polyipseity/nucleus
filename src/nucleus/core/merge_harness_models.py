"""Merge LiteLLM model slots into harness config files.

The tool is registry-driven: src/nucleus_utils/configs/harness-models.json describes
each harness, the target config path, the owned slot, and the repo-relative
payload file that holds the desired slot value.

Contract:
- Only the owned slot's value is replaced. Everything outside it is
  byte-identical, including comments, key order, and trailing newlines.
- JSON/JSONC: replace the key's value span; JSONC comments outside the value
  survive because only the value span is rewritten.
- YAML: custom_providers is a list keyed by name; replace the litellm item,
  keep every other item verbatim.
- TOML: replace the [model_providers.litellm] table and the top-level
  model_provider scalar by surgical text splice. Refuse rather than
  reformatting unrelated bytes. The toml-notify kind replaces one owned
  top-level key (Codex's notify argv array) the same way, so unrelated
  config.toml keys survive.
- Missing target file is created with only the owned slot.
- Corrupt/unparseable file is a hard error naming file and parse position;
  never replaced.
- A managed method-1 config reaches this tool as a writable symlink into the
  tracked source tree. Drift is reported in --check mode, but write mode
  refuses to follow the link: the tracked source is the file to edit.
- --check writes nothing, compares live slot to payload, exits non-zero
  listing each drifting harness.
- --host limits host-split path maps to one host key, so activation never
  creates a config file for a platform that is not running.
"""

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

"""Public API of this module."""
__all__ = (
    "LITELLM_MASTER_KEY_PLACEHOLDER",
    "HarnessEntry",
    "MergeError",
    "main",
    "merge",
    "parse_args",
)


class MergeError(ValueError):
    """A harness merge/check failed safely."""


@dataclass(frozen=True)
class HarnessEntry:
    """Registry entry describing one harness config target and its owned slot."""

    harness: str
    path: str | dict[str, str]
    fmt: str
    slot: dict[str, Any]
    payload: str | dict[str, str]


def _repo_root() -> Path:
    """Return the repository root from this module's location."""
    return Path(__file__).resolve().parents[3]


def _default_registry() -> Path:
    # check-suppress:config-method: method 4 (runtime direct read) -- registry is data read by nucleus.core.merge_harness_models at runtime.
    """Return the default harness model registry path."""
    return _repo_root() / "src/nucleus_utils/configs/harness-models.json"


"""Placeholder token replaced with the LiteLLM master key in payloads."""
LITELLM_MASTER_KEY_PLACEHOLDER = "__NUCLEUS_LITELLM_MASTER_KEY__"
# pi payload uses env interpolation (${LITELLM_MASTER_KEY}) instead of the
# placeholder, so _substitute_master_key is a no-op for pi. vscode and codex
# still carry __NUCLEUS_LITELLM_MASTER_KEY__ and need literal substitution.


def _eprint(msg: str) -> None:
    """Write one diagnostic line to stderr with the tool prefix."""
    print(f"merge-harness-models: {msg}", file=sys.stderr)


def _read_master_key(path: Path) -> str:
    """Read and validate the LiteLLM master key file."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise MergeError(f"litellm master key file not found: {path}") from exc
    except OSError as exc:
        raise MergeError(f"cannot read litellm master key file {path}: {exc}") from exc
    key = raw.strip()
    if not key:
        raise MergeError(f"litellm master key file is empty: {path}")
    return key


def _substitute_master_key(value: Any, key: str | None, source: str) -> Any:
    """Recursively replace the master key placeholder in a payload value."""
    if isinstance(value, str):
        if LITELLM_MASTER_KEY_PLACEHOLDER in value:
            if key is None:
                raise MergeError(
                    f"{source} contains {LITELLM_MASTER_KEY_PLACEHOLDER} but no --litellm-master-key-file was provided"
                )
            return value.replace(LITELLM_MASTER_KEY_PLACEHOLDER, key)
        return value
    if isinstance(value, list):
        return [_substitute_master_key(v, key, source) for v in value]
    if isinstance(value, dict):
        return {k: _substitute_master_key(v, key, source) for k, v in value.items()}
    return value


def _load_json_file(path: Path, label: str) -> Any:
    """Read and parse one JSON file with labeled error reporting."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise MergeError(f"{label} not found: {path}") from exc
    except OSError as exc:
        raise MergeError(f"cannot read {label} {path}: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MergeError(
            f"invalid JSON in {label} {path}: line {exc.lineno} column {exc.colno}: {exc.msg}"
        ) from exc


def _load_registry(path: Path) -> list[HarnessEntry]:
    """Load and validate the harness registry entries."""
    data = _load_json_file(path, "registry")
    if not isinstance(data, dict):
        raise MergeError(f"registry must be a top-level object: {path}")
    entries = data.get("harnesses")
    if not isinstance(entries, list):
        raise MergeError(f"registry.harnesses must be a list: {path}")
    out: list[HarnessEntry] = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise MergeError(f"registry.harnesses[{i}] must be an object")
        harness = entry.get("harness")
        target_path = entry.get("path")
        fmt = entry.get("format")
        slot = entry.get("slot")
        payload = entry.get("payload")
        if not isinstance(harness, str) or not harness.strip():
            raise MergeError(f"registry.harnesses[{i}] missing harness id")
        if not isinstance(target_path, (str, dict)):
            raise MergeError(f"registry.harnesses[{i}] path must be string or host map")
        if isinstance(target_path, dict):
            for k, v in target_path.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    raise MergeError(
                        f"registry.harnesses[{i}] path map must be string:string"
                    )
        if fmt not in {"json", "jsonc", "yaml", "toml"}:
            raise MergeError(
                f"registry.harnesses[{i}] format must be json|jsonc|yaml|toml"
            )
        if not isinstance(slot, dict):
            raise MergeError(f"registry.harnesses[{i}] slot must be an object")
        if isinstance(payload, str):
            if not payload.strip():
                raise MergeError(f"registry.harnesses[{i}] missing payload")
            payload_norm: str | dict[str, str] = cast("str", payload).strip()
        elif isinstance(payload, dict):
            if not payload or not all(
                isinstance(k, str) and isinstance(v, str) and v.strip()
                for k, v in payload.items()
            ):
                raise MergeError(
                    f"registry.harnesses[{i}] payload map must be string:string"
                )
            payload_norm = {k: v.strip() for k, v in payload.items()}
        else:
            raise MergeError(
                f"registry.harnesses[{i}] payload must be string or host map"
            )
        out.append(
            HarnessEntry(
                harness=harness.strip(),
                path=target_path,
                fmt=fmt,
                slot=slot,
                payload=payload_norm,
            )
        )
    return out


def _resolve_repo_path(repo_root: Path, raw: str) -> Path:
    """Resolve a registry path relative to the repository root."""
    p = Path(raw)
    if p.is_absolute():
        return p
    return (repo_root / p).resolve()


def _resolve_home_path(raw: str, home: Path) -> Path:
    # WHY: resolve() follows a method-1 symlink into the tracked source, which
    # hides the link from the write-through guard. absolute() keeps the logical
    # target path and still makes it independent of the caller's cwd.
    """Resolve a target path against home without following symlinks."""
    if raw.startswith("~/"):
        return (home / raw[2:]).absolute()
    p = Path(raw)
    if p.is_absolute():
        return p
    return (home / p).absolute()


def _json_text(value: Any) -> str:
    """Render a value as indented JSON with a trailing newline."""
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _json_compact(value: Any) -> str:
    """Render a value as compact JSON without a trailing newline."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _payload_value(entry: HarnessEntry, repo_root: Path) -> Any:
    """Load and normalize the payload file for one harness entry."""
    payload = entry.payload
    if not isinstance(payload, str):
        raise MergeError(f"{entry.harness}: payload is a host map, not a file path")
    payload_path = _resolve_repo_path(repo_root, payload)
    raw = payload_path.read_text(encoding="utf-8")
    try:
        if entry.fmt == "yaml":
            value = yaml.safe_load(raw)
        elif entry.fmt == "toml":
            try:
                value = tomllib.loads(raw)
            except Exception as exc:
                raise MergeError(
                    f"invalid TOML in payload {payload_path}: {exc}"
                ) from exc
        else:
            value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MergeError(
            f"invalid JSON in payload {payload_path}: line {exc.lineno} column {exc.colno}: {exc.msg}"
        ) from exc
    except yaml.YAMLError as exc:
        raise MergeError(f"invalid YAML in payload {payload_path}: {exc}") from exc
    if entry.fmt == "toml" and entry.slot.get("kind") == "toml-provider-table":
        top_key = entry.slot.get("topLevelKey")
        table = entry.slot.get("table")
        normalized: dict[str, Any] = {}
        if isinstance(top_key, str) and top_key in value:
            normalized[top_key] = value[top_key]
        if isinstance(table, str):
            current: Any = value
            found = True
            for part in table.split("."):
                if not isinstance(current, dict) or part not in current:
                    found = False
                    break
                current = current[part]
            if found and isinstance(current, dict):
                normalized[table] = current
        value = normalized
    if entry.fmt == "toml" and entry.slot.get("kind") == "toml-notify":
        key = entry.slot.get("key")
        if not isinstance(key, str) or not key:
            raise MergeError(f"toml-notify slot missing key for {entry.harness}")
        if not isinstance(value, dict) or key not in value:
            raise MergeError(f"toml-notify payload missing '{key}' for {entry.harness}")
        value = {key: value[key]}
    return value


# ---- JSON/JSONC value-span replacement ------------------------------------


def _skip_ws(text: str, i: int) -> int:
    """Skip JSON whitespace and return the next offset."""
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    return i


def _skip_string(text: str, i: int) -> int:
    """Skip a JSON string literal and return the offset after its closing quote."""
    if i >= len(text) or text[i] != '"':
        raise MergeError(f"expected JSON string at offset {i}")
    i += 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        i += 1
        if ch == '"':
            return i
    raise MergeError("unterminated JSON string")


def _skip_line_comment(text: str, i: int) -> int:
    """Skip a line comment through the end of its line."""
    j = text.find("\n", i + 2)
    return len(text) if j < 0 else j + 1


def _skip_block_comment(text: str, i: int) -> int:
    """Skip a block comment and return the offset after it."""
    j = text.find("*/", i + 2)
    if j < 0:
        raise MergeError("unterminated block comment")
    return j + 2


def _skip_ws_comments(text: str, i: int, allow_comments: bool) -> int:
    """Skip whitespace and optional comments in JSON or JSONC text."""
    while i < len(text):
        j = _skip_ws(text, i)
        if allow_comments and text.startswith("//", j):
            i = _skip_line_comment(text, j)
            continue
        if allow_comments and text.startswith("/*", j):
            i = _skip_block_comment(text, j)
            continue
        return j
    return len(text)


def _consume_json_value(text: str, i: int, allow_comments: bool, path: Path) -> int:
    """Return the offset after one JSON value starting at the given index."""
    i = _skip_ws_comments(text, i, allow_comments)
    if i >= len(text):
        raise MergeError(f"unexpected end of JSON in {path}")
    ch = text[i]
    if ch == '"':
        return _skip_string(text, i)
    if ch in "-0123456789":
        m = re.match(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?", text[i:])
        if not m:
            raise MergeError(f"invalid number in {path} at offset {i}")
        return i + m.end()
    if text.startswith("true", i):
        return i + 4
    if text.startswith("false", i):
        return i + 5
    if text.startswith("null", i):
        return i + 4
    if ch == "[":
        return _consume_json_array(text, i, allow_comments, path)
    if ch == "{":
        return _consume_json_object(text, i, allow_comments, path)
    line = text.count("\n", 0, i) + 1
    col = i - (text.rfind("\n", 0, i) + 1) + 1
    raise MergeError(f"invalid JSON token in {path}: line {line} column {col}")


def _consume_json_array(text: str, i: int, allow_comments: bool, path: Path) -> int:
    """Return the offset after one JSON array."""
    if i >= len(text) or text[i] != "[":
        raise MergeError(f"expected JSON array in {path} at offset {i}")
    i = _skip_ws_comments(text, i + 1, allow_comments)
    if i < len(text) and text[i] == "]":
        return i + 1
    while i < len(text):
        i = _consume_json_value(text, i, allow_comments, path)
        i = _skip_ws_comments(text, i, allow_comments)
        if i < len(text) and text[i] == ",":
            i = _skip_ws_comments(text, i + 1, allow_comments)
            if allow_comments and i < len(text) and text[i] == "]":
                return i + 1
            continue
        if i < len(text) and text[i] == "]":
            return i + 1
        line = text.count("\n", 0, i) + 1
        col = i - (text.rfind("\n", 0, i) + 1) + 1
        raise MergeError(f"invalid JSON array in {path}: line {line} column {col}")
    raise MergeError(f"unterminated JSON array in {path}")


def _consume_json_object(text: str, i: int, allow_comments: bool, path: Path) -> int:
    """Return the offset after one JSON object."""
    if i >= len(text) or text[i] != "{":
        raise MergeError(f"expected JSON object in {path} at offset {i}")
    i = _skip_ws_comments(text, i + 1, allow_comments)
    if i < len(text) and text[i] == "}":
        return i + 1
    while i < len(text):
        if text[i] != '"':
            line = text.count("\n", 0, i) + 1
            col = i - (text.rfind("\n", 0, i) + 1) + 1
            raise MergeError(f"expected object key in {path}: line {line} column {col}")
        i = _skip_string(text, i)
        i = _skip_ws_comments(text, i, allow_comments)
        if i >= len(text) or text[i] != ":":
            line = text.count("\n", 0, i) + 1
            col = i - (text.rfind("\n", 0, i) + 1) + 1
            raise MergeError(f"expected ':' in {path}: line {line} column {col}")
        i = _consume_json_value(text, i + 1, allow_comments, path)
        i = _skip_ws_comments(text, i, allow_comments)
        if i < len(text) and text[i] == ",":
            i = _skip_ws_comments(text, i + 1, allow_comments)
            if allow_comments and i < len(text) and text[i] == "}":
                return i + 1
            continue
        if i < len(text) and text[i] == "}":
            return i + 1
        line = text.count("\n", 0, i) + 1
        col = i - (text.rfind("\n", 0, i) + 1) + 1
        raise MergeError(f"invalid JSON object in {path}: line {line} column {col}")
    raise MergeError(f"unterminated JSON object in {path}")


def _find_object_key_span(
    text: str, obj_start: int, key: str, allow_comments: bool, path: Path
) -> tuple[int, int, int, int]:
    """Return (key_start, colon_end, value_start, value_end) for key in object."""
    i = _skip_ws_comments(text, obj_start + 1, allow_comments)
    if i < len(text) and text[i] == "}":
        raise KeyError(key)
    while i < len(text):
        if text[i] != '"':
            line = text.count("\n", 0, i) + 1
            col = i - (text.rfind("\n", 0, i) + 1) + 1
            raise MergeError(f"expected object key in {path}: line {line} column {col}")
        key_start = i
        key_raw = json.loads(text[i : _skip_string(text, i)])
        i = _skip_string(text, i)
        i = _skip_ws_comments(text, i, allow_comments)
        if i >= len(text) or text[i] != ":":
            line = text.count("\n", 0, i) + 1
            col = i - (text.rfind("\n", 0, i) + 1) + 1
            raise MergeError(f"expected ':' in {path}: line {line} column {col}")
        colon_end = i + 1
        value_start = _skip_ws_comments(text, colon_end, allow_comments)
        value_end = _consume_json_value(text, value_start, allow_comments, path)
        if key_raw == key:
            return key_start, colon_end, value_start, value_end
        i = _skip_ws_comments(text, value_end, allow_comments)
        if i < len(text) and text[i] == ",":
            i = _skip_ws_comments(text, i + 1, allow_comments)
            if allow_comments and i < len(text) and text[i] == "}":
                break
            continue
        if i < len(text) and text[i] == "}":
            break
        line = text.count("\n", 0, i) + 1
        col = i - (text.rfind("\n", 0, i) + 1) + 1
        raise MergeError(f"invalid JSON object in {path}: line {line} column {col}")
    raise KeyError(key)


def _parse_json_like(text: str, path: Path, allow_comments: bool) -> Any:
    """Parse JSON or JSONC text into Python data."""
    if allow_comments:
        stripped = _strip_json_trailing_commas(_strip_json_comments(text, path))
        try:
            return json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise MergeError(
                f"invalid JSON in {path}: line {exc.lineno} column {exc.colno}: {exc.msg}"
            ) from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise MergeError(
            f"invalid JSON in {path}: line {exc.lineno} column {exc.colno}: {exc.msg}"
        ) from exc


def _strip_json_trailing_commas(text: str) -> str:
    """Blank trailing commas outside strings after comments are removed.

    json.loads rejects the trailing comma in JSONC arrays such as the
    OpenCode `plugins` list. Blanking instead of deleting keeps source spans
    stable for the slot replacement pass.
    """
    chars = list(text)
    index = 0
    in_string = False
    while index < len(text):
        char = text[index]
        if in_string:
            if char == "\\":
                index += 2
                continue
            if char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            index += 1
            continue
        if char == ",":
            lookahead = index + 1
            while lookahead < len(text) and text[lookahead].isspace():
                lookahead += 1
            if lookahead < len(text) and text[lookahead] in "}]":
                chars[index] = " "
        index += 1
    return "".join(chars)


def _strip_json_comments(text: str, path: Path) -> str:
    """Strip // and /* */ comments while preserving string literals and length."""
    out: list[str] = []
    i = 0
    in_string = False
    string_delim = '"'
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_string:
            out.append(ch)
            if ch == "\\":
                if i + 1 < len(text):
                    out.append(text[i + 1])
                    i += 2
                    continue
            elif ch == string_delim:
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            j = text.find("\n", i + 2)
            if j < 0:
                out.append(" " * (len(text) - i))
                break
            out.append(" " * (j - i))
            out.append("\n")
            i = j + 1
            continue
        if ch == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            if j < 0:
                raise MergeError(f"unterminated block comment in {path}")
            comment = text[i : j + 2]
            # Preserve newlines to keep line/col mapping stable-ish for value parsing.
            out.append("".join("\n" if c == "\n" else " " for c in comment))
            i = j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _render_json_value(value: Any, indent: str, key_col: int) -> str:
    """Render a JSON value indented to align with its key column."""
    raw = json.dumps(value, indent=2, ensure_ascii=False)
    if "\n" not in raw:
        return raw
    # Indent subsequent lines by key column.
    pad = " " * key_col
    lines = raw.splitlines()
    return "\n".join([lines[0], *[pad + line for line in lines[1:]]])


def _insert_dotted_json_path(
    text: str, obj_start: int, keys: list[str], value: Any, allow_comments: bool
) -> str:
    """Add a missing key chain to an existing object without rewriting it."""
    nested: Any = value
    for key in reversed(keys):
        nested = {key: nested}
    inner = _skip_ws_comments(text, obj_start + 1, allow_comments)
    has_members = inner < len(text) and text[inner] != "}"
    if has_members:
        key_col = inner - (text.rfind("\n", 0, inner) + 1)
    else:
        brace_col = obj_start - (text.rfind("\n", 0, obj_start) + 1)
        key_col = brace_col + 2
    rendered = _render_json_value(nested, "  ", max(0, key_col - 2))
    # Drop the wrapper braces: the object that owns the slot already exists.
    body = "\n".join(rendered.splitlines()[1:-1])
    separator = "," if has_members else ""
    # Insert after the opening brace so existing keys and comments keep their
    # bytes and their order.
    return text[: obj_start + 1] + "\n" + body + separator + text[obj_start + 1 :]


def _replace_dotted_json_key_preserving_between(
    text: str, dotted: str, value: Any, path: Path, allow_comments: bool
) -> str:
    """Replace one dotted JSON key value while preserving surrounding bytes."""
    keys = [k for k in dotted.split(".") if k]
    if not keys:
        raise MergeError(f"empty slot path for {path}")
    parsed = _parse_json_like(text, path, allow_comments)
    if not isinstance(parsed, dict):
        raise MergeError(f"top-level JSON value must be object: {path}")
    obj_start = _skip_ws_comments(text, 0, allow_comments)
    if obj_start >= len(text) or text[obj_start] != "{":
        raise MergeError(f"top-level JSON value must be object: {path}")
    current_obj = obj_start
    for index, key in enumerate(keys[:-1]):
        try:
            _, _, value_start, _value_end = _find_object_key_span(
                text, current_obj, key, allow_comments, path
            )
        except KeyError:
            return _insert_dotted_json_path(
                text, current_obj, keys[index:], value, allow_comments
            )
        inner_start = _skip_ws_comments(text, value_start, allow_comments)
        if inner_start >= len(text) or text[inner_start] != "{":
            raise MergeError(
                f"slot path '{dotted}' does not traverse objects at '{key}' in {path}"
            )
        current_obj = inner_start
    leaf = keys[-1]
    try:
        key_start, _colon_end, value_start, value_end = _find_object_key_span(
            text, current_obj, leaf, allow_comments, path
        )
    except KeyError:
        return _insert_dotted_json_path(
            text, current_obj, [leaf], value, allow_comments
        )
    key_col = key_start - (text.rfind("\n", 0, key_start) + 1)
    rendered = _render_json_value(value, "  ", key_col)
    # Preserve exact bytes between colon and the old value start (typically a space).
    return text[:value_start] + rendered + text[value_end:]


def _extract_dotted_json_value(
    text: str, dotted: str, path: Path, allow_comments: bool
) -> Any:
    """Read one dotted JSON key value from the file text."""
    data = _parse_json_like(text, path, allow_comments)
    cur: Any = data
    for key in [k for k in dotted.split(".") if k]:
        if not isinstance(cur, dict) or key not in cur:
            raise MergeError(f"missing slot path '{dotted}' in {path}")
        cur = cur[key]
    return cur


# ---- YAML surgical replacement --------------------------------------------


def _yaml_item_range(
    text: str, list_key: str, item_key: str, item_name: str, path: Path
) -> tuple[int, int] | None:
    """Find start/end span of a mapping item in a top-level-ish YAML sequence.

    The YAML merge contract is narrow: custom_providers is a list keyed by name.
    We scan textually for '- name: <item_name>' at either sequence indentation
    and replace that whole item block up to next item or end of list block.
    Return None when the list key itself is absent so callers can append a new
    slot without matching on error text. An existing inline empty list counts
    as a present key and fails as a missing item instead of appending.
    """
    # Locate list key line.
    key_re = re.compile(
        rf"^(?P<ind>[ \t]*){re.escape(list_key)}:(?:[ \t][^\n]*)?$", re.MULTILINE
    )
    m = key_re.search(text)
    if not m:
        return None
    list_indent = m.group("ind")
    item_indent = list_indent + "  "
    # Find items after list key.
    pos = m.end()
    # WHY: PyYAML emits indentless sequence dashes when a minimal target is
    # created, while _render_yaml_item and existing configs use two spaces.
    # Both spell the same slot, and create-then-remerge must converge.
    dash_indent = rf"(?:{re.escape(item_indent)}|{re.escape(list_indent)})"
    item_re = re.compile(
        rf"^(?P<ind>{dash_indent})-\s+{re.escape(item_key)}:\s*{re.escape(item_name)}\s*(?:#.*)?$",
        re.MULTILINE,
    )

    # Find target item.
    im = item_re.search(text, pos)
    if not im:
        raise MergeError(
            f"missing YAML item {item_key}={item_name} in {list_key} in {path}"
        )
    start = im.start()
    # End is the next item at the target's own indentation, the next key at
    # list indentation, or EOF. Deriving this from the match keeps an
    # indentless created file stable across repeated merges.
    target_indent = im.group("ind")
    next_item_re = re.compile(
        rf"^(?P<ind>{re.escape(target_indent)})-\s+\S", re.MULTILINE
    )
    next_top_re = re.compile(rf"^(?P<ind>{re.escape(list_indent)})\S", re.MULTILINE)

    end = len(text)
    for nm in next_item_re.finditer(text, im.end()):
        if nm.start() > start:
            end = nm.start()
            break
    nt = next_top_re.search(text, im.end())
    if nt and nt.start() < end:
        end = nt.start()
    return start, end


def _render_yaml_item(item: dict[str, Any], item_indent: str) -> str:
    """Render a mapping as one indented YAML sequence item."""
    dumped = yaml.safe_dump(item, sort_keys=False, allow_unicode=False)
    # yaml.safe_dump emits a mapping; convert to list-item form.
    lines = dumped.rstrip("\n").splitlines()
    if not lines:
        return f"{item_indent}- {{}}\n"
    first = lines[0]
    out = [f"{item_indent}- {first}"]
    cont_indent = item_indent + "  "
    for line in lines[1:]:
        if line:
            out.append(f"{cont_indent}{line}")
        else:
            out.append("")
    return "\n".join(out) + "\n"


def _replace_yaml_named_item(
    text: str, slot: dict[str, Any], value: Any, path: Path
) -> str:
    """Replace one named mapping item in a YAML sequence."""
    list_key = slot.get("listKey")
    item_key = slot.get("itemKey", "name")
    item_name = slot.get("itemName")
    if not isinstance(list_key, str) or not isinstance(item_name, str):
        raise MergeError(f"YAML slot requires listKey and itemName in {path}")
    if not isinstance(value, dict):
        raise MergeError(f"YAML named item payload must be mapping for {path}")

    # Validate parse first.
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise MergeError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise MergeError(f"top-level YAML must be mapping: {path}")

    span = _yaml_item_range(text, list_key, item_key, item_name, path)
    if span is None:
        # An absent list key is a slot that does not exist yet, not a malformed
        # file. Append it so the next run can replace the item in place.
        if not text.endswith("\n"):
            text += "\n"
        return text + f"{list_key}:\n" + _render_yaml_item(value, "  ")
    start, end = span
    # Determine item indentation from actual item.
    m = re.match(r"[ \t]*", text[start:])
    item_indent = m.group(0) if m else "  "
    rendered = _render_yaml_item(value, item_indent)
    return text[:start] + rendered + text[end:]


def _extract_yaml_named_item(text: str, slot: dict[str, Any], path: Path) -> Any:
    """Return one named mapping item from a YAML sequence."""
    list_key = slot.get("listKey")
    item_key = slot.get("itemKey", "name")
    item_name = slot.get("itemName")
    if not isinstance(list_key, str) or not isinstance(item_name, str):
        raise MergeError(f"YAML slot requires listKey and itemName in {path}")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise MergeError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise MergeError(f"top-level YAML must be mapping: {path}")
    items = data.get(list_key)
    if not isinstance(items, list):
        raise MergeError(f"missing YAML key '{list_key}' in {path}")
    for item in items:
        if isinstance(item, dict) and item.get(item_key) == item_name:
            return item
    raise MergeError(
        f"missing YAML item {item_key}={item_name} in {list_key} in {path}"
    )


# ---- TOML surgical replacement --------------------------------------------

"""Pattern matching a bare TOML key."""
_TOML_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def _toml_key_matches(raw: str, key: str) -> bool:
    """Whether one raw TOML key segment names ``key``."""
    return raw in (key, f'"{key}"', f"'{key}'")


def _toml_skip_inline_ws(text: str, i: int) -> int:
    """Skip TOML spaces and tabs and return the next offset."""
    while i < len(text) and text[i] in " \t":
        i += 1
    return i


def _toml_skip_ws_comments(text: str, i: int) -> int:
    """Skip TOML whitespace and comments and return the next offset."""
    while i < len(text):
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "#":
            j = text.find("\n", i)
            i = len(text) if j < 0 else j + 1
            continue
        break
    return i


def _toml_string_end(text: str, i: int, path: Path) -> int:
    """Return the offset after one TOML string literal starting at ``i``."""
    if text.startswith('"""', i):
        i += 3
        while i < len(text):
            if text[i] == "\\":
                i += 2
                continue
            if text.startswith('"""', i):
                while i < len(text) and text[i] == '"':
                    i += 1
                return i
            i += 1
        raise MergeError(f"unterminated TOML multiline string in {path}: offset {i}")
    if text.startswith("'''", i):
        i += 3
        while i < len(text):
            if text.startswith("'''", i):
                while i < len(text) and text[i] == "'":
                    i += 1
                return i
            i += 1
        raise MergeError(
            f"unterminated TOML multiline literal string in {path}: offset {i}"
        )
    quote = text[i]
    if quote == '"':
        i += 1
        while i < len(text):
            if text[i] == "\\":
                i += 2
                continue
            if text[i] == '"':
                return i + 1
            i += 1
        raise MergeError(f"unterminated TOML string in {path}: offset {i}")
    if quote == "'":
        j = text.find("'", i + 1)
        if j < 0:
            raise MergeError(f"unterminated TOML literal string in {path}: offset {i}")
        return j + 1
    raise MergeError(f"expected TOML string in {path}: offset {i}")


def _toml_collection_end(text: str, i: int, path: Path) -> int:
    """Return the offset after one balanced TOML array or inline table."""
    closer = "]" if text[i] == "[" else "}"
    i += 1
    while i < len(text):
        ch = text[i]
        if ch == "#":
            j = text.find("\n", i)
            i = len(text) if j < 0 else j + 1
            continue
        if ch in "\"'":
            i = _toml_string_end(text, i, path)
            continue
        if ch in "[{":
            i = _toml_collection_end(text, i, path)
            continue
        if ch == closer:
            return i + 1
        if ch in "]}":
            raise MergeError(f"mismatched TOML bracket in {path}: offset {i}")
        i += 1
    raise MergeError(f"unterminated TOML collection in {path}: offset {i}")


def _toml_value_end(text: str, i: int, path: Path) -> int:
    """Return the offset just after the TOML value starting at ``i``."""
    if i >= len(text):
        raise MergeError(f"missing TOML value in {path}")
    ch = text[i]
    if ch in "\"'":
        return _toml_string_end(text, i, path)
    if ch in "[{":
        return _toml_collection_end(text, i, path)
    j = i
    while j < len(text) and text[j] not in "\n#":
        j += 1
    while j > i and text[j - 1] in " \t\r":
        j -= 1
    if j == i:
        raise MergeError(f"missing TOML value in {path}: offset {i}")
    return j


def _toml_key_segment_end(text: str, i: int, path: Path) -> tuple[int, str]:
    """Return the end offset and raw text of one TOML key segment."""
    if text[i] in "\"'":
        end = _toml_string_end(text, i, path)
        return end, text[i:end]
    match = _TOML_BARE_KEY.match(text, i)
    if not match:
        raise MergeError(f"invalid TOML key in {path}: offset {i}")
    return match.end(), match.group(0)


def _toml_top_level_layout(
    text: str, key: str, path: Path
) -> tuple[tuple[int, int] | None, int | None]:
    """Find a top-level key's value span and the first table header's line start."""
    i = 0
    while i < len(text):
        i = _toml_skip_ws_comments(text, i)
        if i >= len(text):
            break
        if text[i] == "[":
            return None, text.rfind("\n", 0, i) + 1
        seg_end, raw = _toml_key_segment_end(text, i, path)
        segments = [raw]
        j = _toml_skip_inline_ws(text, seg_end)
        while j < len(text) and text[j] == ".":
            j = _toml_skip_inline_ws(text, j + 1)
            seg_end, raw = _toml_key_segment_end(text, j, path)
            segments.append(raw)
            j = _toml_skip_inline_ws(text, seg_end)
        if j >= len(text) or text[j] != "=":
            raise MergeError(f"expected '=' after TOML key in {path}: offset {j}")
        value_start = _toml_skip_inline_ws(text, j + 1)
        value_end = _toml_value_end(text, value_start, path)
        if len(segments) == 1 and _toml_key_matches(segments[0], key):
            return (value_start, value_end), None
        i = value_end
    return None, None


def _replace_toml_top_level_key(text: str, key: str, value: Any, path: Path) -> str:
    # A scalar for the provider slot, an argv array for toml-notify; both go
    # through the same renderer and keep surrounding bytes intact.
    """Replace or insert one top-level TOML key assignment."""
    rendered = _toml_scalar(value, path)
    span, header_start = _toml_top_level_layout(text, key, path)
    if span is None:
        insert_at = len(text) if header_start is None else header_start
        prefix = text[:insert_at]
        if insert_at == len(text) and prefix and not prefix.endswith("\n"):
            prefix += "\n"
        result = prefix + f"{key} = {rendered}\n" + text[insert_at:]
    else:
        value_start, value_end = span
        result = text[:value_start] + rendered + text[value_end:]
    _validate_toml_text(result, path)
    return result


def _find_toml_table_range(text: str, table: str, path: Path) -> tuple[int, int] | None:
    # Find `[table]` header line start/end span until next table header that is
    # not a child subtable (`[table.something]`). This is intentionally narrow
    # and refuses ambiguous multiline-string cases by not trying to parse them.
    """Return the character span of a TOML table and its subtables."""
    header_re = re.compile(rf"(?m)^[ \t]*\[{re.escape(table)}\][ \t]*(?:#.*)?\r?\n?")
    m = header_re.search(text)
    if not m:
        return None
    start = m.start()
    i = m.end()
    next_header = re.compile(r"(?m)^[ \t]*\[([^\]]+)\][ \t]*(?:#.*)?\r?\n?")
    end = len(text)
    for n in next_header.finditer(text, i):
        name = n.group(1).strip()
        # A child table like [table.sub] belongs to this table's span; stop at
        # any non-child header.
        if name == table or name.startswith(table + "."):
            continue
        end = n.start()
        break
    return start, end


def _render_toml_table(table: str, value: Any, path: Path) -> str:
    """Render one TOML table with flat scalar entries."""
    if not isinstance(value, dict):
        raise MergeError(f"TOML table payload must be object for {path}")
    lines = [f"[{table}]"]
    for k, v in value.items():
        if not isinstance(k, str) or not _TOML_BARE_KEY.fullmatch(k):
            raise MergeError(f"unsupported TOML key in payload for {path}: {k!r}")
        lines.append(f"{k} = {_toml_scalar(v, path)}")
    return "\n".join(lines) + "\n"


def _toml_scalar(value: Any, path: Path) -> str:
    """Render one Python value as a TOML literal."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_scalar(v, path) for v in value) + "]"
    if isinstance(value, dict):
        # Inline table.
        items = []
        for k, v in value.items():
            if not isinstance(k, str) or not _TOML_BARE_KEY.fullmatch(k):
                raise MergeError(f"unsupported TOML inline key for {path}: {k!r}")
            items.append(f"{k} = {_toml_scalar(v, path)}")
        return "{ " + ", ".join(items) + " }"
    if value is None:
        raise MergeError(f"TOML does not support null values in {path}")
    raise MergeError(f"unsupported TOML value type in {path}: {type(value).__name__}")


def _replace_toml_table(text: str, table: str, value: Any, path: Path) -> str:
    """Replace one TOML table, appending it when absent."""
    rendered = _render_toml_table(table, value, path)
    rng = _find_toml_table_range(text, table, path)
    if rng is None:
        # Append at end, preserving file's trailing newline behavior.
        prefix = text
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        if prefix and not prefix.endswith("\n\n"):
            # separate from previous content by one blank line
            return prefix + "\n" + rendered
        return prefix + rendered
    start, end = rng
    return text[:start] + rendered + text[end:]


def _validate_toml_text(text: str, path: Path) -> None:
    """Validate TOML text and raise MergeError with location details."""
    try:
        tomllib.loads(text)
    except Exception as exc:
        lineno = getattr(exc, "lineno", None)
        colno = getattr(exc, "colno", None)
        msg = getattr(exc, "msg", str(exc))
        if isinstance(lineno, int) and isinstance(colno, int):
            raise MergeError(
                f"invalid TOML in {path}: line {lineno} column {colno}: {msg}"
            ) from exc
        raise MergeError(f"invalid TOML in {path}: {msg}") from exc


def _extract_toml_slot(text: str, slot: dict[str, Any], path: Path) -> Any:
    # Validate whole file first: corrupt files must be hard errors.
    """Read the configured top-level key and table from TOML text."""
    _validate_toml_text(text, path)
    data = tomllib.loads(text)
    top_key = slot.get("topLevelKey")
    table = slot.get("table")
    result: dict[str, Any] = {}
    if isinstance(top_key, str):
        if top_key not in data:
            raise MergeError(f"missing TOML key '{top_key}' in {path}")
        result[top_key] = data[top_key]
    if isinstance(table, str):
        rng = _find_toml_table_range(text, table, path)
        if rng is None:
            raise MergeError(f"missing TOML table '[{table}]' in {path}")
        block = text[rng[0] : rng[1]]
        # Parse simple key = scalar lines; our payload is flat.
        tbl: dict[str, Any] = {}
        for line in block.splitlines()[1:]:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip()
            try:
                tbl[k] = json.loads(v)
            except json.JSONDecodeError:
                if v == "true":
                    tbl[k] = True
                elif v == "false":
                    tbl[k] = False
                else:
                    try:
                        tbl[k] = int(v)
                    except Exception as exc:
                        raise MergeError(
                            f"unsupported TOML value in {path}: {line}"
                        ) from exc
        result[table] = tbl
    return result


# ---- Slot dispatch ---------------------------------------------------------


def _slot_kind(slot: dict[str, Any]) -> str:
    """Return the declared or inferred slot kind."""
    kind = slot.get("kind")
    if isinstance(kind, str) and kind:
        return kind
    # Infer from fields for brevity.
    if "listKey" in slot:
        return "yaml-named-item"
    if "table" in slot or "topLevelKey" in slot:
        return "toml-provider-table"
    if "matchKey" in slot:
        return "named-array-item"
    if "path" in slot:
        return "dotted-key"
    raise MergeError("slot must declare kind or inferable fields")


def _ensure_parent(path: Path) -> None:
    """Create the parent directory for a target file."""
    path.parent.mkdir(parents=True, exist_ok=True)


def _create_minimal_file(entry: HarnessEntry, target: Path, value: Any) -> str:
    """Render the minimal file content for a new harness config."""
    slot = entry.slot
    kind = _slot_kind(slot)
    if kind == "dotted-key":
        dotted = slot["path"]
        if not isinstance(dotted, str) or not dotted:
            raise MergeError(f"dotted-key slot missing path for {entry.harness}")
        keys = [k for k in dotted.split(".") if k]
        root: Any = {}
        cur = root
        for k in keys[:-1]:
            nxt: dict[str, Any] = {}
            cur[k] = nxt
            cur = nxt
        cur[keys[-1]] = value
        return _json_text(root)
    if kind == "named-array-item":
        arr_path = slot.get("arrayPath")
        item = value
        if not isinstance(item, dict):
            raise MergeError(
                f"named-array-item payload must be object for {entry.harness}"
            )
        if arr_path in (None, "", "$", "@root"):
            data: Any = [item]
        else:
            if not isinstance(arr_path, str):
                raise MergeError(
                    f"named-array-item arrayPath must be string for {entry.harness}"
                )
            keys = [k for k in arr_path.split(".") if k]
            data = {}
            cur = data
            for k in keys[:-1]:
                nxt = {}
                cur[k] = nxt
                cur = nxt
            cur[keys[-1]] = [item]
        return _json_text(data)
    if kind == "yaml-named-item":
        list_key = slot.get("listKey")
        item_name = slot.get("itemName")
        item_key = slot.get("itemKey", "name")
        if not isinstance(list_key, str) or not isinstance(item_name, str):
            raise MergeError(f"yaml-named-item slot incomplete for {entry.harness}")
        if not isinstance(value, dict):
            raise MergeError(
                f"yaml-named-item payload must be mapping for {entry.harness}"
            )
        item = dict(value)
        item.setdefault(item_key, item_name)
        doc = {list_key: [item]}
        return yaml.safe_dump(doc, sort_keys=False, allow_unicode=False)
    if kind == "toml-provider-table":
        top_key = slot.get("topLevelKey")
        table = slot.get("table")
        parts: list[str] = []
        if isinstance(top_key, str):
            top_val = value.get(top_key) if isinstance(value, dict) else None
            if top_val is None:
                raise MergeError(
                    f"toml-provider-table payload missing '{top_key}' for {entry.harness}"
                )
            parts.append(f"{top_key} = {json.dumps(top_val)}")
        if isinstance(table, str):
            table_val = value.get(table) if isinstance(value, dict) else value
            if not isinstance(table_val, dict):
                raise MergeError(
                    f"toml-provider-table payload missing table '{table}' for {entry.harness}"
                )
            if parts:
                parts.append("")
            parts.append(_render_toml_table(table, table_val, target).rstrip("\n"))
        return "\n".join(parts).rstrip("\n") + "\n"
    if kind == "toml-notify":
        key = slot.get("key")
        if not isinstance(key, str) or not key:
            raise MergeError(f"toml-notify slot missing key for {entry.harness}")
        if not isinstance(value, dict) or key not in value:
            raise MergeError(f"toml-notify payload missing '{key}' for {entry.harness}")
        return f"{key} = {_toml_scalar(value[key], target)}\n"
    raise MergeError(f"unsupported slot kind '{kind}' for {entry.harness}")


def _replace_named_array_item(
    text: str, slot: dict[str, Any], value: Any, path: Path
) -> str:
    """Replace one named object in a JSON array."""
    allow_comments = True  # jsonc tolerated; harmless for json
    _parse_json_like(text, path, allow_comments)
    match_key = slot.get("matchKey")
    match_value = slot.get("matchValue")
    arr_path = slot.get("arrayPath", "$")
    if not isinstance(match_key, str) or not isinstance(match_value, str):
        raise MergeError(
            f"named-array-item slot requires matchKey/matchValue for {path}"
        )
    if not isinstance(value, dict):
        raise MergeError(f"named-array-item payload must be object for {path}")

    # Locate array start in text.
    obj_start = _skip_ws_comments(text, 0, allow_comments)
    if arr_path in ("$", "@root"):
        if obj_start >= len(text) or text[obj_start] != "[":
            raise MergeError(f"top-level JSON must be array for {path}")
        arr_start = obj_start
    else:
        if obj_start >= len(text) or text[obj_start] != "{":
            raise MergeError(f"top-level JSON must be object for {path}")
        keys = [k for k in str(arr_path).split(".") if k]
        if not keys:
            raise MergeError(f"missing array path '{arr_path}' in {path}")
        cur = obj_start
        for key in keys[:-1]:
            try:
                _, _, vs, _ve = _find_object_key_span(
                    text, cur, key, allow_comments, path
                )
            except KeyError as exc:
                raise MergeError(f"missing array path '{arr_path}' in {path}") from exc
            vs = _skip_ws_comments(text, vs, allow_comments)
            if text[vs] != "{":
                raise MergeError(f"'{arr_path}' does not traverse objects in {path}")
            cur = vs
        try:
            _, _, vs, _ve = _find_object_key_span(
                text, cur, keys[-1], allow_comments, path
            )
        except KeyError as exc:
            raise MergeError(f"missing array path '{arr_path}' in {path}") from exc
        vs = _skip_ws_comments(text, vs, allow_comments)
        if text[vs] != "[":
            raise MergeError(f"'{arr_path}' is not an array in {path}")
        arr_start = vs

    # Walk array items to find matching object.
    i = _skip_ws_comments(text, arr_start + 1, allow_comments)
    if i < len(text) and text[i] == "]":
        raise MergeError(
            f"named-array-item {match_key}={match_value} not found in {path}"
        )
    while i < len(text):
        item_start = _skip_ws_comments(text, i, allow_comments)
        item_end = _consume_json_value(text, item_start, allow_comments, path)
        try:
            item_val = json.loads(_strip_json_comments(text[item_start:item_end], path))
        except Exception as exc:
            raise MergeError(f"invalid array item in {path}: {exc}") from exc
        if isinstance(item_val, dict) and item_val.get(match_key) == match_value:
            # Determine indentation for rendering.
            line_start = text.rfind("\n", 0, item_start) + 1
            item_col = item_start - line_start
            rendered = _render_json_value(value, "  ", item_col)
            return text[:item_start] + rendered + text[item_end:]
        i = _skip_ws_comments(text, item_end, allow_comments)
        if i < len(text) and text[i] == ",":
            i = _skip_ws_comments(text, i + 1, allow_comments)
            if i < len(text) and text[i] == "]":
                break
            continue
        if i < len(text) and text[i] == "]":
            break
        line = text.count("\n", 0, i) + 1
        col = i - (text.rfind("\n", 0, i) + 1) + 1
        raise MergeError(f"invalid JSON array in {path}: line {line} column {col}")
    raise MergeError(f"named-array-item {match_key}={match_value} not found in {path}")


def _extract_named_array_item(text: str, slot: dict[str, Any], path: Path) -> Any:
    """Return one named object from a JSON array."""
    allow_comments = True
    data = _parse_json_like(text, path, allow_comments)
    match_key = slot.get("matchKey")
    match_value = slot.get("matchValue")
    arr_path = slot.get("arrayPath", "$")
    if not isinstance(match_key, str) or not isinstance(match_value, str):
        raise MergeError(
            f"named-array-item slot requires matchKey/matchValue for {path}"
        )
    arr: Any = data
    if arr_path not in ("$", "@root"):
        for k in [p for p in str(arr_path).split(".") if p]:
            if not isinstance(arr, dict) or k not in arr:
                raise MergeError(f"missing array path '{arr_path}' in {path}")
            arr = arr[k]
    if not isinstance(arr, list):
        raise MergeError(f"array path '{arr_path}' is not an array in {path}")
    for item in arr:
        if isinstance(item, dict) and item.get(match_key) == match_value:
            return item
    raise MergeError(f"named-array-item {match_key}={match_value} not found in {path}")


def _merge_text(entry: HarnessEntry, target: Path, text: str, value: Any) -> str:
    """Merge a payload value into harness config text by slot kind."""
    slot = entry.slot
    kind = _slot_kind(slot)
    allow_comments = entry.fmt == "jsonc"
    if kind == "dotted-key":
        dotted = slot.get("path")
        if not isinstance(dotted, str):
            raise MergeError(f"dotted-key slot missing path for {entry.harness}")
        return _replace_dotted_json_key_preserving_between(
            text, dotted, value, target, allow_comments
        )
    if kind == "named-array-item":
        return _replace_named_array_item(text, slot, value, target)
    if kind == "yaml-named-item":
        return _replace_yaml_named_item(text, slot, value, target)
    if kind == "toml-provider-table":
        if not isinstance(value, dict):
            raise MergeError(
                f"toml-provider-table payload must be object for {entry.harness}"
            )
        _validate_toml_text(text, target)
        out = text
        top_key = slot.get("topLevelKey")
        table = slot.get("table")
        if isinstance(top_key, str):
            if top_key not in value:
                raise MergeError(
                    f"toml payload missing top-level key '{top_key}' for {entry.harness}"
                )
            out = _replace_toml_top_level_key(out, top_key, value[top_key], target)
        if isinstance(table, str):
            table_val = value.get(table)
            if table_val is None:
                raise MergeError(
                    f"toml payload missing table '{table}' for {entry.harness}"
                )
            out = _replace_toml_table(out, table, table_val, target)
        return out
    if kind == "toml-notify":
        _validate_toml_text(text, target)
        key = slot.get("key")
        if not isinstance(key, str) or not key:
            raise MergeError(f"toml-notify slot missing key for {entry.harness}")
        if not isinstance(value, dict) or key not in value:
            raise MergeError(f"toml-notify payload missing '{key}' for {entry.harness}")
        return _replace_toml_top_level_key(text, key, value[key], target)
    raise MergeError(f"unsupported slot kind '{kind}' for {entry.harness}")


def _extract_slot(entry: HarnessEntry, target: Path, text: str) -> Any:
    """Extract the current slot value from harness config text."""
    slot = entry.slot
    kind = _slot_kind(slot)
    allow_comments = entry.fmt == "jsonc"
    if kind == "dotted-key":
        dotted = slot.get("path")
        if not isinstance(dotted, str):
            raise MergeError(f"dotted-key slot missing path for {entry.harness}")
        return _extract_dotted_json_value(text, dotted, target, allow_comments)
    if kind == "named-array-item":
        return _extract_named_array_item(text, slot, target)
    if kind == "yaml-named-item":
        return _extract_yaml_named_item(text, slot, target)
    if kind == "toml-provider-table":
        return _extract_toml_slot(text, slot, target)
    if kind == "toml-notify":
        _validate_toml_text(text, target)
        key = slot.get("key")
        if not isinstance(key, str) or not key:
            raise MergeError(f"toml-notify slot missing key for {entry.harness}")
        data = tomllib.loads(text)
        if key not in data:
            raise MergeError(f"missing TOML key '{key}' in {target}")
        return {key: data[key]}
    raise MergeError(f"unsupported slot kind '{kind}' for {entry.harness}")


def _normalize_for_compare(entry: HarnessEntry, value: Any) -> Any:
    """Normalize values for semantic comparison in --check."""
    # For TOML slot extraction we return a dict with topLevelKey and/or table.
    # Payload should match that shape. Normalize through JSON round-trip for
    # stable dict/list types.
    return json.loads(json.dumps(value))


def _target_paths(
    entry: HarnessEntry, home: Path, host: str | None
) -> list[tuple[str, Path]]:
    """Return labeled target paths for a harness entry and optional host."""
    if isinstance(entry.path, str):
        return [(entry.harness, _resolve_home_path(entry.path, home))]
    # Host map. Without --host, --check seeds every host into one temporary
    # home so each host-split slot is verified.
    selected = [host] if host is not None else sorted(entry.path.keys())
    items: list[tuple[str, Path]] = []
    for host_key in selected:
        if host_key not in entry.path:
            raise MergeError(f"{entry.harness}: no config path for host {host_key}")
        items.append(
            (
                f"{entry.harness}:{host_key}",
                _resolve_home_path(entry.path[host_key], home),
            )
        )
    return items


def _payload_for_target(entry: HarnessEntry, repo_root: Path, target_label: str) -> Any:
    """Return the payload value for one labeled target."""
    if isinstance(entry.path, dict):
        host = target_label.split(":", 1)[1]
        if isinstance(entry.payload, dict):
            host_payload = entry.payload.get(host)
            if not isinstance(host_payload, str):
                raise MergeError(f"{entry.harness}: missing payload for host {host}")
            # Load payload file specific to host.
            payload_entry = HarnessEntry(
                entry.harness, entry.path, entry.fmt, entry.slot, host_payload
            )
            payload = _payload_value(payload_entry, repo_root)
        else:
            payload = _payload_value(entry, repo_root)
            if isinstance(payload, dict) and set(payload.keys()) == set(
                entry.path.keys()
            ):
                payload = payload[host]
        # For VS Code host-split files the expected value is the LiteLLM entry
        # inside the host chatLanguageModels file.
        if entry.harness == "vscode" and _slot_kind(entry.slot) == "named-array-item":
            if isinstance(payload, list):
                mk = entry.slot.get("matchKey")
                mv = entry.slot.get("matchValue")
                for item in payload:
                    if isinstance(item, dict) and item.get(mk) == mv:
                        return item
                raise MergeError(f"{entry.harness}:{host}: payload missing {mk}={mv}")
            if isinstance(payload, dict) and payload.get(
                entry.slot.get("matchKey")
            ) == entry.slot.get("matchValue"):
                return payload
        return payload
    payload = _payload_value(entry, repo_root)
    return payload


def _process_entry(
    entry: HarnessEntry,
    repo_root: Path,
    home: Path,
    check: bool,
    host: str | None,
    master_key: str | None = None,
) -> tuple[list[str], list[str]]:
    """Merge or check one harness entry across its target paths."""
    changed: list[str] = []
    errors: list[str] = []
    for label, target in _target_paths(entry, home, host):
        try:
            payload = _payload_for_target(entry, repo_root, label)
            payload = _substitute_master_key(payload, master_key, label)
        except Exception as exc:  # noqa: BLE001 - report each payload failure and continue
            errors.append(f"{label}: {exc}")
            continue

        if not target.exists():
            if check:
                changed.append(f"{label}: missing target {target}")
                continue
            if target.is_symlink():
                errors.append(
                    f"{label}: refusing to create {target} through a managed symlink; "
                    "update the tracked source and re-apply"
                )
                continue
            try:
                _ensure_parent(target)
                content = _create_minimal_file(entry, target, payload)
                target.write_text(content, encoding="utf-8")
                changed.append(f"{label}: created {target}")
            except Exception as exc:  # noqa: BLE001 - report each creation failure and continue
                errors.append(f"{label}: cannot create {target}: {exc}")
            continue

        is_managed_symlink = target.is_symlink()
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"{label}: cannot read {target}: {exc}")
            continue

        try:
            if check:
                current = _extract_slot(entry, target, text)
                if _normalize_for_compare(entry, current) != _normalize_for_compare(
                    entry, payload
                ):
                    changed.append(f"{label}: slot drift in {target}")
                continue
            merged = _merge_text(entry, target, text, payload)
        except MergeError as exc:
            errors.append(f"{label}: {exc}")
            continue
        except Exception as exc:  # noqa: BLE001 - one bad target must not abort the batch
            errors.append(f"{label}: unexpected merge error in {target}: {exc}")
            continue

        if merged != text:
            if is_managed_symlink:
                errors.append(
                    f"{label}: refusing to write through managed symlink {target}; "
                    "update the tracked source and re-apply"
                )
            else:
                try:
                    target.write_text(merged, encoding="utf-8")
                    changed.append(f"{label}: updated {target}")
                except OSError as exc:
                    errors.append(f"{label}: cannot write {target}: {exc}")
    return changed, errors


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse command-line arguments for the harness model merger."""
    parser = argparse.ArgumentParser(
        description="Merge LiteLLM model slots into harness config files."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Do not write; exit non-zero if any harness slot drifts from payload.",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=None,
        help="Registry JSON path (default: src/nucleus_utils/configs/harness-models.json).",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="Home directory for resolving target paths (default: $HOME).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Repository root for resolving payload/registry paths.",
    )
    parser.add_argument(
        "--harness",
        action="append",
        default=[],
        help="Only process this harness id (repeatable).",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Limit host-split config paths to this host key (default: all hosts).",
    )
    parser.add_argument(
        "--litellm-master-key-file",
        type=Path,
        default=None,
        help="Read the LiteLLM master key from this file and substitute __NUCLEUS_LITELLM_MASTER_KEY__ in payloads.",
    )
    return parser.parse_args(argv)


def merge_options(
    *,
    check: bool,
    registry: Path | None,
    home: Path | None,
    repo_root: Path | None,
    harness: Sequence[str],
    host: str | None,
    litellm_master_key_file: Path | None,
) -> int:
    """Run the harness model merge from already-parsed option values."""
    resolved_repo_root = repo_root.resolve() if repo_root else _repo_root()
    registry_path = registry.resolve() if registry else _default_registry()
    resolved_home = home.resolve() if home else Path.home().resolve()

    try:
        entries = _load_registry(registry_path)
    except MergeError as exc:
        _eprint(str(exc))
        return 1

    selected = set(harness)
    if selected:
        known = {e.harness for e in entries}
        unknown = sorted(selected - known)
        if unknown:
            _eprint(f"unknown harness ids: {', '.join(unknown)}")
            return 1
        entries = [e for e in entries if e.harness in selected]

    master_key: str | None = None
    if litellm_master_key_file is not None:
        try:
            master_key = _read_master_key(litellm_master_key_file.resolve())
        except MergeError as exc:
            _eprint(str(exc))
            return 1

    all_changed: list[str] = []
    all_errors: list[str] = []
    for entry in entries:
        changed, errors = _process_entry(
            entry, resolved_repo_root, resolved_home, check, host, master_key
        )
        all_changed.extend(changed)
        all_errors.extend(errors)

    for line in all_changed:
        print(line)

    if all_errors:
        for err in all_errors:
            _eprint(err)
        return 1

    if check and all_changed:
        return 1
    return 0


def merge(argv: Sequence[str]) -> int:
    """Run the harness model merge or check for ``argv`` and return the exit code."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve() if args.repo_root else _repo_root()
    registry_path = args.registry.resolve() if args.registry else _default_registry()
    home = args.home.resolve() if args.home else Path.home().resolve()

    try:
        entries = _load_registry(registry_path)
    except MergeError as exc:
        _eprint(str(exc))
        return 1

    selected = set(args.harness or [])
    if selected:
        known = {e.harness for e in entries}
        unknown = sorted(selected - known)
        if unknown:
            _eprint(f"unknown harness ids: {', '.join(unknown)}")
            return 1
        entries = [e for e in entries if e.harness in selected]

    master_key: str | None = None
    if args.litellm_master_key_file is not None:
        try:
            master_key = _read_master_key(args.litellm_master_key_file.resolve())
        except MergeError as exc:
            _eprint(str(exc))
            return 1

    all_changed: list[str] = []
    all_errors: list[str] = []
    for entry in entries:
        changed, errors = _process_entry(
            entry, repo_root, home, args.check, args.host, master_key
        )
        all_changed.extend(changed)
        all_errors.extend(errors)

    for line in all_changed:
        print(line)

    if all_errors:
        for err in all_errors:
            _eprint(err)
        return 1

    if args.check and all_changed:
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the harness model merge or check command and return the exit code."""
    return merge(tuple(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())
