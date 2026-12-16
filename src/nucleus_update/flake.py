"""The default ``update`` action: nixpkgs-gated flake bump, then SOPS rewrap.

The shell guarded nixpkgs to one move per release-age window, queried GitHub for
the newest eligible ``nixos-unstable`` commit, and pinned the flake input to it
so no other input moved. The child writes the whole lock to a temporary path
because ``--override-input`` implies ``--no-write-lock-file``; the pin is
checked, reported, and only then installed atomically. Both stages stay
independently skippable, and each child runs from an argv sequence with
``NIX_CONFIG`` and ``NIX_PATH`` set the way ``run_nix`` set them.
"""

import re
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, process, stream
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

"""The root flake input the update pins."""
_INPUT = "nixpkgs"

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
    lock_path = root / _FLAKE_LOCK
    before = _read_lock(lock_path)
    if not force and not _guard_nixpkgs_age(root, before):
        return False
    revision = _latest_eligible(root)
    if revision is None:
        return False
    console.notice(f"pinning nixpkgs to {revision}")
    with tempfile.TemporaryDirectory(prefix="nucleus-update-") as directory:
        produced = Path(directory) / "flake.lock"
        # WHY the output file: --override-input implies --no-write-lock-file, so
        # the child must be told where to write; a temporary path keeps the
        # checked-in lock untouched until the pin has been verified.
        completed = _run_nix(
            (
                "flake",
                "lock",
                "--override-input",
                _INPUT,
                _NIXPKGS_INPUT.format(revision=revision),
                "--output-lock-file",
                str(produced),
                str(root / "src"),
            )
        )
        output = (completed.stdout + completed.stderr).rstrip("\n")
        if not completed.ok:
            stream.forward_text(sys.stderr, f"{output}\n")
            if _TRANSIENT.search(output):
                console.error_line(
                    "flake update failed due to transient fetch/rate-limit error"
                )
            else:
                console.error_line("flake update failed")
            return False
        if output:
            stream.forward_text(sys.stdout, f"{output}\n")
        if not produced.is_file():
            console.error_line("nix flake lock exited 0 but wrote no lock file")
            return False
        return _install_pin(lock_path, produced, before, revision)


def _install_pin(
    lock_path: Path, produced: Path, before: document.Object, revision: str
) -> bool:
    """Verify the produced lock pins nixpkgs, report the move, and install it.

    A child that exits 0 without honouring the override leaves the checked-in
    lock untouched, so the run fails instead of reporting work it did not do.
    """
    after = _read_lock(produced)
    pinned = _revision(after, _INPUT)
    if pinned != revision:
        console.error_line(
            "nix flake lock exited 0 but pinned "
            f"nixpkgs to {pinned or 'nothing'}, not {revision}"
        )
        return False
    previous = _revision(before, _INPUT)
    if previous == revision:
        console.say(f"nixpkgs already pinned to {revision}")
    else:
        console.say(f"nixpkgs {previous or 'unpinned'} -> {revision}")
    fs.write_text_atomic(lock_path, fs.read_text(produced))
    return True


def _guard_nixpkgs_age(root: Path, lock: document.Object) -> bool:
    """Return whether the pinned nixpkgs commit is old enough to move again."""
    threshold = context.release_age(root, "nixpkgs", default=_NIXPKGS_RELEASE_AGE)
    age = context.now() - _pinned_timestamp(root / _FLAKE_LOCK, lock)
    if age < threshold:
        console.error_line(
            f"nixpkgs guard: pinned commit is {age // 86400}d old, minimum is "
            f"{threshold // 86400}d. Use --force to bypass."
        )
        return False
    return True


def _read_lock(path: Path) -> document.Object:
    """Read a flake lock, naming the file and the problem when it cannot be read."""
    # WHY: the release-age guard must fail closed. A lock it cannot read or
    # parse stops the run; an epoch fallback would pass every age check.
    try:
        text = fs.read_text(path)
    except OSError as error:
        raise console.UpdateError(f"cannot read {path}: {error}") from error
    try:
        parsed = jsonio.loads(text, source=f"flake lock {path}")
    except ValueError as error:
        raise console.UpdateError(str(error)) from error
    lock = document.as_object(parsed)
    if lock is None:
        raise console.UpdateError(f"flake lock {path}: not a JSON object")
    return lock


def _locked_input(path: Path, lock: document.Object, name: str) -> document.Object:
    """Return the ``locked`` attributes of the root input named ``name``."""
    inputs = document.deep(lock, "nodes", "root", "inputs")
    node_id = document.member(inputs, name)
    if not isinstance(node_id, str):
        raise console.UpdateError(f"flake lock {path}: no root input '{name}'")
    locked = document.deep(lock, "nodes", node_id, "locked")
    if locked is None:
        raise console.UpdateError(f"flake lock {path}: input '{name}' is not locked")
    return locked


def _revision(lock: document.Object, name: str) -> str | None:
    """Return the revision the root input ``name`` pins, or ``None``."""
    inputs = document.deep(lock, "nodes", "root", "inputs")
    node_id = document.member(inputs, name)
    if not isinstance(node_id, str):
        return None
    revision = document.member(document.deep(lock, "nodes", node_id, "locked"), "rev")
    return revision if isinstance(revision, str) else None


def _pinned_timestamp(path: Path, lock: document.Object) -> int:
    """Return the pinned nixpkgs commit's ``lastModified``."""
    value = document.member(_locked_input(path, lock, _INPUT), "lastModified")
    if isinstance(value, bool) or not isinstance(value, int):
        # WHY: the same guard has no fallback timestamp. Without
        # ``lastModified`` the run must stop instead of reading as very old.
        raise console.UpdateError(
            f"flake lock {path}: nixpkgs has no integer 'lastModified'"
        )
    return value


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
    sops = process.executable("sops")
    if not context.available(sops):
        raise console.UpdateError(
            f"{sops} is required for the update secret rewrap step"
        )
    config = root / ".sops.yaml"
    for path in _encrypted_files(root):
        _sops(sops, config, path)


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


def _sops(sops: str, config: Path, path: Path) -> None:
    """Rewrap ``path`` in place, passing the child's status through on failure."""
    completed = process.run(
        (sops, "--config", str(config), "updatekeys", "--yes", str(path)),
        check=False,
    )
    stream.forward_text(sys.stdout, completed.stdout)
    stream.forward_text(sys.stderr, completed.stderr)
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
