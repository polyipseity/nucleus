"""Parse and validate reasoned suppression markers."""

import re
from typing import Any

"""Public API of this module."""
__all__ = (
    "SUPPRESSION_MARKER",
    "SUPPRESSION_RE",
    "parse_suppressions",
    "suppressed_rules",
)

"""Marker text introducing a writing-lint suppression."""
SUPPRESSION_MARKER = "agents-skill-writing-lint:"
"""Pattern matching a reasoned suppression marker."""
SUPPRESSION_RE = re.compile(
    re.escape(SUPPRESSION_MARKER) + r"\s*([a-z][a-z-]*)\[([^\]]+)\]\s*:\s*(\S.*?)\s*$"
)


def parse_suppressions(text: str) -> list[dict[str, Any]]:
    """Parse suppression markers and validation details from text."""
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


def suppressed_rules(suppressions: list[dict[str, Any]]) -> set[str]:
    """Return the rule names that a valid marker exempts."""
    return {
        item["rule"]
        for item in suppressions
        if item["valid"] and item["scope"] in ("ignore-file", "ignore-line")
    }
