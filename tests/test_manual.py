"""Concision, human-action shape, and output-free checks for every host manual."""

import re
from pathlib import Path

from nucleus_apply import post_apply

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root these tests resolve manual paths under."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""The host manuals every apply must expose, keyed by host name."""
_EXPECTED_HOSTS = frozenset({"MacBook", "NixOS", "Windows"})

"""The most lines a host manual may occupy."""
_MAX_LINES = 40

"""The most UTF-8 bytes a host manual may occupy."""
_MAX_BYTES = 3_000

"""The operator-action and permission categories a manual heading may name."""
_HEADINGS = frozenset(
    {
        "Audio",
        "Host settings",
        "Installation",
        "Mounts",
        "Permissions",
        "Recovery",
        "Remote access",
        "Sign-in",
        "Virtualization",
    }
)

"""The imperative verbs a one-sentence manual bullet may open with."""
_IMPERATIVE_VERBS = frozenset(
    {
        "Add",
        "Allow",
        "Approve",
        "Check",
        "Choose",
        "Clear",
        "Clone",
        "Command-drag",
        "Copy",
        "Create",
        "Do",
        "Drive",
        "Enable",
        "Finish",
        "Give",
        "Grant",
        "Install",
        "Launch",
        "Leave",
        "Log",
        "Move",
        "Never",
        "Open",
        "Partition",
        "Reboot",
        "Re-run",
        "Run",
        "Seal",
        "Select",
        "Set",
        "Sign",
        "Start",
        "Stop",
        "Turn",
        "Unmount",
        "Upgrade",
        "Use",
    }
)

"""A numbered manual bullet and its sentence body."""
_NUMBERED = re.compile(r"^\d+\. (.+)$")

"""A heading and its text."""
_HEADING = re.compile(r"^## (.+)$")

"""Prose that describes what automation does instead of a human action."""
_AUTOMATION = re.compile(
    r"\b(apply|nucleus)\b[^.,\n]*\b("
    r"converges?|converged|installs?|enables?|(?<!-)runs?|rewrites?|writes?|links?|"
    r"creates?|provisions?|supervises?|manages?|automates?|automatically|"
    r"forces?|handles?|configures?)\b",
    re.IGNORECASE,
)

"""Words that state automation instead of an operator action."""
_AUTOMATION_WORDS = (
    "converge",
    "automate",
    "automatically",
    "declarative",
    "declared",
    "managed by",
    "seeded",
    "provisioned",
)

"""Markers of pasted command output, transcripts, or rationale blocks."""
_OUTPUT_MARKERS = ("```", "stdout", "stderr", "WHY:", "Traceback", "warning:", "error:")


def _manual_bytes(relative: Path) -> bytes:
    """Return the raw bytes of one repository-relative host manual."""
    return (_REPO_ROOT / relative).read_bytes()


def _manual_text(relative: Path) -> str:
    """Return the decoded text of one repository-relative host manual."""
    return _manual_bytes(relative).decode(encoding="utf-8")


def test_every_host_manual_is_registered_and_non_empty() -> None:
    """Each host maps to one existing, non-empty MANUAL file."""
    manuals = post_apply._MANUAL_PATHS
    assert set(manuals) == _EXPECTED_HOSTS
    for host, relative in sorted(manuals.items()):
        path = _REPO_ROOT / relative
        assert path.is_file(), f"{host}: missing manual at {relative.as_posix()}"
        assert _manual_bytes(relative).strip(), f"{host}: empty manual at {relative}"


def test_every_host_manual_stays_within_line_and_byte_budgets() -> None:
    """Each manual is a short list, under 40 lines and 3,000 UTF-8 bytes."""
    for host, relative in sorted(post_apply._MANUAL_PATHS.items()):
        data = _manual_bytes(relative)
        lines = data.decode(encoding="utf-8").splitlines()
        assert len(lines) <= _MAX_LINES, (
            f"{host}: manual has {len(lines)} lines, limit {_MAX_LINES}"
        )
        assert len(data) <= _MAX_BYTES, (
            f"{host}: manual has {len(data)} bytes, limit {_MAX_BYTES}"
        )


def test_every_manual_heading_and_bullet_is_a_human_action_or_permission() -> None:
    """Headings name operator categories and bullets are one imperative sentence."""
    for host, relative in sorted(post_apply._MANUAL_PATHS.items()):
        lines = _manual_text(relative).splitlines()
        nonblank = [line for line in lines if line.strip()]
        assert nonblank and nonblank[0].startswith("# "), (
            f"{host}: manual must open with a title"
        )
        bullets = 0
        for line in nonblank[1:]:
            heading = _HEADING.match(line)
            if heading is not None:
                assert heading.group(1) in _HEADINGS, (
                    f"{host}: heading {heading.group(1)!r} does not name an "
                    "operator action or permission"
                )
                continue
            bullet = _NUMBERED.match(line)
            assert bullet is not None, f"{host}: non-action line {line!r}"
            body = bullet.group(1)
            bullets += 1
            verb = body.split(" ", 1)[0].rstrip(",")
            assert verb in _IMPERATIVE_VERBS, (
                f"{host}: bullet does not open with an operator action: {body!r}"
            )
            assert body.endswith("."), f"{host}: bullet is not a sentence: {body!r}"
            assert ". " not in body, (
                f"{host}: bullet has more than one sentence: {body!r}"
            )
            for forbidden in (";", "(", ")"):
                assert forbidden not in body, (
                    f"{host}: bullet contains {forbidden!r}: {body!r}"
                )
        assert bullets > 0, f"{host}: manual lists no human action"


def test_every_manual_omits_automation_prose_and_command_output() -> None:
    """No manual carries transcripts, command output, or automation explanations."""
    for host, relative in sorted(post_apply._MANUAL_PATHS.items()):
        text = _manual_text(relative)
        for marker in _OUTPUT_MARKERS:
            assert marker.lower() not in text.lower(), (
                f"{host}: manual carries output marker {marker!r}"
            )
        for word in _AUTOMATION_WORDS:
            assert word not in text.lower(), (
                f"{host}: manual states automation word {word!r}"
            )
        match = _AUTOMATION.search(text)
        assert match is None, f"{host}: manual states automation {match.group(0)!r}"
