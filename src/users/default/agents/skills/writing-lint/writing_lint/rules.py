"""Rule registry and evaluation of vocabulary, punctuation, and structure rules."""

import re
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any, cast

from . import config as config_module
from . import extract, metrics, suppressions

"""Public API of this module."""
__all__ = (
    "FILLER_WORDS",
    "HEDGE_WORDS",
    "NOMINAL_SUFFIXES",
    "RULE_DEFINITIONS",
    "RULE_IDS",
    "analyze_source",
    "evaluate",
)

"""Filler vocabulary flagged by the ai-filler rule."""
FILLER_WORDS = (
    "additionally",
    "align with",
    "crucial",
    "delve",
    "emphasizing",
    "enduring",
    "enhance",
    "fostering",
    "garner",
    "highlight",
    "interplay",
    "intricate",
    "leverage",
    "pivotal",
    "showcase",
    "tapestry",
    "testament",
    "underscore",
    "utilize",
    "vibrant",
)
"""Hedge words counted by the hedge rule."""
HEDGE_WORDS = (
    "arguably",
    "maybe",
    "might",
    "perhaps",
    "possibly",
    "potentially",
    "seemingly",
    "seems",
    "somewhat",
)
"""Word endings counted as nominalizations."""
NOMINAL_SUFFIXES = ("tion", "sion", "ment", "ness", "ity", "ance", "ence")
"""Pattern matching forced groups of three items."""
_THREE_RE = re.compile(
    r"\b[\w'-]+(?:\s+[\w'-]+){0,2},\s+[\w'-]+(?:\s+[\w'-]+){0,2},"
    r"\s+(?:and|or)\s+[\w'-]+(?:\s+[\w'-]+){0,2}\b",
    re.IGNORECASE,
)


def _count_words(text: str, words: tuple[str, ...]) -> int:
    """Count case-insensitive whole-word matches for a tuple of words."""
    return sum(
        len(re.findall(r"\b" + re.escape(word) + r"\b", text, re.IGNORECASE))
        for word in words
    )


def _count_filler(text: str) -> int:
    """Count filler vocabulary occurrences."""
    return _count_words(text, FILLER_WORDS)


def _count_hedges(text: str) -> int:
    """Count hedge word occurrences."""
    return _count_words(text, HEDGE_WORDS)


def _count_em_dashes(text: str) -> int:
    """Count em dash characters."""
    return text.count("\u2014")


def _count_groups_of_three(text: str) -> int:
    """Count forced groups of three."""
    return len(_THREE_RE.findall(text))


def _longest_sentence(text: str) -> int:
    """Return the word count of the longest sentence."""
    return max(
        (
            len(metrics.word_tokens(sentence))
            for sentence in metrics.split_sentences(text)
        ),
        default=0,
    )


def _longest_paragraph(text: str) -> int:
    """Return the word count of the longest paragraph."""
    return max(
        (
            len(metrics.word_tokens(paragraph))
            for paragraph in re.split(r"\n\s*\n", text)
        ),
        default=0,
    )


def _repeated_openings(text: str) -> int:
    """Count consecutive sentences with the same first two words."""
    openings = [
        tuple(word.lower() for word in metrics.word_tokens(sentence)[:2])
        for sentence in metrics.split_sentences(text)
    ]
    return sum(
        1
        for previous, current in pairwise(openings)
        if len(previous) == 2 and previous == current
    )


def _nominalizations(text: str) -> int:
    """Count words ending with a nominalization suffix."""
    return sum(
        1
        for word in metrics.word_tokens(text)
        if word.lower().endswith(NOMINAL_SUFFIXES)
    )


"""Rule metadata and measurement callables keyed by rule id."""
RULE_DEFINITIONS: dict[str, dict[str, Any]] = {
    "ai-filler": {
        "advice": "Name the action in plain words.",
        "detail": "AI filler vocabulary",
        "family": "vocabulary",
        "measure": _count_filler,
    },
    "em-dash": {
        "advice": "Use a full stop, a comma, or parentheses instead.",
        "detail": "em dash in prose",
        "family": "punctuation",
        "measure": _count_em_dashes,
    },
    "hedge": {
        "advice": "State the claim and give its evidence or its limit.",
        "detail": "stacked hedges",
        "family": "vocabulary",
        "measure": _count_hedges,
    },
    "long-paragraph": {
        "advice": "Split the paragraph around one idea per block.",
        "detail": "overlong paragraph",
        "family": "structure",
        "measure": _longest_paragraph,
    },
    "long-sentence": {
        "advice": "Cut clauses or split the sentence at a conjunction.",
        "detail": "overlong sentence",
        "family": "structure",
        "measure": _longest_sentence,
    },
    "nominalization": {
        "advice": "Use a verb and a direct object where the sentence allows it.",
        "detail": "stacked nominalizations",
        "family": "structure",
        "measure": _nominalizations,
    },
    "repeated-opening": {
        "advice": "Vary how the next sentence begins.",
        "detail": "repeated sentence opening",
        "family": "structure",
        "measure": _repeated_openings,
    },
    "rule-of-three": {
        "advice": "Keep the items that carry distinct facts.",
        "detail": "forced group of three",
        "family": "punctuation",
        "measure": _count_groups_of_three,
    },
}
"""Rule identifiers in sorted order."""
RULE_IDS = tuple(sorted(RULE_DEFINITIONS))


def evaluate(text: str, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return findings for rules whose measured value passes its threshold."""
    configured = config.get("rules", {})
    findings: list[dict[str, Any]] = []
    for rule_id in RULE_IDS:
        options = configured.get(rule_id)
        if not options:
            continue
        severity = options.get("severity", "off")
        if severity == "off":
            continue
        threshold = options.get("threshold", 0)
        definition = RULE_DEFINITIONS[rule_id]
        measure = cast("Callable[[str], int]", definition["measure"])
        value = measure(text)
        if value <= threshold:
            continue
        findings.append(
            {
                "advice": definition["advice"],
                "detail": definition["detail"],
                "family": definition["family"],
                "kind": rule_id,
                "line": None,
                "path": "",
                "rule": rule_id,
                "severity": severity,
                "threshold": threshold,
                "value": value,
            }
        )
    return findings


def analyze_source(
    text: str,
    extension: str,
    path: str,
    profile: str,
    config: dict[str, Any] | None = None,
    bands_path: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Analyze one source and return its result plus every finding."""
    # WHY: every analysis path must finish the corpus probe before textstat can
    # reach its on-demand nltk.download call.
    metrics.require_corpus()
    effective = config_module.load_config() if config is None else config
    prose = extract.extract_prose(text, extension)
    analysis = metrics.analyze_text(prose, profile, bands_path)
    markers = suppressions.parse_suppressions(text)
    findings: list[dict[str, Any]] = []
    for marker in markers:
        if not marker["valid"]:
            findings.append(
                {
                    "detail": marker["detail"],
                    "kind": "suppression-without-reason",
                    "line": marker["line"],
                    "path": path,
                }
            )
    exempted = suppressions.suppressed_rules(markers)
    if (
        not analysis["gated"]
        and not analysis["scores_within_band"]
        and not {"*", "readability"} & exempted
    ):
        findings.append(
            {
                "detail": (
                    f"prose outside the {profile} band (flesch={analysis['flesch']})"
                ),
                "kind": "readability",
                "line": None,
                "path": path,
            }
        )
    for finding in evaluate(prose, effective):
        if finding["rule"] in exempted or "*" in exempted:
            continue
        finding["path"] = path
        findings.append(finding)
    result = {
        "analysis": analysis,
        "path": path,
        "suppressions": markers,
    }
    return result, findings
