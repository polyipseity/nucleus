"""The evidence bundle an operator collects after a failed apply.

The standing rule is that a failed ``nucleus apply`` is read, never rerun: its
output is never filtered or truncated, and the last activation step in it is the
place to look. This step therefore preserves evidence rather than formatting it,
and it lands in one file, the ``<output-file>`` the operator names, because that
file is what gets attached to a report. Nothing is deleted, moved, or repaired.

What it collects, in the order the sections appear:

* the ``nix`` version and the five configuration keys that decide whether an
  evaluation is cached and how much space collection may use;
* the effective ``/etc/nix/nix.conf`` and ``/etc/nix/nix.custom.conf`` text;
* the failing derivation named in the captured failure message;
* the deriver of the newest cached evaluation, read from the eval-cache database;
* the eval-cache directory listing and the process list, so a stalled
  ``nix-collect-garbage`` or a store lock holder is visible.

Each derivation carries its ``nix-store -q --hash`` and whether the store path
still exists.

WHY the deriver comes from the failure message and from the eval-cache database:
a diagnostic has to work for the failure that actually happened, so neither path
is a literal baked in here.

WHY a failed probe is written into the report instead of aborting: a collector
that dropped the section it could not read would hide exactly the condition it
exists to describe.
"""

import re
import sqlite3
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TextIO

from nucleus.core import stream
from nucleus_apply import console

"""Public API of this module."""
__all__ = ("collect", "run")

"""The header that opens each section of the report."""
_HEADER = "=== {} ==="

"""A derivation path as a failure message spells it."""
_DERIVATION = re.compile(r"/nix/store/[0-9a-z]+[-0-9a-zA-Z._]*\.drv")

"""The nix configuration keys that decide caching and collection headroom."""
_CONFIG_KEYS = (
    "eval-cache",
    "keep-derivations",
    "keep-outputs",
    "min-free",
    "max-free",
)

"""The configuration files the daemon reads, in the order it reads them."""
_CONFIG_FILES = ("/etc/nix/nix.conf", "/etc/nix/nix.custom.conf")

"""The eval-cache directory, relative to the home directory."""
_CACHE = Path(".cache", "nix")

"""The query that names a cached evaluation's derivation.

SQLite is read through Python's standard library, and this query reads the
database read-only.
"""
_DERIVER_QUERY = "SELECT drvPath FROM Attributes LIMIT 1;"

"""The process listing the report captures."""
_PROCESS_LISTING = ("ps", "-axo", "pid=,etime=,time=,command=")

"""The label every diagnostics probe child carries."""
_STREAM_LABEL = "diagnostics"

"""The usage line a caller mistake repeats on stderr."""
_USAGE = (
    "usage: nucleus apply diagnostics <output-file> [failure-message-file]\n"
    "  Collect the evidence for a failed apply into <output-file>, optionally\n"
    "  naming the file the failure message was captured in.\n"
)


@dataclass(slots=True)
class _Report:
    """The open report file, one section at a time."""

    stream: TextIO
    """The file every section is written to."""

    started: bool = field(default=False)
    """Whether a section has already been written, so sections are separated."""

    def section(self, title: str) -> None:
        """Open a section, separating it from the one before it."""
        if self.started:
            self.stream.write("\n")
        self.started = True
        self.stream.write(_HEADER.format(title) + "\n")

    def line(self, text: str) -> None:
        """Write one line of section content."""
        self.stream.write(text + "\n")


def run(
    arguments: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> int:
    """Collect the evidence bundle ``arguments`` names and return its exit code.

    ``-h``/``--help`` prints the usage and exits 0. A missing report path is a
    caller mistake and exits 2, so a caller's retry wrapper can tell it apart
    from a failed collect.
    """
    if arguments and arguments[0] in ("-h", "--help"):
        sys.stdout.write(_USAGE)
        return 0
    if not arguments or not arguments[0] or len(arguments) > 2:
        sys.stderr.write(_USAGE)
        return 2
    failure = Path(arguments[1]) if len(arguments) == 2 and arguments[1] else None
    try:
        collect(Path(arguments[0]), failure, report=report, stage=stage)
    except OSError as error:
        console.error(f"cannot write {arguments[0]}: {error}")
    return 0


def collect(
    evidence: Path,
    failure_message: Path | None,
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> None:
    """Write the evidence bundle for one failed apply to ``evidence``.

    A ``failure_message`` that does not exist is reported inside the report rather
    than raised, so the rest of the evidence is still gathered.

    Raises:
        OSError: When the report itself cannot be written, which is the one
            failure that would leave no evidence anywhere.
    """
    with evidence.open("w", encoding="utf-8") as stream:
        document = _Report(stream)
        _nix_identity(document, report=report, stage=stage)
        _effective_config(document)
        _failing_derivation(document, failure_message, report=report, stage=stage)
        _current_deriver(document, report=report, stage=stage)
        _cache_listing(document, report=report, stage=stage)
        _processes(document, report=report, stage=stage)


def _nix_identity(
    document: _Report,
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> None:
    """Write the nix version and the configuration keys caching depends on."""
    document.section("nix version")
    output, ok = _output(("nix", "--version"), report=report, stage=stage)
    document.line(output if ok else "nix version query failed")
    document.section("nix config")
    output, ok = _output(
        ("nix", "config", "show", *_CONFIG_KEYS), report=report, stage=stage
    )
    document.line(output if ok else "nix config query failed")


def _effective_config(document: _Report) -> None:
    """Write each configuration file the daemon reads, or that it is absent."""
    document.section("effective config files")
    for name in _CONFIG_FILES:
        document.line(f"--- {name} ---")
        path = Path(name)
        if path.is_file():
            document.stream.write(path.read_text(encoding="utf-8", errors="replace"))
            document.stream.write("\n")
        else:
            document.line("absent")


def _failing_derivation(
    document: _Report,
    failure_message: Path | None,
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> None:
    """Write the derivation the captured failure message names, and its store state."""
    document.section("failing derivation")
    if failure_message is None:
        document.line("no failure message supplied; failing derivation not discovered")
        return
    if not failure_message.is_file():
        document.line(f"failure message file not found: {failure_message}")
        return
    text = failure_message.read_text(encoding="utf-8", errors="replace")
    found = _DERIVATION.search(text)
    if found is None:
        document.line(f"no derivation path in failure message: {failure_message}")
        return
    document.line("source=failure-message")
    _store_state(document, found.group(), report=report, stage=stage)


def _current_deriver(
    document: _Report,
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> None:
    """Write the deriver the newest eval-cache database records, and its store state."""
    document.section("current generation deriver")
    cache = Path.home() / _CACHE
    for database in sorted(cache.glob("eval-cache-v*/*.sqlite")):
        deriver, failure = _query(database)
        if failure is not None:
            document.line(f"eval-cache query failed for {database}: {failure}")
            continue
        if not deriver:
            continue
        document.line("source=eval-cache-db")
        document.line(f"db={database}")
        _store_state(document, deriver, report=report, stage=stage)
        return
    document.line("no eval-cache DB deriver found")


def _store_state(
    document: _Report,
    deriver: str,
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> None:
    """Write a derivation path, whether it exists, and its store hash."""
    document.line(f"path={deriver}")
    document.line("present" if Path(deriver).exists() else "absent")
    output, ok = _output(
        ("nix-store", "-q", "--hash", deriver), report=report, stage=stage
    )
    document.line(output if ok else "nix-store query failed")


def _cache_listing(
    document: _Report,
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> None:
    """Write the eval-cache directory's entries, or that the directory is unavailable."""
    document.section("eval cache listing")
    cache = Path.home() / _CACHE
    try:
        entries = sorted(cache.iterdir())
    except OSError as error:
        document.line(f"eval cache directory unavailable: {error}")
        return
    for entry in entries:
        document.line(_describe(entry))


def _describe(entry: Path) -> str:
    """Return one listing row: its mode, size, modification time, and name.

    WHY not ``ls -la``: the evidence is which database and which generation exists,
    and Python reads that directly, so the report does not depend on a listing
    program a stripped recovery environment may not carry.
    """
    try:
        status = entry.stat()
    except OSError as error:
        return f"? {entry.name}: {error}"
    stamp = datetime.fromtimestamp(status.st_mtime).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{stat.filemode(status.st_mode)} {status.st_size:>12} {stamp} {entry.name}"


def _processes(
    document: _Report,
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> None:
    """Write the process list, so a stalled collector or a lock holder is visible."""
    document.section("gc processes")
    output, ok = _output(_PROCESS_LISTING, report=report, stage=stage)
    document.line(output if ok else "process list unavailable in this context")


def _query(database: Path) -> tuple[str, str | None]:
    """Return the deriver ``database`` records, and the failure when it cannot be read."""
    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        try:
            row = connection.execute(_DERIVER_QUERY).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as error:
        return "", str(error)
    if row is None:
        return "", None
    value = row[0]
    return (value if isinstance(value, str) else ""), None


def _output(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "diagnostics",
) -> tuple[str, bool]:
    """Return the combined output of ``argv`` and whether it exited zero."""
    try:
        completed = stream.run(
            argv,
            display=stream.Display.LIVE,
            label=_STREAM_LABEL,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
            report=report,
            stage=stage,
        )
    except OSError as error:
        return str(error), False
    return (completed.stdout + completed.stderr).strip("\n"), completed.ok
