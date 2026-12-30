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
    # WHY the POSIX reading alone: a repo-relative path is spelled with ``/``, and
    # this step runs on macOS only, where ``Path`` is ``PurePosixPath``, so the
    # host reading the shared seed carries for Windows would repeat this one. An
    # absolute path is refused because the store snapshot activation used to hand
    # in is read-only.
    if PurePosixPath(relative).is_absolute():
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
        # WHY the two branches: a stale link is this step's own and comes out of
        # the way, while a real file is the user's config and nothing an apply
        # can repair, so it fails the step rather than being clobbered.
        if link.is_symlink():
            link.unlink()
        elif link.exists():
            _support.fail(
                NAME,
                f"{link} exists and is not a symlink; merge any wanted settings into "
                "the checkout file and remove it, then re-run apply",
            )
        link.symlink_to(source)
    return 0
