"""The default ``update`` action: nixpkgs-gated flake bump, then SOPS rewrap.

The shell guarded nixpkgs to one move per release-age window, queried GitHub for
the newest eligible ``nixos-unstable`` commit, and pinned the flake input to it
so no other input moved. Both stages stay independently skippable, and each
child runs from an argv sequence with ``NIX_CONFIG`` and ``NIX_PATH`` set the way
``run_nix`` set them.
"""

import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process
from nucleus.core.jsonio import JSON
from nucleus_update import console, context, document, usage

"""Public API of this module."""
__all__ = ("run",)

"""The flake lock the nixpkgs guard reads its pinned commit from."""
_FLAKE_LOCK = Path("src") / "flake.lock"

"""The release-age window the nixpkgs guard and query share, in seconds."""
_NIXPKGS_RELEASE_AGE = 1209600

"""The GitHub API query for the newest eligible channel commit."""
_COMMITS_URL = (
    "https://api.github.com/repos/NixOS/nixpkgs/commits"
    "?sha=nixos-unstable&until={cutoff}&per_page=1"
)

"""The flake-input URL the update pins."""
_NIXPKGS_INPUT = "github:NixOS/nixpkgs/{revision}"

"""The fetch failures the shell reported as transient rather than generic."""
_TRANSIENT = re.compile(r"API rate limit exceeded|unable to download|HTTP error 403")

"""The encrypted user secrets the rewrap covers, relative to the checkout."""
_USER_SECRETS = Path("src") / "secrets" / "users"

"""The wallpapers the rewrap covers, by the path fragment the shell's find used."""
_WALLPAPER_FRAGMENT = "/wallpapers/encrypted/"


def run(root: Path, arguments: Sequence[str]) -> int:
    """Parse the ``update`` flags, run the selected stages, and return the status."""
    flake = True
    sops = True
    force = False
    for token in arguments:
        match token:
            case "-h" | "--help":
                usage.write_update()
                return 0
            case "--flake":
                flake = True
            case "--no-flake":
                flake = False
            case "--sops":
                sops = True
            case "--no-sops":
                sops = False
            case "--force":
                force = True
            case _:
                _usage_error(f"unsupported argument '{token}'")
                return 1
    if flake and not _update_flake_inputs(root, force=force):
        return 1
    if sops:
        _rewrap_sops(root)
    console.done()
    return 0


def _update_flake_inputs(root: Path, *, force: bool) -> bool:
    """Pin nixpkgs to the newest eligible commit and return whether the stage passed."""
    if not force and not _guard_nixpkgs_age(root):
        return False
    revision = _latest_eligible(root)
    if revision is None:
        return False
    console.notice(f"pinning nixpkgs to {revision}")
    completed = _run_nix(
        (
            "flake",
            "lock",
            "--override-input",
            "nixpkgs",
            _NIXPKGS_INPUT.format(revision=revision),
            "--flake",
            str(root / "src"),
        )
    )
    output = (completed.stdout + completed.stderr).rstrip("\n")
    if completed.ok:
        if output:
            sys.stdout.write(f"{output}\n")
        return True
    sys.stderr.write(f"{output}\n")
    if _TRANSIENT.search(output):
        console.error_line(
            "flake update failed due to transient fetch/rate-limit error"
        )
    else:
        console.error_line("flake update failed")
    return False


def _guard_nixpkgs_age(root: Path) -> bool:
    """Return whether the pinned nixpkgs commit is old enough to move again."""
    threshold = context.release_age(root, "nixpkgs", default=_NIXPKGS_RELEASE_AGE)
    age = context.now() - _pinned_timestamp(root)
    if age < threshold:
        console.error_line(
            f"nixpkgs guard: pinned commit is {age // 86400}d old, minimum is "
            f"{threshold // 86400}d. Use --force to bypass."
        )
        return False
    return True


def _pinned_timestamp(root: Path) -> int:
    """Return the pinned nixpkgs commit's ``lastModified``, or zero when unreadable."""
    try:
        lock = jsonio.read(root / _FLAKE_LOCK)
    except OSError, ValueError:
        return 0
    nodes = document.member(lock, "nodes")
    for name in ("nixpkgs_4", "nixpkgs"):
        value = document.member(
            document.member(document.member(nodes, name), "locked"), "lastModified"
        )
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        return value
    return 0


def _latest_eligible(root: Path) -> str | None:
    """Return the newest channel commit older than the release-age window."""
    threshold = context.release_age(root, "nixpkgs", default=_NIXPKGS_RELEASE_AGE)
    url = _COMMITS_URL.format(cutoff=context.cutoff_stamp(threshold))
    completed = process.run(("curl", "-s", url), check=False)
    revision = _first_revision(completed.stdout)
    if revision is None:
        console.error_line(
            "could not determine eligible nixpkgs commit (network/GitHub API failure)"
        )
    return revision


def _first_revision(text: str) -> str | None:
    """Return the ``sha`` of the first commit in the API response, or ``None``."""
    try:
        payload = jsonio.loads(text, source="GitHub commits response")
    except ValueError:
        return None
    if not isinstance(payload, list) or not payload:
        return None
    commits = cast("Sequence[JSON]", payload)
    commit = document.as_object(commits[0])
    sha = document.member(commit, "sha")
    if not isinstance(sha, str) or not sha:
        return None
    return sha


def _run_nix(arguments: Sequence[str]) -> process.Completed:
    """Run ``nix`` with the configuration and ``<nixpkgs>`` the shell supplied."""
    environment = context.environment(
        NIX_CONFIG=context.merge_nix_config(),
        NIX_PATH=f"nixpkgs={context.nixpkgs_pin()}",
    )
    return process.run(
        ("nix", "--option", "warn-dirty", "false", *arguments),
        env=environment,
        check=False,
    )


def _rewrap_sops(root: Path) -> None:
    """Re-encrypt every SOPS-managed asset with the declared recipients."""
    config = root / ".sops.yaml"
    for path in _encrypted_files(root):
        _sops(config, path)


def _encrypted_files(root: Path) -> tuple[Path, ...]:
    """Return the user secrets and overlay wallpapers the rewrap covers."""
    secrets = sorted((root / _USER_SECRETS).glob("*.yml"))
    users = root / "src" / "users"
    wallpapers = sorted(
        path
        for path in users.rglob("*.sops")
        if _WALLPAPER_FRAGMENT in path.as_posix()
        and path.parent.name == "encrypted"
        and path.parent.parent.name == "wallpapers"
    )
    return tuple(path for path in (*secrets, *wallpapers) if path.is_file())


def _sops(config: Path, path: Path) -> None:
    """Rewrap ``path`` in place, passing the child's status through on failure."""
    completed = process.run(
        ("sops", "--config", str(config), "updatekeys", "--yes", str(path)),
        check=False,
    )
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    if not completed.ok:
        raise console.UpdateError(
            f"sops updatekeys failed for {path}",
            completed.returncode,
            reported=True,
        )


def _usage_error(message: str) -> None:
    """Write one error line and repeat the usage on stderr, as the shell did."""
    console.error_line(message)
    usage.write_update(stderr=True)
