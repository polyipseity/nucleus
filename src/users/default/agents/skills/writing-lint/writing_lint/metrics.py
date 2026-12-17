"""textstat-backed readability scores and the ported word helpers."""

import re
from pathlib import Path
from typing import Any

# WHY: PEP 723 skill dependencies, installed by the skill's uv run or managed interpreter.
import nltk  # ty: ignore[import-not-found]
import textstat  # ty: ignore[import-not-found]

from . import bands
from .config import WritingLintError

"""Public API of this module."""
__all__ = (
    "METRICS",
    "MINIMUM_SENTENCES",
    "MINIMUM_WORDS",
    "SCORE_FUNCTIONS",
    "SMOG_SENTENCES",
    "analyze_text",
    "complex_word_count",
    "difficult_word_count",
    "is_familiar",
    "load_familiar_words",
    "require_corpus",
    "split_sentences",
    "syllables",
    "word_tokens",
)

"""Minimum sentence count before readability scores are reported."""
MINIMUM_SENTENCES = 8
"""Minimum word count before readability scores are reported."""
MINIMUM_WORDS = 120
"""Minimum sentence count required for a SMOG score."""
SMOG_SENTENCES = 10
"""Names of the readability metrics in report order."""
METRICS = bands.METRICS
"""Textstat formula callables keyed by metric name."""
SCORE_FUNCTIONS = {
    "ari": textstat.automated_readability_index,
    "cli": textstat.coleman_liau_index,
    "dale_chall": textstat.dale_chall_readability_score,
    "flesch": textstat.flesch_reading_ease,
    "fk": textstat.flesch_kincaid_grade,
    "fog": textstat.gunning_fog,
    "smog": textstat.smog_index,
}

"""Placeholder character used to protect periods during sentence splitting."""
_DOT = "\ue000"
"""Abbreviations whose periods must not end a sentence."""
_ABBREVIATIONS = (
    "e.g.",
    "i.e.",
    "etc.",
    "approx.",
    "vs.",
    "cf.",
    "fig.",
    "al.",
    "no.",
)
"""Pattern matching word tokens."""
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")
"""Pattern matching vowel groups for syllable counting."""
_VOWEL_RE = re.compile(r"[aeiouy]+")
"""Spelling exceptions for syllable counting."""
_SYLLABLE_OVERRIDES: dict[str, int] = {
    "business": 2,
    "create": 2,
    "every": 2,
    "people": 2,
    "quiet": 2,
    "science": 2,
}
"""Suffixes tried when checking familiar-word inflections."""
_INFLECTIONS = ("s", "es", "ed", "ing", "ly", "er", "est")
"""Path to the shipped Dale-Chall familiar word list."""
_FAMILIAR_WORDS_PATH = Path(__file__).resolve().parent / "data" / "dale_chall_words.txt"


def require_corpus() -> None:
    # WHY: textstat 0.7.13 guards the cmudict lookup but still downloads it on
    # LookupError for English syllable counts
    # (textstat/backend/utils/_get_cmudict.py), so a missing corpus must fail
    # fast instead of triggering a runtime download.
    """Fail fast when the local cmudict corpus is missing."""
    try:
        nltk.data.find("corpora/cmudict")
    except LookupError as exc:
        raise WritingLintError(
            "cmudict corpus not found; set NLTK_DATA to a directory containing corpora/cmudict"
        ) from exc


def load_familiar_words() -> frozenset[str]:
    """Load the New Dale-Chall word list shipped beside this package."""
    try:
        lines = _FAMILIAR_WORDS_PATH.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise WritingLintError(f"cannot read familiar words: {exc}") from exc
    return frozenset(line.strip() for line in lines if line.strip())


"""Familiar word set loaded from the shipped word list."""
_FAMILIAR = load_familiar_words()


def split_sentences(prose: str) -> list[str]:
    """Split *prose* into sentences, protecting abbreviations and decimals."""
    protected = prose
    for abbreviation in _ABBREVIATIONS:
        protected = protected.replace(abbreviation, abbreviation.replace(".", _DOT))
    protected = re.sub(r"(?<=\d)\.(?=\d)", _DOT, protected)
    parts = re.split(r"[.!?]+(?:\s+|$)", protected)
    return [part.replace(_DOT, ".") for part in parts if part.strip()]


def word_tokens(text: str) -> list[str]:
    """Return the words of *text* without trailing punctuation or quotes."""
    return [token.strip("'-") for token in _WORD_RE.findall(text)]


def syllables(word: str) -> int:
    """Count syllables with vowel groups, silent endings, and spelling overrides."""
    cleaned = word.lower().strip("'-").replace("'", "")
    if not cleaned:
        return 0
    if "-" in cleaned:
        return sum(syllables(part) for part in cleaned.split("-") if part)
    if cleaned in _SYLLABLE_OVERRIDES:
        return _SYLLABLE_OVERRIDES[cleaned]
    count = len(_VOWEL_RE.findall(cleaned))
    if cleaned.endswith("ed") and len(cleaned) > 3 and cleaned[-3] not in "td":
        count -= 1
    elif cleaned.endswith("e") and count > 1:
        keeps_e = (
            cleaned.endswith("le") and len(cleaned) > 2 and cleaned[-3] not in "aeiouy"
        )
        if not keeps_e:
            count -= 1
    return max(1, count)


def is_familiar(word: str) -> bool:
    """Whether a word is on the familiar list or an inflection of one."""
    lowered = word.lower()
    if lowered in _FAMILIAR:
        return True
    for suffix in _INFLECTIONS:
        if not lowered.endswith(suffix) or len(lowered) - len(suffix) < 2:
            continue
        stem = lowered[: -len(suffix)]
        if stem in _FAMILIAR:
            return True
        if len(stem) >= 3 and stem[-1] == stem[-2] and stem[:-1] in _FAMILIAR:
            return True
    return False


def difficult_word_count(text: str) -> int:
    """Count words a reader is not assumed to know, excluding proper nouns."""
    count = 0
    for sentence in split_sentences(text):
        words = word_tokens(sentence)
        for index, word in enumerate(words):
            if index > 0 and word[0].isupper():
                continue
            if not is_familiar(word):
                count += 1
    return count


def complex_word_count(text: str) -> int:
    """Count non-proper words with three or more syllables."""
    count = 0
    for sentence in split_sentences(text):
        words = word_tokens(sentence)
        for index, word in enumerate(words):
            if index > 0 and word[0].isupper():
                continue
            if syllables(word) >= 3:
                count += 1
    return count


def analyze_text(
    text: str, profile: str, bands_path: Path | None = None
) -> dict[str, Any]:
    # WHY: textstat 0.7.13 guards the cmudict lookup but still downloads on
    # LookupError; the corpus probe must finish before any formula can reach
    # that download path.
    """Compute readability scores and band comparisons for prose."""
    require_corpus()
    profiles = bands.load_bands(bands_path)
    direction = bands.load_directions(bands_path)
    if profile not in profiles:
        raise WritingLintError(f"unknown band profile '{profile}'")
    words = textstat.lexicon_count(text)
    sentences = textstat.sentence_count(text)
    result: dict[str, Any] = {
        "ari": None,
        "band": dict(profiles[profile]),
        "cli": None,
        "complex_words": complex_word_count(text),
        "dale_chall": None,
        "difficult_words": difficult_word_count(text),
        "flesch": None,
        "fk": None,
        "fog": None,
        "gated": words < MINIMUM_WORDS or sentences < MINIMUM_SENTENCES,
        "minimum_sentences": MINIMUM_SENTENCES,
        "minimum_words": MINIMUM_WORDS,
        "profile": profile,
        "scores_within_band": None,
        "sentences": sentences,
        "smog": None,
        "smog_minimum_sentences": SMOG_SENTENCES,
        "words": words,
    }
    if result["gated"]:
        return result
    for name, formula in SCORE_FUNCTIONS.items():
        if name == "smog" and sentences < SMOG_SENTENCES:
            continue
        result[name] = round(formula(text), 2)
    band = result["band"]

    def within(name: str) -> bool:
        """Whether one metric score satisfies its band limit."""
        value = result[name]
        # WHY: SMOG is withheld below ten sentences, so a withheld score must
        # not be compared against a numeric band limit.
        if value is None:
            return True
        limit_key = f"{name}_min" if name == "flesch" else f"{name}_max"
        return bool(
            value >= band[limit_key] if direction[name] else value <= band[limit_key]
        )

    result["scores_within_band"] = all(within(name) for name in METRICS)
    return result
