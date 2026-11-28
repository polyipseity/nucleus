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
import json
import sys
from pathlib import Path
from typing import Any

import jsonschema
import nltk

CURRENT_CONFIG_VERSION = 1
MODES = ("files", "stdin", "sweep", "diff", "autofix", "migrate-config")
SUPPRESSION_MARKER = "agents-skill-writing-lint:"
CONFIG_RELATIVE_PATH = Path(".agents/skills/writing-lint/config.json")
SCHEMA_PATH = Path(__file__).with_name("config.schema.json")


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


def write_result(config: dict[str, Any], output: Path | None) -> None:
    text = json.dumps(config, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    try:
        if output is None:
            sys.stdout.write(text)
        else:
            output.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise WritingLintError(f"cannot write result: {exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="writing-lint",
        description="Deterministic readability checks for human-facing text.",
        epilog=(
            f"modes: {', '.join(MODES)}\n"
            f"suppression marker: {SUPPRESSION_MARKER} <rule>: <reason>\n"
            f"per-repo config: {CONFIG_RELATIVE_PATH}"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--mode", choices=MODES, help="operation to run")
    parser.add_argument(
        "--config",
        type=Path,
        default=CONFIG_RELATIVE_PATH,
        help="config file for migrate-config (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write migrate-config JSON here instead of stdout",
    )
    parser.add_argument(
        "--check-corpus",
        action="store_true",
        help="verify that NLTK can find the cmudict corpus and exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.check_corpus:
            require_corpus()
            return 0
        if args.mode is None:
            raise WritingLintError("no mode selected; run --help")
        if args.mode != "migrate-config":
            raise WritingLintError(f"mode '{args.mode}' is not available; run --help")
        write_result(migrate_config(read_config(args.config)), args.output)
        return 0
    except WritingLintError as exc:
        print(f"writing-lint: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
