"""Argument parsing, mode dispatch, and exit codes for writing-lint."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, cast

from . import autofix, bands, config, extract, metrics, rules
from .config import WritingLintError
from .suppressions import SUPPRESSION_MARKER

"""Public API of this module."""
__all__ = (
    "MODES",
    "SCOPES",
    "build_parser",
    "main",
    "run_autofix",
    "run_diff",
    "run_files",
    "run_stdin",
    "run_sweep",
    "write_result",
)

"""Supported writing-lint operation modes."""
MODES = ("files", "stdin", "sweep", "diff", "autofix", "migrate-config")
"""File extension scopes accepted by sweep and autofix."""
SCOPES = ("md", "md+code", "all")


def _read_stdin() -> str:
    """Read standard input as UTF-8 regardless of the host locale encoding."""
    # WHY: sys.stdin.buffer.read() is typed Any here, while bytes.decode returns
    # str on success.
    return cast("str", sys.stdin.buffer.read().decode("utf-8"))


def write_result(value: Any, output: Path | None) -> None:
    """Write a JSON result to stdout or the requested output path."""
    text = json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    try:
        if output is None:
            sys.stdout.write(text)
        else:
            output.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise WritingLintError(f"cannot write result: {exc}") from exc


def run_files(
    paths: list[str],
    profile: str,
    effective: dict[str, Any],
    bands_path: Path | None = None,
) -> dict[str, Any]:
    """Analyze the named files and return the files-mode result."""
    metrics.require_corpus()
    findings: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    known = extract.MD_EXTENSIONS | extract.CODE_EXTENSIONS | extract.DATA_EXTENSIONS
    for raw in paths:
        path = Path(raw)
        text, warning_kind = extract.read_source(path)
        if warning_kind is not None:
            warnings.append(
                extract.make_warning(warning_kind, str(path), "binary content skipped")
            )
            continue
        extension = extract.normalized_extension(path.suffix)
        if extension not in known:
            warnings.append(
                extract.make_warning("unknown-format", str(path), "treated as prose")
            )
        result, file_findings = rules.analyze_source(
            text, extension, str(path), profile, effective, bands_path
        )
        results.append(result)
        findings.extend(file_findings)
    return {
        "findings": findings,
        "mode": "files",
        "profile": profile,
        "results": results,
        "warnings": warnings,
    }


def run_stdin(
    text: str,
    extension: str,
    profile: str,
    effective: dict[str, Any],
    bands_path: Path | None = None,
) -> dict[str, Any]:
    """Analyze stdin text with a virtual extension and return the result."""
    result, findings = rules.analyze_source(
        text, extension, "<stdin>", profile, effective, bands_path
    )
    return {
        "findings": findings,
        "mode": "stdin",
        "profile": profile,
        "results": [result],
        "warnings": [],
    }


def run_sweep(
    paths: list[str],
    args: argparse.Namespace,
    effective: dict[str, Any],
) -> dict[str, Any]:
    """Walk the given roots and analyze files in the selected scope."""
    metrics.require_corpus()
    selected = extract.selected_extensions(args.scope, args.ext)
    extra = {extract.normalized_extension(item) for item in args.ext}
    findings: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    for path in extract.candidate_files(paths):
        text, warning_kind = extract.read_source(path)
        if warning_kind is not None:
            warnings.append(
                extract.make_warning(warning_kind, str(path), "binary content skipped")
            )
            continue
        extension = extract.normalized_extension(path.suffix)
        if extension not in selected and args.scope != "all" and extension not in extra:
            continue
        if extension not in (
            extract.MD_EXTENSIONS | extract.CODE_EXTENSIONS | extract.DATA_EXTENSIONS
        ):
            warnings.append(
                extract.make_warning("unknown-format", str(path), "treated as prose")
            )
        result, file_findings = rules.analyze_source(
            text, extension, str(path), args.profile, effective, args.bands
        )
        results.append(result)
        findings.extend(file_findings)
    return {
        "findings": findings,
        "mode": "sweep",
        "profile": args.profile,
        "results": results,
        "warnings": warnings,
    }


def run_diff(
    text: str,
    profile: str,
    effective: dict[str, Any],
    bands_path: Path | None = None,
) -> dict[str, Any]:
    """Analyze added lines from a unified diff and return the result."""
    metrics.require_corpus()
    sections, warnings = extract.parse_diff(text)
    findings: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    known = extract.MD_EXTENSIONS | extract.CODE_EXTENSIONS | extract.DATA_EXTENSIONS
    for path, added in sections:
        extension = (
            ".md"
            if path == "<diff>"
            else extract.normalized_extension(Path(path).suffix)
        )
        if extension not in known:
            warnings.append(
                extract.make_warning("unknown-format", path, "treated as prose")
            )
        result, file_findings = rules.analyze_source(
            added, extension, path, profile, effective, bands_path
        )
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
    """Apply available autofixes to the selected files and report changes."""
    metrics.require_corpus()
    selected = extract.selected_extensions(args.scope, args.ext)
    extra = {extract.normalized_extension(item) for item in args.ext}
    changed: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    for path in extract.candidate_files(paths):
        text, warning_kind = extract.read_source(path)
        if warning_kind is not None:
            warnings.append(
                extract.make_warning(warning_kind, str(path), "binary content skipped")
            )
            continue
        extension = extract.normalized_extension(path.suffix)
        if extension not in selected and args.scope != "all" and extension not in extra:
            continue
        updated, mechanical, conservative = autofix.apply_fixes(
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
    """Build the command-line argument parser for writing-lint."""
    parser = argparse.ArgumentParser(
        prog="writing-lint",
        description="Deterministic readability checks for human-facing text.",
        epilog=(
            f"modes: {', '.join(MODES)}\n"
            "diff input: unified diff on stdin, added lines only\n"
            "autofix: mechanical fixes always; --conservative enables rewrites\n"
            f"suppression marker: {SUPPRESSION_MARKER} <rule>: <reason>\n"
            f"per-repo config: {config.CONFIG_RELATIVE_PATH}"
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
        default=config.CONFIG_RELATIVE_PATH,
        help="per-repo config for checks and migrate-config (default: %(default)s)",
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
    parser.add_argument("--extract", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--sentences", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--effective-config", action="store_true", help=argparse.SUPPRESS
    )
    parser.add_argument("--bands", type=Path, help=argparse.SUPPRESS)
    parser.add_argument(
        "--profile",
        choices=bands.BAND_PROFILES,
        default="general",
        help="readability band profile (default: %(default)s)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the selected writing-lint mode and return the exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.check_corpus:
            metrics.require_corpus()
            return 0
        if args.effective_config:
            write_result(config.load_config(args.config), None)
            return 0
        if args.extract:
            text = _read_stdin()
            extension = extract.normalized_extension(args.as_extension)
            write_result(
                {
                    "lines": extract.extract_prose_lines(text, extension),
                    "prose": extract.extract_prose(text, extension),
                },
                None,
            )
            return 0
        if args.sentences:
            text = _read_stdin()
            extension = extract.normalized_extension(args.as_extension)
            write_result(
                metrics.split_sentences(extract.extract_prose(text, extension)), None
            )
            return 0
        if args.analyze:
            write_result(
                metrics.analyze_text(_read_stdin(), args.profile, args.bands), None
            )
            return 0
        if args.mode is None:
            raise WritingLintError("no mode selected; run --help")
        if args.mode == "files":
            if not args.paths:
                raise WritingLintError("files mode needs at least one path")
            effective = config.load_config(args.config)
            write_result(
                run_files(args.paths, args.profile, effective, args.bands), args.output
            )
        elif args.mode == "stdin":
            effective = config.load_config(args.config)
            write_result(
                run_stdin(
                    _read_stdin(),
                    extract.normalized_extension(args.as_extension),
                    args.profile,
                    effective,
                    args.bands,
                ),
                args.output,
            )
        elif args.mode == "sweep":
            effective = config.load_config(args.config)
            write_result(run_sweep(args.paths or ["."], args, effective), args.output)
        elif args.mode == "diff":
            effective = config.load_config(args.config)
            write_result(
                run_diff(_read_stdin(), args.profile, effective, args.bands),
                args.output,
            )
        elif args.mode == "autofix":
            if not args.paths:
                raise WritingLintError("autofix mode needs at least one path")
            write_result(run_autofix(args.paths, args), args.output)
        elif args.mode == "migrate-config":
            write_result(
                config.migrate_config(config.read_config(args.config)), args.output
            )
        else:
            raise WritingLintError(f"mode '{args.mode}' is not available; run --help")
        return 0
    except WritingLintError as exc:
        print(f"writing-lint: {exc}", file=sys.stderr)
        return 2
