"""Parity between the repository and user-overlay commit-staged prompt bodies.

The prompt is maintained in both locations. Only the YAML frontmatter may
differ; the body after the frontmatter must match so the shared workflow stays
identical.
"""

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository-scope commit-staged prompt."""
_REPO_PROMPT = REPO_ROOT / ".agents/prompts/commit-staged.prompt.md"

"""The user-scope commit-staged prompt overlay."""
_USER_PROMPT = REPO_ROOT / "src/users/default/agents/prompts/commit-staged.prompt.md"


def _strip_frontmatter(text: str) -> str:
    """Return ``text`` with the leading YAML frontmatter block removed.

    The first two ``---`` lines and every line between them are dropped; a
    later ``---`` line is ordinary body text. Each kept line ends with ``\\n``
    so the returned string preserves the original line boundaries.
    """
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    marker_count = 0
    kept: list[str] = []
    for line in lines:
        if line == "---":
            marker_count += 1
            if marker_count <= 2:
                continue
        if marker_count == 1:
            continue
        kept.append(f"{line}\n")
    return "".join(kept)


def test_commit_staged_prompt_body_matches_between_repo_and_user_overlay() -> None:
    """Both prompt files exist and their post-frontmatter bodies match."""
    assert _REPO_PROMPT.is_file(), (
        f"FAIL: repo commit-staged.prompt.md not found at {_REPO_PROMPT}"
    )
    assert _USER_PROMPT.is_file(), (
        f"FAIL: user commit-staged.prompt.md not found at {_USER_PROMPT}"
    )
    repo_body = _strip_frontmatter(_REPO_PROMPT.read_text(encoding="utf-8"))
    user_body = _strip_frontmatter(_USER_PROMPT.read_text(encoding="utf-8"))
    assert repo_body == user_body, (
        "FAIL: commit-staged.prompt.md body mismatch between repo and user overlay"
    )
