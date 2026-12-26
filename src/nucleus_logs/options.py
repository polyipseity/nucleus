"""The ``nucleus logs`` flag grammar, parsed per command group.

Options are parsed per group, so an option a group does not act on is refused
instead of being silently accepted.
"""

from dataclasses import dataclass, replace

from nucleus.core import cli as core_cli
from nucleus.core.cli import Parsed

"""Public API of this module."""
__all__ = ("Options", "from_parsed")


@dataclass(frozen=True, slots=True)
class Options:
    """Every flag any group can set, with the defaults."""

    name: str = ""
    scope: str = "user"
    as_json: bool = False
    dry_run: bool = False
    since: str = ""
    kind: str = ""
    harness: str = ""
    lines: str = "10"
    max_size: str = ""
    max_files: str = ""
    compress: str = ""
    expiry: str = ""
    label_id: str = ""
    label_verdict: str = ""
    note: str = ""
    label_log: str = ""


def from_parsed(parsed: Parsed, *, scope: str) -> Options:
    """Translate one parsed logs subcommand into the flag options structure."""
    options = Options()
    if "scope" in parsed.values:
        options = replace(options, scope=core_cli.value(parsed, "scope"))
    else:
        options = replace(options, scope=scope)
    if "log-name" in parsed.values:
        options = replace(options, name=core_cli.value(parsed, "log-name"))
    if "name" in parsed.values:
        options = replace(options, name=core_cli.value(parsed, "name"))
    if "id" in parsed.values:
        options = replace(options, label_id=core_cli.value(parsed, "id"))
    if "verdict" in parsed.values:
        options = replace(options, label_verdict=core_cli.value(parsed, "verdict"))
    if "label_log" in parsed.values:
        options = replace(options, label_log=core_cli.value(parsed, "label_log"))
    if "note" in parsed.values:
        options = replace(options, note=core_cli.value(parsed, "note"))
    for field in (
        "since",
        "kind",
        "harness",
        "lines",
        "max_size",
        "max_files",
        "compress",
        "expiry",
    ):
        if field in parsed.values:
            options = replace(options, **{field: core_cli.value(parsed, field)})
    for flag_name, field in (("json", "as_json"), ("dry_run", "dry_run")):
        if core_cli.flag(parsed, flag_name):
            options = replace(options, **{field: True})
    return options
