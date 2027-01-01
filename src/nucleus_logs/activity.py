"""Typed activity records, plain F1 lines, decoding, and the per-integration reporter."""

import json
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar, Literal, cast

from nucleus.core import output
from nucleus.core.jsonio import JSON
from nucleus_logs import console, context, schemas, store

"""Public API of this module."""
__all__ = (
    "MAX_EVENT_BYTES",
    "ActivityRecord",
    "CompletionRecord",
    "GitHookAttempt",
    "GitHookSkip",
    "HarnessApproval",
    "HarnessFilter",
    "HarnessLabel",
    "HarnessNotify",
    "ICloudScan",
    "ICloudTarget",
    "Level",
    "Outcome",
    "PlainRecord",
    "Reporter",
    "append_event",
    "append_plain",
    "decode_line",
    "decode_plain",
)

"""A plain line's level: notice renders no word, warning and error render theirs."""
type Level = Literal["notice", "warning", "error"]

"""The finite outcome vocabulary shared by changing activity records."""
type Outcome = Literal["changed", "unchanged", "skipped", "warning", "error"]

"""A single append write of at most one page cannot interleave with another, so an
event is refused once its line plus its newline reaches this size."""
MAX_EVENT_BYTES = 4096

"""A run of newlines, which a one-line message normalizes to one space."""
_NEWLINE_RUN = re.compile(r"[\r\n]+")

"""The UTC timestamp shape a plain line starts with."""
_PLAIN_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

"""The terminal level each plain level carries; a notice renders no level word."""
_TERMINAL_LEVELS: Mapping[Level, output.Level | None] = MappingProxyType(
    {
        "error": output.Level.ERROR,
        "notice": None,
        "warning": output.Level.WARNING,
    }
)


class _Record:
    """Shared schema identity metadata for one typed activity record."""

    __slots__ = ()

    SCHEMA_ID: ClassVar[str]


@dataclass(frozen=True, slots=True)
class PlainRecord:
    """One decoded plain log line."""

    timestamp: str
    integration: str
    level: Level
    message: str

    def to_mapping(self) -> dict[str, JSON]:
        """Return the parsed plain record as its JSON object fields."""
        return {
            "timestamp": self.timestamp,
            "integration": self.integration,
            "level": self.level,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class ICloudTarget(_Record):
    """One iCloud target mark outcome."""

    timestamp: str
    path: str
    outcome: Literal["changed", "unchanged", "error"]
    message: str | None = None
    kind: Literal["target"] = "target"

    SCHEMA_ID: ClassVar[str] = "shell.icloud.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this target record."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "path": self.path,
                "message": self.message,
                "outcome": self.outcome,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class ICloudScan(_Record):
    """One iCloud recursive scan start or end record."""

    timestamp: str
    phase: Literal["start", "end"]
    roots: int
    scanned: int | None = None
    changed: int | None = None
    unchanged: int | None = None
    errors: int | None = None
    kind: Literal["scan"] = "scan"

    SCHEMA_ID: ClassVar[str] = "shell.icloud.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this scan record."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "phase": self.phase,
                "roots": self.roots,
                "scanned": self.scanned,
                "changed": self.changed,
                "unchanged": self.unchanged,
                "errors": self.errors,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class CompletionRecord(_Record):
    """One completion generation or deployment outcome."""

    timestamp: str
    kind: Literal["generation", "deployment"]
    target: str
    outcome: Literal["changed", "unchanged", "warning", "error"]
    tool: str | None = None
    message: str | None = None

    SCHEMA_ID: ClassVar[str] = "shell.completions.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this completion record."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "target": self.target,
                "outcome": self.outcome,
                "tool": self.tool,
                "message": self.message,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class GitHookAttempt(_Record):
    """One git hook installation attempt."""

    timestamp: str
    repo: str
    outcome: Literal["installed", "error"]
    message: str | None = None
    kind: Literal["attempt"] = "attempt"

    SCHEMA_ID: ClassVar[str] = "shell.git-hook-installation.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this hook attempt."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "repo": self.repo,
                "outcome": self.outcome,
                "message": self.message,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class GitHookSkip(_Record):
    """One git hook installation skipped before any attempt.

    ``repo`` holds the probed working directory when git is unavailable.
    """

    timestamp: str
    repo: str
    reason: Literal[
        "no-config", "missing-prek", "missing-git", "already-checked", "in-progress"
    ]
    kind: Literal["skip"] = "skip"

    SCHEMA_ID: ClassVar[str] = "shell.git-hook-installation.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this hook skip."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "repo": self.repo,
                "reason": self.reason,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class HarnessFilter(_Record):
    """One harness filter decision."""

    timestamp: str
    id: str
    harness: str
    decision: str
    source: Literal["filter", "none"]
    filter: str | None = None
    rule: str | None = None
    latency_ms: int | None = None
    summary: str | None = None
    digest: str | None = None
    kind: Literal["filter"] = "filter"

    SCHEMA_ID: ClassVar[str] = "harness.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this filter event."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "id": self.id,
                "harness": self.harness,
                "decision": self.decision,
                "source": self.source,
                "filter": self.filter,
                "rule": self.rule,
                "latency_ms": self.latency_ms,
                "summary": self.summary,
                "digest": self.digest,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class HarnessApproval(_Record):
    """One harness approval decision."""

    timestamp: str
    id: str
    harness: str
    decision: str
    source: Literal["approval", "none"]
    summary: str | None = None
    digest: str | None = None
    latency_ms: int | None = None
    kind: Literal["approval"] = "approval"

    SCHEMA_ID: ClassVar[str] = "harness.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this approval event."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "id": self.id,
                "harness": self.harness,
                "decision": self.decision,
                "source": self.source,
                "summary": self.summary,
                "digest": self.digest,
                "latency_ms": self.latency_ms,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class HarnessNotify(_Record):
    """One harness notification delivery outcome, without its body text."""

    timestamp: str
    id: str
    harness: str
    decision: str
    latency_ms: int | None = None
    digest: str | None = None
    kind: Literal["notify"] = "notify"

    SCHEMA_ID: ClassVar[str] = "harness.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this notify event."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "id": self.id,
                "harness": self.harness,
                "decision": self.decision,
                "latency_ms": self.latency_ms,
                "digest": self.digest,
                "timestamp": self.timestamp,
            },
        )


@dataclass(frozen=True, slots=True)
class HarnessLabel(_Record):
    """One reviewer verdict attached to a harness event id."""

    timestamp: str
    id: str
    verdict: Literal["correct", "false-allow", "false-deny"]
    source: Literal["label", "none"]
    note: str | None = None
    kind: Literal["label"] = "label"

    SCHEMA_ID: ClassVar[str] = "harness.v1"

    def to_mapping(self) -> dict[str, JSON]:
        """Return the canonical JSON mapping for this label event."""
        return _mapping(
            self.SCHEMA_ID,
            {
                "kind": self.kind,
                "id": self.id,
                "verdict": self.verdict,
                "source": self.source,
                "note": self.note,
                "timestamp": self.timestamp,
            },
        )


"""Every typed structured activity record."""
type ActivityRecord = (
    ICloudTarget
    | ICloudScan
    | CompletionRecord
    | GitHookAttempt
    | GitHookSkip
    | HarnessFilter
    | HarnessApproval
    | HarnessNotify
    | HarnessLabel
)


@dataclass(frozen=True, slots=True)
class _Shape:
    """The required, optional, enum, and integer fields of one schema variant."""

    kind: str
    required: tuple[str, ...]
    optional: tuple[str, ...]
    enums: Mapping[str, tuple[str, ...]]
    integers: tuple[str, ...]


def _shape(
    kind: str,
    required: tuple[str, ...],
    optional: tuple[str, ...] = (),
    *,
    enums: Mapping[str, tuple[str, ...]] | None = None,
    integers: tuple[str, ...] = (),
) -> _Shape:
    """Build one immutable variant constraint record."""
    return _Shape(
        kind=kind,
        required=required,
        optional=optional,
        enums=MappingProxyType(dict(enums or {})),
        integers=integers,
    )


"""The field constraints each schema variant enforces before it decodes."""
_SHAPES: Mapping[tuple[str, str, str | None], _Shape] = MappingProxyType(
    {
        ("harness.v1", "approval", None): _shape(
            "approval",
            ("timestamp", "kind", "id", "harness", "decision", "source"),
            ("summary", "digest", "latency_ms"),
            enums={"source": ("approval", "none")},
            integers=("latency_ms",),
        ),
        ("harness.v1", "filter", None): _shape(
            "filter",
            ("timestamp", "kind", "id", "harness", "decision", "source"),
            ("filter", "rule", "latency_ms", "summary", "digest"),
            enums={"source": ("filter", "none")},
            integers=("latency_ms",),
        ),
        ("harness.v1", "label", None): _shape(
            "label",
            ("timestamp", "kind", "id", "verdict", "source"),
            ("note",),
            enums={
                "verdict": ("correct", "false-allow", "false-deny"),
                "source": ("label", "none"),
            },
        ),
        ("harness.v1", "notify", None): _shape(
            "notify",
            ("timestamp", "kind", "id", "harness", "decision"),
            ("latency_ms", "digest"),
            integers=("latency_ms",),
        ),
        ("shell.completions.v1", "deployment", None): _shape(
            "deployment",
            ("timestamp", "kind", "target", "outcome"),
            ("message",),
            enums={"outcome": ("changed", "unchanged", "warning", "error")},
        ),
        ("shell.completions.v1", "generation", None): _shape(
            "generation",
            ("timestamp", "kind", "target", "outcome"),
            ("tool", "message"),
            enums={"outcome": ("changed", "unchanged", "warning", "error")},
        ),
        ("shell.git-hook-installation.v1", "attempt", None): _shape(
            "attempt",
            ("timestamp", "kind", "repo", "outcome"),
            ("message",),
            enums={"outcome": ("installed", "error")},
        ),
        ("shell.git-hook-installation.v1", "skip", None): _shape(
            "skip",
            ("timestamp", "kind", "repo", "reason"),
            (),
            enums={
                "reason": (
                    "no-config",
                    "missing-prek",
                    "missing-git",
                    "already-checked",
                    "in-progress",
                )
            },
        ),
        ("shell.icloud.v1", "scan", "end"): _shape(
            "scan",
            (
                "timestamp",
                "kind",
                "phase",
                "roots",
                "scanned",
                "changed",
                "unchanged",
                "errors",
            ),
            (),
            enums={"phase": ("end",)},
            integers=(
                "roots",
                "scanned",
                "changed",
                "unchanged",
                "errors",
            ),
        ),
        ("shell.icloud.v1", "scan", "start"): _shape(
            "scan",
            ("timestamp", "kind", "phase", "roots"),
            (),
            enums={"phase": ("start",)},
            integers=("roots",),
        ),
        ("shell.icloud.v1", "target", None): _shape(
            "target",
            ("timestamp", "kind", "path", "outcome"),
            ("message",),
            enums={"outcome": ("changed", "unchanged", "error")},
        ),
    }
)


def append_plain(
    integration: str, level: Level, message: str, *, directory: Path | None = None
) -> None:
    """Append one plain F1 activity line for ``integration`` to its plain log."""
    log_name = schemas.plain_log_for_integration(integration)
    if log_name is None:
        raise console.LogsError(f"unknown integration '{integration}'")
    line = _plain_line(_now(), integration, level, message)
    store.append_line(_root(directory), log_name, line)


def append_event(
    log_name: str, record: ActivityRecord, *, directory: Path | None = None
) -> None:
    """Append one validated typed activity record to its event log."""
    line = _event_line(log_name, record)
    store.append_line(_root(directory), log_name, line)


def decode_line(
    log_name: str, line: str, *, path: str, line_number: int
) -> ActivityRecord:
    """Decode one structured event line under ``log_name``, refusing malformed history."""
    where = f"{path}:{line_number}"
    try:
        parsed: object = json.loads(line)
    except ValueError:
        raise console.LogsError(f"{where}: not valid JSON") from None
    if not isinstance(parsed, Mapping):
        raise console.LogsError(f"{where}: not a JSON object")
    # WHY the cast: json object keys are strings, and the isinstance check proved
    # this is a mapping rather than an array or scalar.
    mapping = cast("Mapping[str, object]", parsed)
    expected = schemas.expected_schema_for_log(log_name)
    if expected is None:
        raise console.LogsError(f"{where}: unknown event log identity '{log_name}'")
    schema_id = expected
    if "$schema" in mapping:
        urn_value = mapping["$schema"]
        parsed_urn = (
            schemas.parse_urn(urn_value) if isinstance(urn_value, str) else None
        )
        if parsed_urn is None:
            raise console.LogsError(f"{where}: unknown schema URN '{urn_value}'")
        namespace, version = parsed_urn
        if schemas.SCHEMA_VERSIONS.get(namespace) != version:
            raise console.LogsError(f"{where}: unknown schema URN '{urn_value}'")
        schema_id = schemas.schema_id_for(namespace, version)
        if schema_id != expected:
            raise console.LogsError(
                f"{where}: schema '{schema_id}' does not belong to log '{log_name}'"
            )
    return _decode_mapping(schema_id, mapping, where)


def decode_plain(
    log_name: str, line: str, *, path: str, line_number: int
) -> PlainRecord:
    """Decode one plain activity line under ``log_name``, refusing malformed history."""
    where = f"{path}:{line_number}"
    integration = schemas.integration_for_log(log_name)
    if integration is None:
        raise console.LogsError(f"{where}: unknown plain log identity '{log_name}'")
    parts = line.split(" ", 1)
    timestamp = parts[0]
    if not _timestamp(timestamp):
        raise console.LogsError(f"{where}: malformed timestamp '{timestamp}'")
    prefix = f"{_label(integration)}: "
    if len(parts) == 1 or not parts[1].startswith(prefix):
        raise console.LogsError(f"{where}: missing '{prefix}' prefix")
    message = parts[1].removeprefix(prefix)
    level: Level = "notice"
    if message.startswith("warning: "):
        level, message = "warning", message.removeprefix("warning: ")
    elif message.startswith("error: "):
        level, message = "error", message.removeprefix("error: ")
    return PlainRecord(
        timestamp=timestamp,
        integration=integration,
        level=level,
        message=message,
    )


@dataclass(frozen=True, slots=True)
class Reporter:
    """One integration's plain log, optional event log, and shown terminal lines."""

    integration: str
    event_log: str | None = None
    directory: Path | None = None

    def record(self, record: ActivityRecord, *, message: str, show: bool) -> None:
        """Write a record to the plain log and event log, and show it when asked."""
        event_line = (
            _event_line(self.event_log, record) if self.event_log is not None else None
        )
        level = _record_level(record)
        append_plain(self.integration, level, message, directory=self.directory)
        if show:
            _emit_terminal(self.integration, level, message)
        if event_line is not None and self.event_log is not None:
            store.append_line(_root(self.directory), self.event_log, event_line)

    def warning(self, message: str) -> None:
        """Write and show a warning line under this integration's prefix."""
        append_plain(self.integration, "warning", message, directory=self.directory)
        _emit_terminal(self.integration, "warning", message)

    def error(self, message: str) -> None:
        """Write and show an error line under this integration's prefix."""
        append_plain(self.integration, "error", message, directory=self.directory)
        _emit_terminal(self.integration, "error", message)

    def target(
        self,
        path: str,
        outcome: Literal["changed", "unchanged", "error"],
        message: str | None = None,
    ) -> ICloudTarget:
        """Build one iCloud target record stamped with the current timestamp."""
        return ICloudTarget(
            timestamp=_now(), path=path, outcome=outcome, message=message
        )

    def scan(
        self,
        phase: Literal["start", "end"],
        roots: int,
        scanned: int | None = None,
        changed: int | None = None,
        unchanged: int | None = None,
        errors: int | None = None,
    ) -> ICloudScan:
        """Build one iCloud scan record stamped with the current timestamp."""
        return ICloudScan(
            timestamp=_now(),
            phase=phase,
            roots=roots,
            scanned=scanned,
            changed=changed,
            unchanged=unchanged,
            errors=errors,
        )

    def completion(
        self,
        kind: Literal["generation", "deployment"],
        target: str,
        outcome: Literal["changed", "unchanged", "warning", "error"],
        tool: str | None = None,
        message: str | None = None,
    ) -> CompletionRecord:
        """Build one completion record stamped with the current timestamp."""
        return CompletionRecord(
            timestamp=_now(),
            kind=kind,
            target=target,
            outcome=outcome,
            tool=tool,
            message=message,
        )

    def attempt(
        self,
        repo: str,
        outcome: Literal["installed", "error"],
        message: str | None = None,
    ) -> GitHookAttempt:
        """Build one git hook attempt record stamped with the current timestamp."""
        return GitHookAttempt(
            timestamp=_now(), repo=repo, outcome=outcome, message=message
        )

    def skip(
        self,
        repo: str,
        reason: Literal[
            "no-config", "missing-prek", "missing-git", "already-checked", "in-progress"
        ],
    ) -> GitHookSkip:
        """Build one git hook skip record stamped with the current timestamp."""
        return GitHookSkip(timestamp=_now(), repo=repo, reason=reason)


def _event_line(log_name: str, record: ActivityRecord) -> str:
    """Validate ``record`` under ``log_name`` and return its canonical event line."""
    expected = schemas.expected_schema_for_log(log_name)
    if expected is None:
        raise console.LogsError(f"unknown event log identity '{log_name}'")
    if record.SCHEMA_ID != expected:
        raise console.LogsError(
            f"schema '{record.SCHEMA_ID}' does not belong to log '{log_name}'"
        )
    mapping = _safe_mapping(record.to_mapping())
    _decode_mapping(expected, mapping, log_name)
    line = _serialize(mapping)
    _check_size(line)
    return line


def _decode_mapping(
    schema_id: str, mapping: Mapping[str, object], where: str
) -> ActivityRecord:
    """Validate and build one typed record from a schema mapping."""
    shape = _select_shape(schema_id, mapping, where)
    _check_shape(shape, mapping, where)
    if schema_id == "harness.v1":
        timestamp = mapping["timestamp"]
        if not isinstance(timestamp, str) or not _timestamp(timestamp):
            raise console.LogsError(
                f"{where}: field 'timestamp' is not an RFC3339 UTC timestamp"
            )
    return _build_record(schema_id, shape.kind, mapping)


def _select_shape(schema_id: str, mapping: Mapping[str, object], where: str) -> _Shape:
    """Return the variant shape named by a record's kind and scan phase."""
    if "kind" not in mapping:
        raise console.LogsError(f"{where}: missing required field 'kind'")
    kind = mapping["kind"]
    if not isinstance(kind, str) or not kind:
        raise console.LogsError(f"{where}: field 'kind' must be a nonempty string")
    kinds = {key[1] for key in _SHAPES if key[0] == schema_id}
    if kind not in kinds:
        raise console.LogsError(
            f"{where}: unknown kind '{kind}' for schema '{schema_id}'"
        )
    if schema_id == "shell.icloud.v1" and kind == "scan":
        if "phase" not in mapping:
            raise console.LogsError(f"{where}: missing required field 'phase'")
        phase = mapping["phase"]
        if phase not in ("start", "end"):
            raise console.LogsError(
                f"{where}: field 'phase' must be one of: start, end"
            )
        return _SHAPES[(schema_id, "scan", cast("Literal['start', 'end']", phase))]
    return _SHAPES[(schema_id, kind, None)]


def _check_shape(shape: _Shape, mapping: Mapping[str, object], where: str) -> None:
    """Refuse a mapping whose fields do not fit ``shape``."""
    allowed = {"$schema", *shape.required, *shape.optional}
    for name in shape.required:
        if name not in mapping:
            raise console.LogsError(f"{where}: missing required field '{name}'")
    for name in sorted(mapping):
        if name not in allowed:
            raise console.LogsError(
                f"{where}: unexpected field '{name}' for {shape.kind}"
            )
    for name in (*shape.required, *shape.optional):
        if name not in mapping:
            continue
        value = mapping[name]
        choices = shape.enums.get(name)
        if choices is not None:
            if not isinstance(value, str) or value not in choices:
                raise console.LogsError(
                    f"{where}: field '{name}' must be one of: {', '.join(choices)}"
                )
        elif name in shape.integers:
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise console.LogsError(
                    f"{where}: field '{name}' must be a nonnegative integer"
                )
        elif not isinstance(value, str) or not value:
            raise console.LogsError(
                f"{where}: field '{name}' must be a nonempty string"
            )


def _build_record(
    schema_id: str, kind: str, mapping: Mapping[str, object]
) -> ActivityRecord:
    """Construct the typed record for a validated schema variant."""
    # WHY the casts: _check_shape proved each enum matches the literal set its
    # record field carries, so these casts only restore what validation checked.
    if schema_id == "shell.icloud.v1" and kind == "target":
        return ICloudTarget(
            timestamp=_text(mapping, "timestamp"),
            path=_text(mapping, "path"),
            outcome=cast(
                "Literal['changed', 'unchanged', 'error']", _text(mapping, "outcome")
            ),
            message=_optional_text(mapping, "message"),
        )
    if schema_id == "shell.icloud.v1" and kind == "scan":
        return ICloudScan(
            timestamp=_text(mapping, "timestamp"),
            phase=cast("Literal['start', 'end']", _text(mapping, "phase")),
            roots=_number(mapping, "roots"),
            scanned=_optional_number(mapping, "scanned"),
            changed=_optional_number(mapping, "changed"),
            unchanged=_optional_number(mapping, "unchanged"),
            errors=_optional_number(mapping, "errors"),
        )
    if schema_id == "shell.completions.v1":
        return CompletionRecord(
            timestamp=_text(mapping, "timestamp"),
            kind=cast("Literal['generation', 'deployment']", kind),
            target=_text(mapping, "target"),
            outcome=cast(
                "Literal['changed', 'unchanged', 'warning', 'error']",
                _text(mapping, "outcome"),
            ),
            tool=_optional_text(mapping, "tool"),
            message=_optional_text(mapping, "message"),
        )
    if schema_id == "shell.git-hook-installation.v1" and kind == "attempt":
        return GitHookAttempt(
            timestamp=_text(mapping, "timestamp"),
            repo=_text(mapping, "repo"),
            outcome=cast("Literal['installed', 'error']", _text(mapping, "outcome")),
            message=_optional_text(mapping, "message"),
        )
    if schema_id == "shell.git-hook-installation.v1" and kind == "skip":
        return GitHookSkip(
            timestamp=_text(mapping, "timestamp"),
            repo=_text(mapping, "repo"),
            reason=cast(
                "Literal['no-config', 'missing-prek', 'missing-git', 'already-checked', 'in-progress']",
                _text(mapping, "reason"),
            ),
        )
    if schema_id == "harness.v1" and kind == "filter":
        return HarnessFilter(
            timestamp=_text(mapping, "timestamp"),
            id=_text(mapping, "id"),
            harness=_text(mapping, "harness"),
            decision=_text(mapping, "decision"),
            source=cast("Literal['filter', 'none']", _text(mapping, "source")),
            filter=_optional_text(mapping, "filter"),
            rule=_optional_text(mapping, "rule"),
            latency_ms=_optional_number(mapping, "latency_ms"),
            summary=_optional_text(mapping, "summary"),
            digest=_optional_text(mapping, "digest"),
        )
    if schema_id == "harness.v1" and kind == "approval":
        return HarnessApproval(
            timestamp=_text(mapping, "timestamp"),
            id=_text(mapping, "id"),
            harness=_text(mapping, "harness"),
            decision=_text(mapping, "decision"),
            source=cast("Literal['approval', 'none']", _text(mapping, "source")),
            summary=_optional_text(mapping, "summary"),
            digest=_optional_text(mapping, "digest"),
            latency_ms=_optional_number(mapping, "latency_ms"),
        )
    if schema_id == "harness.v1" and kind == "notify":
        return HarnessNotify(
            timestamp=_text(mapping, "timestamp"),
            id=_text(mapping, "id"),
            harness=_text(mapping, "harness"),
            decision=_text(mapping, "decision"),
            latency_ms=_optional_number(mapping, "latency_ms"),
            digest=_optional_text(mapping, "digest"),
        )
    if schema_id == "harness.v1" and kind == "label":
        return HarnessLabel(
            timestamp=_text(mapping, "timestamp"),
            id=_text(mapping, "id"),
            verdict=cast(
                "Literal['correct', 'false-allow', 'false-deny']",
                _text(mapping, "verdict"),
            ),
            source=cast("Literal['label', 'none']", _text(mapping, "source")),
            note=_optional_text(mapping, "note"),
        )
    raise console.LogsError(f"unknown schema variant '{schema_id}:{kind}'")


def _text(mapping: Mapping[str, object], name: str) -> str:
    """Return a validated string field from ``mapping``."""
    # WHY the cast: _check_shape proved this required field is a string.
    return cast("str", mapping[name])


def _optional_text(mapping: Mapping[str, object], name: str) -> str | None:
    """Return an optional validated string field from ``mapping``."""
    if name not in mapping:
        return None
    # WHY the cast: _check_shape proved this present optional field is a string.
    return cast("str", mapping[name])


def _number(mapping: Mapping[str, object], name: str) -> int:
    """Return a validated integer field from ``mapping``."""
    # WHY the cast: _check_shape proved this required field is an integer.
    return cast("int", mapping[name])


def _optional_number(mapping: Mapping[str, object], name: str) -> int | None:
    """Return an optional validated integer field from ``mapping``."""
    if name not in mapping:
        return None
    # WHY the cast: _check_shape proved this present optional field is an integer.
    return cast("int", mapping[name])


def _record_level(record: ActivityRecord) -> Level:
    """Return the plain level a record's outcome renders at."""
    if isinstance(record, (ICloudTarget, CompletionRecord, GitHookAttempt)):
        if record.outcome == "warning":
            return "warning"
        if record.outcome == "error":
            return "error"
    return "notice"


def _mapping(schema_id: str, values: Mapping[str, str | int | None]) -> dict[str, JSON]:
    """Build a canonical mapping with the schema URN and no null fields."""
    namespace, separator, version_text = schema_id.rpartition(".v")
    if not separator or not namespace or not version_text.isdigit():
        raise console.LogsError(f"unknown schema id '{schema_id}'")
    mapping: dict[str, JSON] = {
        "$schema": schemas.urn_for(namespace, int(version_text))
    }
    for key, value in values.items():
        if value is not None:
            mapping[key] = value
    return mapping


def _label(integration: str) -> str:
    """Return the display label an integration prints on its plain and terminal lines."""
    label = schemas.plain_log_label(integration)
    if label is None:
        raise console.LogsError(f"unknown integration '{integration}'")
    return label


def _plain_line(timestamp: str, integration: str, level: Level, message: str) -> str:
    """Return the exact plain log line for one integration message."""
    text = _normalize(_safe_text(message))
    return f"{timestamp} {_label(integration)}: {_level_word(level)}{text}"


def _level_word(level: str) -> str:
    """Return the level word a plain or terminal line inserts."""
    if level == "notice":
        return ""
    if level == "warning":
        return "warning: "
    if level == "error":
        return "error: "
    raise console.LogsError(f"unknown level '{level}'")


def _emit_terminal(integration: str, level: Level, message: str) -> None:
    """Write one owned terminal line to stdout for notice, stderr for warning and error."""
    text = _normalize(_safe_text(message))
    line = output.format_integration_line(
        _label(integration), text, level=_TERMINAL_LEVELS[level]
    )
    stream = sys.stderr if level in ("warning", "error") else sys.stdout
    output.write_line(stream, line + "\n")


def _normalize(message: str) -> str:
    """Collapse newline runs into one space so a message stays one line."""
    return _NEWLINE_RUN.sub(" ", message)


def _safe_text(text: str) -> str:
    """Return UTF-8 safe text, escaping lone surrogates to backslash sequences."""
    return text.encode("utf-8", errors="backslashreplace").decode("utf-8")


def _safe_mapping(mapping: Mapping[str, JSON]) -> dict[str, JSON]:
    """Return ``mapping`` with every string value made valid UTF-8."""
    return {
        key: _safe_text(value) if isinstance(value, str) else value
        for key, value in mapping.items()
    }


def _root(directory: Path | None) -> Path:
    """Return the explicit directory or the USER log root."""
    return context.scope_dir("user") if directory is None else directory


def _now() -> str:
    """Return the current UTC timestamp in the one canonical form."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _timestamp(value: str) -> bool:
    """Return whether ``value`` is a real RFC3339 UTC second timestamp."""
    if _PLAIN_TIMESTAMP.fullmatch(value) is None:
        return False
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _serialize(mapping: Mapping[str, JSON]) -> str:
    """Return ``mapping`` as one compact line with sorted keys."""
    return json.dumps(
        dict(mapping), ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )


def _check_size(line: str) -> None:
    """Refuse a line whose write would reach the page limit once its newline is added."""
    size = len(line.encode("utf-8", errors="backslashreplace"))
    if size + 1 >= MAX_EVENT_BYTES:
        raise console.LogsError(
            f"event is {size} bytes, a line plus its newline must stay under "
            f"{MAX_EVENT_BYTES}"
        )
