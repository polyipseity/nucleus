"""Dead filename and path references must not survive a repository rename.

WHY a tracked-file text scan: a rename can leave citations pointing at a path
that no longer exists, and nothing else reports the dangling name. ``git grep``
reads tracked files only, so untracked scratch and ``.git`` never contribute.
The guard is the filename and the ``env-catalog.<extension>`` path pattern, not
the concept: ``env-catalog`` remains valid prose and only dead paths are
forbidden.
"""

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The dead filename no tracked file may cite."""
_DEAD_FILENAME = "env-catalog.nix"

"""The regex matching the dead env-catalog path with a file extension."""
_DEAD_PATH_PATTERN = r"env-catalog\.[A-Za-z0-9]+"

"""The current source of truth cited by the live scan probe."""
_SSOT = "src/nucleus/config/env-secrets.nix"

"""The live filename probe used to prove the path scan machinery works."""
_LIVE_PATH_PROBE = r"env-secrets\.json"

"""This test module's path, the only file allowed to name the dead references."""
_SELF = "tests/scripts/test_dead_reference.py"


def _git_grep(*arguments: str) -> str:
    """Run ``git grep`` in the checkout and return stdout, allowing no matches."""
    git = require_tool("git")
    completed = capture((git, "-C", str(REPO_ROOT), "grep", *arguments), cwd=REPO_ROOT)
    if completed.returncode not in (0, 1):
        raise AssertionError(
            f"git grep failed with status {completed.returncode}: "
            f"{completed.stderr.strip()}"
        )
    return "" if completed.returncode == 1 else completed.stdout


def test_cited_source_of_truth_exists() -> None:
    """The source of truth the live scan cites is a real file."""
    assert (REPO_ROOT / _SSOT).is_file(), (
        f"the cited source of truth exists ({_SSOT}): no such file: {_SSOT}"
    )


def test_cited_source_of_truth_is_tracked() -> None:
    """The source of truth the live scan cites is tracked by git."""
    git = require_tool("git")
    completed = capture(
        (git, "-C", str(REPO_ROOT), "ls-files", "--error-unmatch", "--", _SSOT),
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, (
        f"the cited source of truth is tracked: untracked: {_SSOT} "
        f"(status {completed.returncode})"
    )


def test_no_tracked_file_cites_the_dead_filename() -> None:
    """No tracked file cites the dead filename."""
    probe = _git_grep("-c", "--", _SSOT, "--", ".")
    probe_count = len(probe.splitlines())
    assert probe_count > 0, (
        f"citation scan sees tracked files ({_SSOT} cited in {probe_count} files): "
        f"git grep found no file citing {_SSOT}; the scan cannot be trusted"
    )
    hits = _git_grep(
        "-n",
        "--",
        _DEAD_FILENAME,
        "--",
        ".",
        f":(exclude){_SELF}",
    ).splitlines()
    assert not hits, (
        f"no tracked file cites the dead filename {_DEAD_FILENAME}: "
        f"{len(hits)} surviving, first: {hits[0]}"
    )


def test_no_dead_env_catalog_path_survives() -> None:
    """No tracked file names the dead env-catalog path with a file extension."""
    probe = _git_grep("-cE", "--", _LIVE_PATH_PROBE, "--", ".")
    probe_count = len(probe.splitlines())
    assert probe_count > 0, (
        "dead env-catalog path scan machinery works "
        f"(env-secrets.json cited in {probe_count} files): "
        "git grep -E found no env-secrets.json path; the scan cannot be trusted"
    )
    hits = _git_grep(
        "-nE",
        "--",
        _DEAD_PATH_PATTERN,
        "--",
        ".",
        f":(exclude){_SELF}",
    ).splitlines()
    assert not hits, (
        "no dead env-catalog path survives anywhere in the tree: "
        f"{len(hits)} found, first: {hits[0]}"
    )
