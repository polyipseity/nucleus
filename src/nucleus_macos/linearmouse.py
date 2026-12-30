"""Point LinearMouse's runtime config files at the checkout file named by the step."""

from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from nucleus.core import repo
from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-linearmouse"

"""The two directories LinearMouse reads its config from."""
_CONFIG_DIRS = (
    Path(".config/linearmouse"),
    Path("Library/Application Support/linearmouse"),
)


def run(argv: Sequence[str]) -> int:
    """Link both LinearMouse config locations to the checkout file ``argv[0]`` names."""
    if len(argv) != 1:
        _support.fail(NAME, "usage: macos-configure-linearmouse <repo-relative-path>")
    relative = argv[0]
    # WHY both parsers: a repo-relative path is spelled with ``/``, and Windows
    # reads no leading ``/`` as absolute, so only the POSIX reading refuses it;
    # the host reading refuses a drive or UNC path. An absolute path is refused
    # because the store snapshot activation used to hand in is read-only.
    if PurePosixPath(relative).is_absolute() or Path(relative).is_absolute():
        _support.fail(NAME, f"source must be a repo-relative path: {relative}")
    try:
        source = repo.repository_root() / relative
    except repo.RepositoryError as cause:
        # WHY translated: an unresolvable checkout is this step's own failure, so
        # it must report one labelled line rather than escape as a traceback.
        _support.fail(NAME, str(cause))
    if not source.exists():
        _support.fail(
            NAME,
            f"source path does not exist: {source} (repo-relative path: {relative})",
        )
    for relative_directory in _CONFIG_DIRS:
        directory = _support.home() / relative_directory
        directory.mkdir(parents=True, exist_ok=True)
        link = directory / "linearmouse.json"
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(source)
    return 0
