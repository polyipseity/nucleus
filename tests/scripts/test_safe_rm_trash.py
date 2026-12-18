"""Contract tests for the sandboxed Trash and safe-rm configuration.

Two facts have to hold together: the srt policy write-allows ``~/.Trash``, and
``~/.safe-rm/config`` turns safe-rm's AppleScript route off, so under the
sandbox it renames into that Trash with ``mv`` instead of scripting Finder.
The suite also checks the ``home.nix`` wiring, because a correct file at a path
the activation never seeds fixes nothing.

The opt-out is gated on ``SANDBOX_RUNTIME``, so the suite sources the file
twice, with the marker unset and set. Each family runs against the repo and
against a copy with that family's fact removed, proving the predicate is not
vacuous.
"""

import difflib
import json
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest

from tests.scripts_support import REPO_ROOT, capture, environment, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The srt settings file relative to the repository root."""
_SETTINGS_REL = "src/users/default/srt/settings.json"

"""The safe-rm configuration file relative to the repository root."""
_CONFIG_REL = "src/users/default/safe-rm/config"

"""The Home Manager module relative to the repository root."""
_HOME_NIX_REL = "src/modules/home.nix"

"""The Trash path srt matches."""
_TRASH_ENTRY = "~/.Trash"

"""The denyWrite entry the fix moved."""
_ZPROFILE_ENTRY = "~/.zprofile"

"""The jq path to filesystem.allowWrite."""
_ALLOW_WRITE = ("filesystem", "allowWrite")

"""The jq path to filesystem.denyWrite."""
_DENY_WRITE = ("filesystem", "denyWrite")

"""The jq path to ignoreViolations."*"."""
_IGNORE_VIOLATIONS = ("ignoreViolations", "*")

"""The Home Manager expression matching the safe-rm config managed symlink."""
_SAFE_RM_ENTRY_PATH = 'path = "${resolvedHomeDirectory}/.safe-rm/config";'

"""The Home Manager expression matching the safe-rm config seed target."""
_SAFE_RM_TARGET = '"${config.home.homeDirectory}/.safe-rm/config"'

"""The bash probe that sources a config path and prints the AppleScript variable."""
_SOURCE_APPLESCRIPT_SCRIPT = '. "$1"; printf "%s" "${SAFE_RM_USE_APPLESCRIPT-}"'

"""Sourcing the POSIX safe-rm shell config requires bash, so skip Windows."""
_SKIP_WINDOWS_BASH = pytest.mark.skipif(
    sys.platform == "win32",
    reason="sourcing the POSIX safe-rm config requires bash",
)


def _json_object(path: Path) -> dict[str, object]:
    """Parse a JSON object file and return it with string keys."""
    parsed: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise TypeError(f"{path}: expected a JSON object")
    result: dict[str, object] = {}
    for key, value in cast("dict[str, object]", parsed).items():
        if not isinstance(key, str):
            raise TypeError(f"{path}: expected string keys, got {key!r}")
        result[key] = value
    return result


def _write_text(path: Path, text: str) -> None:
    """Write UTF-8 text with LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, document: dict[str, object]) -> None:
    """Write a deterministic JSON object."""
    _write_text(path, json.dumps(document, indent=2, ensure_ascii=False) + "\n")


def _render_lines(lines: Sequence[str], original: str) -> str:
    """Join lines using the original text's trailing newline state."""
    body = "\n".join(lines)
    return body + ("\n" if original.endswith("\n") else "")


def _overlay_resolve(root: Path, config_name: str, relative: str) -> Path | None:
    """Return the file the overlay selector reads, mirroring selectUserConfigFile."""
    first, _, _rest = relative.partition("/")
    users_dir = root / "src/users"
    resolved: Path | None = None
    if users_dir.is_dir():
        for user_dir in sorted(users_dir.iterdir()):
            if user_dir.name == "default" or not user_dir.is_dir():
                continue
            if (user_dir / config_name / first).exists():
                resolved = user_dir / config_name / relative
                break
    if resolved is None:
        resolved = root / "src/users/default" / config_name / relative
    return resolved if resolved.exists() else None


def _activation_block(root: Path, activation_name: str) -> str:
    """Return one home.activation entry from its attribute line through its terminator."""
    home = root / _HOME_NIX_REL
    if not home.is_file():
        return ""
    lines = home.read_text(encoding="utf-8").splitlines()
    result: list[str] = []
    in_block = False
    for line in lines:
        if in_block:
            result.append(line)
            if "'';" in line:
                break
            continue
        if f"home.activation.{activation_name} =" in line:
            in_block = True
            result.append(line)
    return "\n".join(result)


def _copy_fixture(dest: Path) -> None:
    """Copy the three files the predicates read into ``dest``."""
    for directory in (
        dest / "src/users/default/srt",
        dest / "src/users/default/safe-rm",
        dest / "src/modules",
    ):
        directory.mkdir(parents=True, exist_ok=True)
    for relative in (_SETTINGS_REL, _CONFIG_REL, _HOME_NIX_REL):
        source = REPO_ROOT / relative
        if source.is_file():
            shutil.copyfile(source, dest / relative)


def _entry_awk_text(path: Path, drop: str | None) -> str:
    """Return the safe-rm symlink entry bounded by its own braces.

    An entry whose braces are not on their own lines reads as absent: bounding
    it would otherwise spill into a neighbouring entry with the same flags.
    """
    if not path.is_file():
        return ""
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines()
    hit: int | None = None
    for number, line in enumerate(lines, start=1):
        if _SAFE_RM_ENTRY_PATH in line:
            hit = number
            break
    start = 0
    stop = 0
    if hit is not None:
        s = hit
        while s > 0:
            line = lines[s - 1]
            if line.strip() == "{":
                start = s
                break
            if line.strip() == "}":
                break
            s -= 1
        e = hit
        while start > 0 and e <= len(lines):
            line = lines[e - 1]
            if line.strip() == "}":
                stop = e
                break
            if line.strip() == "{":
                break
            e += 1
        if stop == 0:
            start = 0
    if start == 0:
        if drop is None:
            return ""
        return _render_lines(lines, original)
    if drop is None:
        return "\n".join(lines[start - 1 : stop])
    filtered = [
        line
        for number, line in enumerate(lines, start=1)
        if not (start <= number <= stop and drop in line)
    ]
    return _render_lines(filtered, original)


def _symlink_entry(root: Path) -> str:
    """Return the managedSymlinkPaths entry for the safe-rm config."""
    return _entry_awk_text(root / _HOME_NIX_REL, None)


def _symlink_entry_without_line(literal: str, src_root: Path, dest_root: Path) -> None:
    """Write a home.nix copy with one line dropped from the safe-rm symlink entry."""
    source = src_root / _HOME_NIX_REL
    if source.is_file():
        _write_text(
            dest_root / _HOME_NIX_REL,
            _entry_awk_text(source, literal),
        )


def _nested_array(
    document: Mapping[str, object], path: Sequence[str]
) -> list[object] | None:
    """Return the array at ``path`` in a JSON mapping."""
    current: object = document
    for key in path:
        if not isinstance(current, Mapping):
            return None
        current = cast("Mapping[str, object]", current).get(key)
    if isinstance(current, list):
        return cast("list[object]", current)
    return None


def _set_nested_array(
    document: dict[str, object], path: Sequence[str], entries: list[object]
) -> None:
    """Replace the array at ``path`` in a JSON mapping."""
    current: dict[str, object] = document
    for key in path[:-1]:
        value = current.get(key)
        if not isinstance(value, dict):
            raise TypeError(f"missing object at {key!r}")
        current = cast("dict[str, object]", value)
    current[path[-1]] = entries


def _settings_document(root: Path) -> dict[str, object] | None:
    """Return the overlay-selected srt settings document, or None when absent."""
    settings = _overlay_resolve(root, "srt", "settings.json")
    if settings is None or not settings.is_file():
        return None
    return _json_object(settings)


def _entries_at(root: Path, path: Sequence[str]) -> list[object] | None:
    """Return the entries at one settings path."""
    document = _settings_document(root)
    if document is None:
        return None
    return _nested_array(document, path)


def _entry_count(root: Path, path: Sequence[str], entry: str) -> int:
    """Return how many times ``entry`` is listed in the settings array."""
    entries = _entries_at(root, path)
    if entries is None:
        return 0
    return sum(1 for item in entries if item == entry)


def _entry_listed_once(root: Path, path: Sequence[str], entry: str) -> bool:
    """Return whether the settings array lists ``entry`` exactly once."""
    entries = _entries_at(root, path)
    if entries is None:
        return False
    return sum(1 for item in entries if item == entry) == 1


def _array_is_byte_sorted(root: Path, path: Sequence[str]) -> bool:
    """Return whether the settings array is sorted in case-sensitive byte order."""
    entries = _entries_at(root, path)
    if entries is None or not entries:
        return False
    listed: list[str] = []
    for item in entries:
        if not isinstance(item, str):
            return False
        listed.append(item)
    if not listed:
        return False
    ordered = sorted(listed, key=lambda value: value.encode("utf-8"))
    return listed == ordered


def _settings_without_trash(src_root: Path, dest_root: Path) -> None:
    """Write a settings copy with the Trash entry removed from allowWrite."""
    source = src_root / _SETTINGS_REL
    if not source.is_file():
        return
    document = _json_object(source)
    entries = _nested_array(document, _ALLOW_WRITE)
    if entries is None:
        raise AssertionError("filesystem.allowWrite is not an array")
    _set_nested_array(
        document,
        _ALLOW_WRITE,
        [item for item in entries if item != _TRASH_ENTRY],
    )
    _write_json(dest_root / _SETTINGS_REL, document)


def _settings_with_entry_appended(
    src_root: Path,
    dest_root: Path,
    path: Sequence[str],
    entry: str,
) -> None:
    """Write a settings copy with ``entry`` moved to the end of its array."""
    source = src_root / _SETTINGS_REL
    if not source.is_file():
        return
    document = _json_object(source)
    entries = _nested_array(document, path)
    if entries is None:
        raise AssertionError(f"{path}: not an array")
    _set_nested_array(
        document,
        path,
        [item for item in entries if item != entry] + [entry],
    )
    _write_json(dest_root / _SETTINGS_REL, document)


def _config_without_gate(src_root: Path, dest_root: Path) -> None:
    """Write a config copy without the SANDBOX_RUNTIME gate and its closing fi."""
    # WHY drop the closing fi too: a lone fi is a syntax error, so a copy that
    # cannot be sourced would fail both source checks for the wrong reason.
    source = src_root / _CONFIG_REL
    if not source.is_file():
        return
    original = source.read_text(encoding="utf-8")
    lines = [
        line
        for line in original.splitlines()
        if line != 'if [ -n "${SANDBOX_RUNTIME:-}" ]; then' and line != "fi"
    ]
    _write_text(dest_root / _CONFIG_REL, _render_lines(lines, original))


def _home_with_selector_typo(src_root: Path, dest_root: Path) -> None:
    """Write a home.nix copy whose safe-rm selector names a missing file."""
    source = src_root / _HOME_NIX_REL
    if not source.is_file():
        return
    original = source.read_text(encoding="utf-8")
    _write_text(
        dest_root / _HOME_NIX_REL,
        original.replace(
            'selectFile "safe-rm" "config"',
            'selectFile "safe-rm" "conf"',
        ),
    )


def _block_without_line(
    activation_name: str,
    literal: str,
    src_root: Path,
    dest_root: Path,
) -> None:
    """Write a home.nix copy dropping one line inside one activation block."""
    source = src_root / _HOME_NIX_REL
    if not source.is_file():
        return
    original = source.read_text(encoding="utf-8")
    result: list[str] = []
    in_block = False
    for line in original.splitlines():
        if not in_block and f"home.activation.{activation_name} =" in line:
            in_block = True
        if in_block and literal in line:
            continue
        result.append(line)
        if in_block and "'';" in line:
            in_block = False
    _write_text(dest_root / _HOME_NIX_REL, _render_lines(result, original))


def _block_with_word_change(
    activation_name: str,
    old: str,
    new: str,
    src_root: Path,
    dest_root: Path,
) -> None:
    """Write a home.nix copy rewriting one word inside one activation block."""
    source = src_root / _HOME_NIX_REL
    if not source.is_file():
        return
    original = source.read_text(encoding="utf-8")
    result: list[str] = []
    in_block = False
    for line in original.splitlines():
        if not in_block and f"home.activation.{activation_name} =" in line:
            in_block = True
        if in_block and old in line:
            result.append(line.replace(old, new, 1))
            continue
        result.append(line)
        if in_block and "'';" in line:
            in_block = False
    _write_text(dest_root / _HOME_NIX_REL, _render_lines(result, original))


def _sourced_applescript_value(config: Path, sandbox_marker: str) -> str | None:
    """Print the SAFE_RM_USE_APPLESCRIPT value after sourcing ``config``."""
    bash = require_tool("bash")
    env = environment(SAFE_RM_USE_APPLESCRIPT=None, SANDBOX_RUNTIME=None)
    if sandbox_marker:
        env["SANDBOX_RUNTIME"] = sandbox_marker
    completed = capture(
        (bash, "-c", _SOURCE_APPLESCRIPT_SCRIPT, "_", str(config)),
        env=env,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout


def _config_leaves_applescript_unset(root: Path) -> bool:
    """Return whether sourcing without the sandbox marker leaves the variable unset."""
    config = _overlay_resolve(root, "safe-rm", "config")
    if config is None or not config.is_file():
        return False
    value = _sourced_applescript_value(config, "")
    return value is not None and value == ""


def _config_sets_applescript_no_in_sandbox(root: Path) -> bool:
    """Return whether sourcing with SANDBOX_RUNTIME=1 sets the variable to no."""
    config = _overlay_resolve(root, "safe-rm", "config")
    if config is None or not config.is_file():
        return False
    value = _sourced_applescript_value(config, "1")
    return value == "no"


def _selector_resolves(root: Path) -> bool:
    """Return whether seedSafeRmConfig's selectFile resolves to a real file."""
    block = _activation_block(root, "seedSafeRmConfig")
    if not block:
        return False
    match = re.search(r'selectFile "[^"]*" "[^"]*"', block)
    if match is None:
        return False
    fields = match.group(0).split('"')
    if len(fields) < 4:
        return False
    resolved = _overlay_resolve(root, fields[1], fields[3])
    return resolved is not None and resolved.is_file()


def _seed_entry_uses_overlay(root: Path) -> bool:
    """Return whether seedSafeRmConfig deploys the config through the overlay."""
    block = _activation_block(root, "seedSafeRmConfig")
    if not block:
        return False
    return (
        'entryAfter [ "linkGeneration" ]' in block
        and "symlinks seed-writable" in block
        and _SAFE_RM_TARGET in block
        and 'selectFile "safe-rm"' in block
    )


def _symlink_entry_is_writable(root: Path) -> bool:
    """Return whether the managed safe-rm config entry is writable and annotated."""
    entry = _symlink_entry(root)
    if not entry:
        return False
    return "writable = true;" in entry and "# check-suppress:config-method:" in entry


def _verify_list_names_seed(root: Path) -> bool:
    """Return whether verifyManagedSymlinkPaths runs after seedSafeRmConfig."""
    block = _activation_block(root, "verifyManagedSymlinkPaths")
    if not block:
        return False
    return "entryAfter" in block and '"seedSafeRmConfig"' in block


def _removed_line_count(before: str, after: str) -> int:
    """Return how many lines ``after`` removed or replaced from ``before``."""
    matcher = difflib.SequenceMatcher(
        a=before.splitlines(),
        b=after.splitlines(),
        autojunk=False,
    )
    removed = 0
    for tag, start, end, _new_start, _new_end in matcher.get_opcodes():
        if tag in ("delete", "replace"):
            removed += end - start
    return removed


def _assert_removed(
    label: str,
    copy_root: Path,
    relative: str,
    expected: int,
) -> None:
    """Assert a fixture copy removed exactly ``expected`` lines."""
    before = (REPO_ROOT / relative).read_text(encoding="utf-8")
    after = (copy_root / relative).read_text(encoding="utf-8")
    actual = _removed_line_count(before, after)
    assert actual == expected, f"{label}: expected '{expected}', got '{actual}'"


def test_trash_entry_listed_once_in_allow_write() -> None:
    """The Trash entry is listed once in filesystem.allowWrite."""
    assert _entry_listed_once(REPO_ROOT, _ALLOW_WRITE, _TRASH_ENTRY), (
        "~/.Trash is listed once in filesystem.allowWrite"
    )


def test_write_check_rejects_missing_trash_entry(tmp_path: Path) -> None:
    """Removing the Trash entry makes the write check fail."""
    dest = tmp_path / "no-trash"
    _copy_fixture(dest)
    _settings_without_trash(REPO_ROOT, dest)
    assert (dest / _SETTINGS_REL).is_file(), "the no-trash copy has a settings file"
    assert _entries_at(dest, _ALLOW_WRITE) is not None, (
        "the no-trash copy has a filesystem.allowWrite array"
    )
    count = _entry_count(dest, _ALLOW_WRITE, _TRASH_ENTRY)
    assert count == 0, (
        f"the no-trash copy really lost the entry: expected '0', got '{count}'"
    )
    assert not _entry_listed_once(dest, _ALLOW_WRITE, _TRASH_ENTRY), (
        "anti-vacuity: without the ~/.Trash entry the write check fails"
    )


def test_allow_write_is_sorted_case_sensitively() -> None:
    """filesystem.allowWrite is sorted in case-sensitive byte order."""
    assert _array_is_byte_sorted(REPO_ROOT, _ALLOW_WRITE), (
        "filesystem.allowWrite is sorted case-sensitively"
    )


def test_allow_write_order_check_rejects_appended_trash(tmp_path: Path) -> None:
    """Appending the Trash entry breaks the allowWrite byte-order check."""
    dest = tmp_path / "trash-appended"
    _copy_fixture(dest)
    _settings_with_entry_appended(REPO_ROOT, dest, _ALLOW_WRITE, _TRASH_ENTRY)
    entries = _entries_at(dest, _ALLOW_WRITE)
    assert entries is not None and entries[-1] == _TRASH_ENTRY, (
        "the appended copy really ends with ~/.Trash"
    )
    assert not _array_is_byte_sorted(dest, _ALLOW_WRITE), (
        "anti-vacuity: an appended ~/.Trash breaks the allowWrite order check"
    )


def test_zprofile_entry_listed_once_in_deny_write() -> None:
    """The zprofile entry is listed once in filesystem.denyWrite."""
    assert _entry_listed_once(REPO_ROOT, _DENY_WRITE, _ZPROFILE_ENTRY), (
        "~/.zprofile is listed once in filesystem.denyWrite"
    )


def test_deny_write_is_sorted_case_sensitively() -> None:
    """filesystem.denyWrite is sorted in case-sensitive byte order."""
    assert _array_is_byte_sorted(REPO_ROOT, _DENY_WRITE), (
        "filesystem.denyWrite is sorted case-sensitively"
    )


def test_deny_write_order_check_rejects_appended_zprofile(tmp_path: Path) -> None:
    """Appending the zprofile entry breaks the denyWrite byte-order check."""
    dest = tmp_path / "zprofile-appended"
    _copy_fixture(dest)
    _settings_with_entry_appended(REPO_ROOT, dest, _DENY_WRITE, _ZPROFILE_ENTRY)
    entries = _entries_at(dest, _DENY_WRITE)
    assert entries is not None and entries[-1] == _ZPROFILE_ENTRY, (
        "the appended copy really ends with ~/.zprofile"
    )
    assert not _array_is_byte_sorted(dest, _DENY_WRITE), (
        "anti-vacuity: an appended ~/.zprofile breaks the denyWrite order check"
    )


def test_system_entry_listed_once_in_ignore_violations() -> None:
    """The System entry is listed once in ignoreViolations."*"."""
    assert _entry_listed_once(REPO_ROOT, _IGNORE_VIOLATIONS, "/System"), (
        '/System is listed once in ignoreViolations."*"'
    )


def test_ignore_violations_is_sorted_case_sensitively() -> None:
    """ignoreViolations."*" is sorted in case-sensitive byte order."""
    assert _array_is_byte_sorted(REPO_ROOT, _IGNORE_VIOLATIONS), (
        'ignoreViolations."*" is sorted case-sensitively'
    )


def test_ignore_violations_order_check_rejects_appended_system(
    tmp_path: Path,
) -> None:
    """Appending the System entry breaks the ignoreViolations byte-order check."""
    dest = tmp_path / "system-appended"
    _copy_fixture(dest)
    _settings_with_entry_appended(REPO_ROOT, dest, _IGNORE_VIOLATIONS, "/System")
    entries = _entries_at(dest, _IGNORE_VIOLATIONS)
    assert entries is not None and entries[-1] == "/System", (
        "the appended copy really ends with /System"
    )
    assert not _array_is_byte_sorted(dest, _IGNORE_VIOLATIONS), (
        "anti-vacuity: an appended /System breaks the ignoreViolations order check"
    )


@_SKIP_WINDOWS_BASH
def test_sourced_config_leaves_applescript_unset_without_sandbox() -> None:
    """Sourcing the config without SANDBOX_RUNTIME leaves the variable unset."""
    assert _config_leaves_applescript_unset(REPO_ROOT), (
        "sourcing the config without SANDBOX_RUNTIME leaves SAFE_RM_USE_APPLESCRIPT unset"
    )


@_SKIP_WINDOWS_BASH
def test_sourced_config_sets_applescript_no_in_sandbox() -> None:
    """Sourcing the config with SANDBOX_RUNTIME=1 sets the variable to no."""
    assert _config_sets_applescript_no_in_sandbox(REPO_ROOT), (
        "sourcing the config with SANDBOX_RUNTIME=1 sets SAFE_RM_USE_APPLESCRIPT=no"
    )


@_SKIP_WINDOWS_BASH
def test_config_without_gate_sets_applescript_when_unmarked(tmp_path: Path) -> None:
    """Removing the gate makes the unmarked source set the variable."""
    dest = tmp_path / "no-gate"
    _copy_fixture(dest)
    _config_without_gate(REPO_ROOT, dest)
    _assert_removed(
        "the no-gate copy lost exactly the gate and its fi",
        dest,
        _CONFIG_REL,
        2,
    )
    assert not _config_leaves_applescript_unset(dest), (
        "anti-vacuity: without the gate the unmarked source sets the variable"
    )


def test_activation_selector_resolves_under_users() -> None:
    """selectFile in seedSafeRmConfig resolves under src/users."""
    assert _selector_resolves(REPO_ROOT), (
        "selectFile in seedSafeRmConfig resolves under src/users"
    )


def test_selector_typo_stops_resolving(tmp_path: Path) -> None:
    """A selector typo makes the resolution check fail."""
    dest = tmp_path / "selector-typo"
    _copy_fixture(dest)
    _home_with_selector_typo(REPO_ROOT, dest)
    _assert_removed(
        "the selector copy lost exactly the original selector line",
        dest,
        _HOME_NIX_REL,
        1,
    )
    assert not _selector_resolves(dest), "anti-vacuity: a selector typo stops resolving"


def test_seed_entry_deploys_config_through_overlay() -> None:
    """seedSafeRmConfig seeds ~/.safe-rm/config after linkGeneration."""
    assert _seed_entry_uses_overlay(REPO_ROOT), (
        "seedSafeRmConfig seeds ~/.safe-rm/config after linkGeneration"
    )


def test_missing_seeder_call_fails_seed_entry_check(tmp_path: Path) -> None:
    """Removing the seeder call makes the seed entry check fail."""
    dest = tmp_path / "no-seeder"
    _copy_fixture(dest)
    _block_without_line("seedSafeRmConfig", "symlinks seed-writable", REPO_ROOT, dest)
    _assert_removed(
        "the no-seeder copy lost exactly the seeder line",
        dest,
        _HOME_NIX_REL,
        1,
    )
    assert not _seed_entry_uses_overlay(dest), (
        "anti-vacuity: without the seeder call the seed entry check fails"
    )


def test_managed_safe_rm_entry_is_writable_and_annotated() -> None:
    """The managed safe-rm entry is writable and carries the suppression."""
    assert _symlink_entry_is_writable(REPO_ROOT), (
        "the managed safe-rm config entry is writable and carries the "
        "config-method suppression"
    )


def test_missing_writable_flag_fails_entry_check(tmp_path: Path) -> None:
    """Removing the writable flag makes the entry check fail."""
    dest = tmp_path / "not-writable"
    _copy_fixture(dest)
    _symlink_entry_without_line("writable = true;", REPO_ROOT, dest)
    _assert_removed(
        "the not-writable copy lost exactly the writable flag",
        dest,
        _HOME_NIX_REL,
        1,
    )
    assert not _symlink_entry_is_writable(dest), (
        "anti-vacuity: without writable = true the entry check fails"
    )


def test_missing_suppression_comment_fails_entry_check(tmp_path: Path) -> None:
    """Removing the suppression comment makes the entry check fail."""
    dest = tmp_path / "no-suppression"
    _copy_fixture(dest)
    _symlink_entry_without_line("check-suppress:config-method:", REPO_ROOT, dest)
    _assert_removed(
        "the no-suppression copy lost exactly the comment line",
        dest,
        _HOME_NIX_REL,
        1,
    )
    assert not _symlink_entry_is_writable(dest), (
        "anti-vacuity: without the suppression comment the entry check fails"
    )


def test_verify_list_names_seed() -> None:
    """The verify activation runs after seedSafeRmConfig."""
    assert _verify_list_names_seed(REPO_ROOT), (
        "the verify activation runs after seedSafeRmConfig"
    )


def test_missing_verify_entry_fails_verify_check(tmp_path: Path) -> None:
    """Removing the list entry makes the verify check fail."""
    dest = tmp_path / "verify-missing"
    _copy_fixture(dest)
    _block_without_line(
        "verifyManagedSymlinkPaths",
        '"seedSafeRmConfig"',
        REPO_ROOT,
        dest,
    )
    _assert_removed(
        "the verify copy lost exactly the list entry",
        dest,
        _HOME_NIX_REL,
        1,
    )
    assert not _verify_list_names_seed(dest), (
        "anti-vacuity: without the list entry the verify check fails"
    )


def test_verify_before_fails_ordering_check(tmp_path: Path) -> None:
    """Moving the verify entry to entryBefore makes the ordering check fail."""
    # WHY a separate twin: dropping the entry fails for the missing entry alone,
    # so only changing entryAfter to entryBefore proves the ordering itself.
    dest = tmp_path / "verify-before"
    _copy_fixture(dest)
    _block_with_word_change(
        "verifyManagedSymlinkPaths",
        "entryAfter",
        "entryBefore",
        REPO_ROOT,
        dest,
    )
    _assert_removed(
        "the ordering copy changed exactly one line",
        dest,
        _HOME_NIX_REL,
        1,
    )
    assert not _verify_list_names_seed(dest), (
        "anti-vacuity: entryBefore fails the ordering check"
    )
