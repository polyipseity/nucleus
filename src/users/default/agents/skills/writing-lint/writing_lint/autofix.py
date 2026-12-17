"""Mechanical and conservative rewrites for autofix mode."""

import re

from .extract import MD_EXTENSIONS, extract_prose_lines
from .suppressions import SUPPRESSION_MARKER

"""Public API of this module."""
__all__ = (
    "FLAGGED_PHRASES",
    "LONG_SENTENCE_WORDS",
    "apply_fixes",
    "conservative_line",
    "mechanical_line",
    "paragraph_line",
    "split_long_sentences",
)

"""Word count above which a sentence may be split."""
LONG_SENTENCE_WORDS = 30
"""Replacement phrases used by conservative rewrites."""
FLAGGED_PHRASES = {
    "additionally": "also",
    "in order to": "to",
    "leverage": "use",
    "utilize": "use",
    "utilized": "used",
    "utilizes": "uses",
}


def mechanical_line(line: str, extension: str) -> str:
    """Apply mechanical whitespace, heading, and bullet fixes to one line."""
    fixed = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", line.rstrip())
    if extension in MD_EXTENSIONS:
        heading = re.match(r"^(\s{0,3}#{1,6}\s+)(.+)$", fixed)
        if heading and heading.group(2)[0].islower():
            fixed = (
                heading.group(1) + heading.group(2)[0].upper() + heading.group(2)[1:]
            )
        fixed = re.sub(r"^(\s*)[-*+](?=\s)", r"\1-", fixed)
    return fixed


def paragraph_line(line: str) -> bool:
    """Whether a line belongs to a joinable prose paragraph."""
    stripped = line.strip()
    if not stripped or SUPPRESSION_MARKER in line:
        return False
    if re.match(r"^\s{0,3}#{1,6}\s", line):
        return False
    if re.match(r"^\s*[-*+]\s", line):
        return False
    return not (stripped.startswith("|") or re.match(r"^\s*(`{3,}|~{3,})", line))


def split_long_sentences(text: str) -> tuple[str, int]:
    """Split long sentences at a conjunction and return the text and change count."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    rewritten: list[str] = []
    changes = 0
    for sentence in sentences:
        conjunction = re.search(r",\s+(and|but|so|yet)\s+", sentence)
        if len(sentence.split()) > LONG_SENTENCE_WORDS and conjunction is not None:
            head = sentence[: conjunction.start()].rstrip()
            tail = sentence[conjunction.end() :]
            if (
                len(head.split()) <= LONG_SENTENCE_WORDS
                and len(tail.split()) <= LONG_SENTENCE_WORDS
            ):
                rewritten.append(head + ".")
                rewritten.append(tail[0].upper() + tail[1:])
                changes += 1
                continue
        rewritten.append(sentence)
    return " ".join(rewritten), changes


def conservative_line(line: str) -> tuple[str, int]:
    """Apply conservative phrase rewrites and sentence splits to a line."""
    changes = 0
    for phrase, replacement in FLAGGED_PHRASES.items():
        pattern = re.compile(r"\b" + re.escape(phrase) + r"\b", re.IGNORECASE)

        def replace(match: re.Match[str], replacement: str = replacement) -> str:
            """Substitute one matched phrase while counting the change."""
            nonlocal changes
            changes += 1
            if match.group(0)[0].isupper():
                return replacement[0].upper() + replacement[1:]
            return replacement

        line = pattern.sub(replace, line)
    line, splits = split_long_sentences(line)
    return line, changes + splits


def apply_fixes(
    text: str, extension: str, allow_conservative: bool
) -> tuple[str, int, int]:
    """Apply mechanical and optional conservative fixes to file text."""
    lines = text.splitlines()
    numbers = set(extract_prose_lines(text, extension))
    updated = list(lines)
    mechanical = 0
    conservative = 0
    for number in sorted(numbers):
        line = lines[number - 1]
        if SUPPRESSION_MARKER in line:
            continue
        fixed = mechanical_line(line, extension)
        if allow_conservative:
            fixed, rewrites = conservative_line(fixed)
            conservative += rewrites
        if fixed != line:
            updated[number - 1] = fixed
            mechanical += 1
    output: list[str] = []
    index = 0
    while index < len(updated):
        number = index + 1
        if (
            extension in MD_EXTENSIONS
            and number in numbers
            and paragraph_line(updated[index])
        ):
            group = [updated[index]]
            following = index + 1
            while (
                following < len(updated)
                and following + 1 in numbers
                and paragraph_line(updated[following])
            ):
                group.append(updated[following])
                following += 1
            if len(group) > 1:
                output.append(" ".join(group))
                mechanical += len(group) - 1
                index = following
                continue
        output.append(updated[index])
        index += 1
    separator = "\r\n" if "\r\n" in text else "\n"
    ending = separator if text.endswith(("\n", "\r")) else ""
    return separator.join(output) + ending, mechanical, conservative
