"""The apply history record: append, trim, read, and render.

This module owns the file, its record shape, and both renderings. The record is
append-only JSON lines trimmed to the configured retention count, so an
interrupted apply still leaves every earlier entry readable.
"""

import json
import stat
import sys
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, stream
from nucleus_apply import env

"""Public API of this module."""
__all__ = (
    "HistoryError",
    "entries_human",
    "history_path",
    "latest_human",
    "limit",
    "read_entries",
    "record",
    "render_json",
)

"""The field order the human renderings print."""
_FIELDS = (
    "result",
    "phase",
    "appliedAt",
    "host",
    "user",
    "repoRoot",
    "commitHash",
    "branch",
    "detachedHead",
    "appliedCommitTag",
    "lastTagOnBranch",
    "hasUnstaged",
    "hasStaged",
    "hasUntracked",
    "isDirty",
)

"""The record keys in the order the record writes them."""
_RECORD_KEYS = (
    "version",
    "appliedAt",
    "result",
    "phase",
    "host",
    "user",
    "repoRoot",
    "commitHash",
    "branch",
    "detachedHead",
    "appliedCommitTag",
    "lastTagOnBranch",
    "hasUnstaged",
    "hasStaged",
    "hasUntracked",
    "isDirty",
)

"""The label every history git probe child carries."""
_STREAM_LABEL = "history"

"""The default retention count when the config file says nothing."""
_DEFAULT_LIMIT = 256

"""The message ``status`` prints when the file holds no record."""
NO_HISTORY = "No apply history yet."


class HistoryError(Exception):
    """A history file line that cannot be read as one record."""


def history_path() -> Path:
    """Return ``<USER root>/state/apply/history.jsonl``."""
    return env.user_root() / "state" / "apply" / "history.jsonl"


def limit() -> int:
    """Return the retention count, where ``0`` disables writes and negative is unlimited."""
    path = env.config_path()
    if not path.is_file():
        return _DEFAULT_LIMIT
    document = _object(jsonio.read(path))
    if document is None:
        return _DEFAULT_LIMIT
    value = document.get("applyHistoryLimit")
    if value is None:
        return _DEFAULT_LIMIT
    text = _tostring(value)
    if not text:
        return _DEFAULT_LIMIT
    if any(character not in "0123456789-" for character in text):
        return _DEFAULT_LIMIT
    try:
        return int(text)
    except ValueError:
        # WHY: a string of digits and dashes can still fail ``int``, so return
        # the unlimited value instead.
        return -1


def record(
    result: str,
    phase: str | None,
    root: Path,
    host: str,
    user: str,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Append one record for ``result`` at ``phase`` and trim to the retention count."""
    keep = limit()
    if keep == 0:
        return
    path = history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = _entry(result, phase, root, host, user, report=report, stage=stage)
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=".history.", delete=False
    ) as handle:
        temporary = Path(handle.name)
        if path.exists():
            handle.write(path.read_text(encoding="utf-8"))
        handle.write(line + "\n")
    try:
        if keep >= 0:
            lines = temporary.read_text(encoding="utf-8").splitlines(keepends=True)
            if len(lines) > keep:
                temporary.write_text("".join(lines[-keep:]), encoding="utf-8")
        temporary.replace(path)
        path.chmod(mode)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def read_entries() -> tuple[dict[str, jsonio.JSON], ...]:
    """Return every record oldest first, raising on the first line that is not one."""
    path = history_path()
    if not path.is_file() or path.stat().st_size == 0:
        return ()
    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    entries: list[dict[str, jsonio.JSON]] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            raise HistoryError(f"apply-history: corrupt line {number}: empty line")
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            raise HistoryError(
                f"apply-history: corrupt line {number}: invalid JSON"
            ) from None
        if not isinstance(parsed, dict):
            raise HistoryError(f"apply-history: corrupt line {number}: invalid JSON")
        entries.append(parsed)
    return tuple(entries)


def render_json(entries: Sequence[Mapping[str, jsonio.JSON]]) -> str:
    """Return the ``{"version":1,"entries":[...]}`` JSON line."""
    document = {"version": 1, "entries": list(entries)}
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n"


def latest_human() -> str:
    """Return the newest record as field-per-line text."""
    entries = read_entries()
    if not entries:
        return f"{NO_HISTORY}\n"
    return f"{_human(entries[-1])}\n"


def entries_human(count: int) -> str:
    """Return the newest ``count`` records, most recent first, one block each."""
    entries = read_entries()
    # WHY the no-history line: a count below one selects nothing and prints the
    # same line an empty file prints.
    if count < 1 or not entries:
        return f"{NO_HISTORY}\n"
    newest = list(reversed(entries))[:count]
    return "\n\n".join(_human(entry) for entry in newest) + "\n"


def _human(entry: Mapping[str, jsonio.JSON]) -> str:
    """Return one record as ``key: value`` lines in the documented field order."""
    return "\n".join(f"{field}: {_text(entry.get(field))}" for field in _FIELDS)


def _entry(
    result: str,
    phase: str | None,
    root: Path,
    host: str,
    user: str,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> dict[str, jsonio.JSON]:
    """Return one record with the documented key order and value shapes."""
    git = _git_fields(root, report=report, stage=stage)
    values: dict[str, jsonio.JSON] = {
        "version": 1,
        "appliedAt": _now(),
        "result": result,
        "phase": None if phase is None or phase == "null" else phase,
        "host": host,
        "user": user,
        "repoRoot": str(root),
        "commitHash": git["commitHash"],
        "branch": git["branch"],
        "detachedHead": git["detachedHead"],
        "appliedCommitTag": git["appliedCommitTag"],
        "lastTagOnBranch": git["lastTagOnBranch"],
        "hasUnstaged": git["hasUnstaged"],
        "hasStaged": git["hasStaged"],
        "hasUntracked": git["hasUntracked"],
        "isDirty": git["isDirty"],
    }
    return {key: values[key] for key in _RECORD_KEYS}


def _now() -> str:
    """Return the current time as RFC3339 UTC with milliseconds."""
    moment = datetime.now(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _git_fields(
    root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> dict[str, jsonio.JSON]:
    """Return the git-derived fields, every one null when git cannot answer."""
    nulls: dict[str, jsonio.JSON] = {
        "commitHash": None,
        "branch": None,
        "detachedHead": None,
        "appliedCommitTag": None,
        "lastTagOnBranch": None,
        "hasUnstaged": None,
        "hasStaged": None,
        "hasUntracked": None,
        "isDirty": None,
    }
    if not root.is_dir():
        return nulls
    inside = _git(
        root, "rev-parse", "--is-inside-work-tree", report=report, stage=stage
    )
    if not inside.ok:
        return nulls
    commit = _git(root, "rev-parse", "--short", "HEAD", report=report, stage=stage)
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD", report=report, stage=stage)
    symbolic = _git(root, "symbolic-ref", "-q", "HEAD", report=report, stage=stage)
    tags = _git(
        root,
        "tag",
        "--points-at",
        "HEAD",
        "--sort=-creatordate",
        report=report,
        stage=stage,
    )
    reachable = _git(
        root, "describe", "--tags", "--abbrev=0", report=report, stage=stage
    )
    porcelain = _git(root, "status", "--porcelain", report=report, stage=stage)
    staged, unstaged, untracked = _porcelain(porcelain.stdout)
    return {
        "commitHash": _nullable(commit.stdout),
        "branch": _nullable(branch.stdout),
        "detachedHead": not symbolic.ok,
        "appliedCommitTag": _nullable(
            tags.stdout.splitlines()[0] if tags.stdout else ""
        ),
        "lastTagOnBranch": _nullable(reachable.stdout),
        "hasUnstaged": unstaged,
        "hasStaged": staged,
        "hasUntracked": untracked,
        "isDirty": staged or unstaged or untracked,
    }


def _git(
    root: Path,
    *arguments: str,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> process.Completed:
    """Run one ``git -C root`` probe whose failure is an answer, not an error.

    The probe streams live to stderr and keeps the child visible; git's
    ``No tags can describe...`` line on a checkout with no reachable tag is an
    intentional diagnostic of the history probe, not noise to suppress.
    """
    # WHY stderr stays live: a checkout with no reachable tag makes git
    # describe print "No tags can describe...", and that line is an intentional
    # history diagnostic rather than a failure to suppress or hide.
    return stream.run(
        ("git", "-C", str(root), *arguments),
        display=stream.Display.LIVE,
        label=_STREAM_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )


def _nullable(value: str) -> str | None:
    """Return ``value`` stripped as an optional string, or none when it is empty."""
    text = value.strip()
    return text or None


def _porcelain(output: str) -> tuple[bool, bool, bool]:
    """Return the staged, unstaged, and untracked flags of ``git status --porcelain``."""
    staged = False
    unstaged = False
    untracked = False
    for line in output.splitlines():
        if not line:
            continue
        if line.startswith("??"):
            untracked = True
            continue
        index = line[0]
        worktree = line[1] if len(line) > 1 else " "
        if index != " " and index != "?":
            staged = True
        if worktree != " ":
            unstaged = True
    return staged, unstaged, untracked


def _text(value: jsonio.JSON) -> str:
    """Render ``value`` as a scalar string, with containers as compact JSON."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _tostring(value: jsonio.JSON) -> str:
    """Render ``value`` as a string for the retention setting."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, jsonio.JSON]", value)
