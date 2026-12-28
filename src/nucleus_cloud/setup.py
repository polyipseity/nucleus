"""``cloud setup``: rclone remotes, credentials, display names, and a re-apply.

Setup walks three remotes, recreates any whose root listing failed, keeps the
managed config passphrase in ``RCLONE_CONFIG_PASS`` while it touches the rclone
config, and hands the mounts back to the platform manager. The registry queries
live in :mod:`nucleus_cloud.registry`.
"""

import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from nucleus.core import cli as core_cli
from nucleus.core import jsonio, process, stream, sudo
from nucleus_cloud import console, context, registry

"""Public API of this module."""
__all__ = ("run",)

"""The label every cloud line carries."""
_LABEL = "cloud"

"""The remotes ``setup`` guarantees every MacBook and NixOS checkout carries."""
_REQUIRED: tuple[str, ...] = ("GoogleDrive", "iCloud", "OneDrive")

"""The rclone provider type each registry remote name maps to.

A name outside this table is reported and left for a manual ``rclone config``.
"""
_PROVIDER_TYPES: Mapping[str, str] = MappingProxyType(
    {
        "GoogleDrive": "drive",
        "iCloud": "iclouddrive",
        "OneDrive": "onedrive",
    }
)


def run(parsed: core_cli.Parsed) -> int:
    """Run ``cloud setup`` and return its exit code."""
    apply_after = core_cli.flag(parsed, "apply")
    if shutil.which("rclone") is None:
        console.error(
            "rclone not found on PATH. Run apply/bootstrap first, then retry."
        )
    root = context.repository_root()
    document = _users_document(root)
    environment: Mapping[str, str] | None = None

    missing = _missing_remotes(
        _REQUIRED,
        "failed to read rclone remotes. Run 'rclone config' manually and retry.",
        None,
    )
    if missing:
        environment = context.rclone_environment()
        console.say(f"missing rclone remotes: {' '.join(missing)}")
        console.say("creating and authenticating each missing remote...")
        for remote in missing:
            provider = _PROVIDER_TYPES.get(remote, "")
            if not provider:
                console.warn(
                    f"unknown remote '{remote}'; add it manually with 'rclone config'."
                )
                continue
            console.say(f"setting up remote '{remote}' (provider: {provider})...")
            _create(remote, provider, document, environment)
        missing = _missing_remotes(
            _REQUIRED, "failed to re-read rclone remotes after setup.", environment
        )
    if missing:
        console.error(f"required remotes are still missing: {' '.join(missing)}")
    console.say("required remotes are configured.")

    stale = _validate(_REQUIRED, environment)
    if stale:
        environment = context.rclone_environment()
        for remote in stale:
            console.say(f"deleting and recreating remote '{remote}'...")
            if not _rclone(("config", "delete", remote), environment).ok:
                console.warn(f"could not delete '{remote}' config entry; continuing.")
            provider = _PROVIDER_TYPES[remote]
            _create(remote, provider, document, environment)
        console.say("re-validating credentials after recreation...")
        failed = False
        for remote in stale:
            if _rclone(("lsd", f"{remote}:"), environment).ok:
                console.say(f"✓ {remote} credentials valid")
            else:
                console.warn(f"✗ {remote} credentials still invalid after recreation")
                failed = True
        if failed:
            console.error(
                "credential validation failed after recreation; "
                "recheck in 'rclone config'."
            )
    console.say("all credentials valid.")

    if (
        "GoogleDrive:" in _listed_remotes(environment)
        and _config_value("GoogleDrive", "acknowledge_abuse", environment, "false")
        != "true"
    ):
        if _rclone(
            ("config", "update", "GoogleDrive", "acknowledge_abuse", "true"),
            environment,
        ).ok:
            console.say("enabled acknowledge_abuse on GoogleDrive")
        else:
            console.warn("failed to enable acknowledge_abuse on GoogleDrive")

    if document:
        _sync_descriptions(document, environment)
        _restart_services(document)

    if apply_after:
        return _apply(root)
    console.say("setup complete")
    return 0


def _users_document(root: Path) -> Mapping[str, jsonio.JSON]:
    """Return the user registry, or an empty one when the checkout declares no users."""
    if not (root / "src" / "users").is_dir():
        return dict[str, jsonio.JSON]()
    return registry.load(root)


def _rclone(
    arguments: Sequence[str],
    environment: Mapping[str, str] | None,
    *,
    hidden: stream.HiddenReason | None = None,
) -> process.Completed:
    """Run ``rclone`` and capture its result, forwarding the managed passphrase."""
    try:
        return stream.run(
            ("rclone", *arguments),
            display=stream.Display.HIDDEN
            if hidden is not None
            else stream.Display.LIVE,
            label=_LABEL,
            reason=hidden,
            env=environment,
            check=False,
        )
    except OSError as error:
        raise console.CloudError(f"cannot run rclone: {error}") from error


def _listed_remotes(environment: Mapping[str, str] | None) -> tuple[str, ...]:
    """Return the configured remote names, or nothing when the listing fails."""
    completed = _rclone(("listremotes",), environment)
    if not completed.ok:
        return ()
    return tuple(completed.stdout.splitlines())


def _missing_remotes(
    required: Sequence[str], failure: str, environment: Mapping[str, str] | None
) -> tuple[str, ...]:
    """Return the remotes ``required`` names that rclone does not list."""
    completed = _rclone(("listremotes",), environment)
    if not completed.ok:
        raise console.CloudError(failure)
    listed = set(completed.stdout.splitlines())
    return tuple(remote for remote in required if f"{remote}:" not in listed)


def _create(
    remote: str,
    provider: str,
    document: Mapping[str, jsonio.JSON],
    environment: Mapping[str, str] | None,
) -> None:
    """Create ``remote`` with the provider options the registry asks for.

    A creation that fails aborts the run.
    """
    options = _create_options(provider, remote, document)
    completed = _rclone(("config", "create", remote, provider, *options), environment)
    if not completed.ok:
        raise console.CloudError(
            f"rclone config create {remote} exited with status {completed.returncode}"
        )


def _create_options(
    provider: str, remote: str, document: Mapping[str, jsonio.JSON]
) -> tuple[str, ...]:
    """Return the extra ``rclone config create`` arguments for ``provider``."""
    if provider == "drive":
        return ("acknowledge_abuse", "true")
    if provider == "iclouddrive":
        return ("service", registry.icloud_service(document, remote), "--all")
    return ()


def _validate(
    required: Sequence[str], environment: Mapping[str, str] | None
) -> tuple[str, ...]:
    """Report each remote's root listing and return the stale ones."""
    console.say("validating remote credentials with root-only listings...")
    stale: list[str] = []
    for remote in required:
        if _rclone(("lsd", f"{remote}:"), environment).ok:
            console.say(f"✓ {remote} credentials valid")
        else:
            console.warn(
                f"✗ {remote} credentials stale or unreachable; will recreate..."
            )
            stale.append(remote)
    return tuple(stale)


def _config_dump(
    environment: Mapping[str, str] | None,
) -> Mapping[str, jsonio.JSON] | None:
    """Return the parsed ``rclone config dump``, or none when it cannot be read."""
    completed = _rclone(
        ("config", "dump"), environment, hidden=stream.HiddenReason.SECRET
    )
    if not completed.ok:
        return None
    try:
        return context.object_of(
            jsonio.loads(completed.stdout, source="rclone config dump")
        )
    except ValueError:
        return None


def _config_value(
    remote: str,
    field: str,
    environment: Mapping[str, str] | None,
    missing: str,
) -> str:
    """Return one dumped config value.

    Both a missing entry and a false one read as ``missing``, so the caller
    passes ``"false"`` when a false flag should read false and ``""`` for an
    empty default.
    """
    dump = _config_dump(environment)
    if dump is None:
        return ""
    entry = context.object_of(dump.get(remote))
    if entry is None:
        return missing
    raw = entry.get(field)
    if raw is None or raw is False:
        return missing
    if raw is True:
        return "true"
    return str(raw)


def _sync_descriptions(
    document: Mapping[str, jsonio.JSON], environment: Mapping[str, str] | None
) -> None:
    """Copy each registry display name into its remote's rclone description."""
    console.say("syncing display names from user registry to rclone config...")
    listed = set(_listed_remotes(environment))
    for remote, display_name in registry.display_names(document):
        if f"{remote}:" not in listed:
            continue
        if _config_value(remote, "description", environment, "") == display_name:
            continue
        if _rclone(
            ("config", "update", remote, "description", display_name), environment
        ).ok:
            console.say(f"updated {remote} description to '{display_name}'")
        else:
            console.warn(
                f"failed to update {remote} description; continuing with mount restart."
            )


def _restart_services(document: Mapping[str, jsonio.JSON]) -> None:
    """Restart each managed mount service the registry declares."""
    rows = registry.enabled_mount_rows(document)
    if not rows:
        return
    match sys.platform:
        case "darwin":
            _restart_launchd(rows)
        case "linux":
            _restart_systemd(rows)
        case _:
            return


def _restart_launchd(rows: Sequence[tuple[str, str]]) -> None:
    """Kickstart each managed mount job in the session that carries it."""
    uid = context.uid()
    console.say("restarting managed macOS cloud mount services...")
    for mount_id, remote in rows:
        # WHY skip iCloud: its restart can block for an extended period while
        # Apple auth and session state reconcile, so cloud setup stays
        # responsive and nucleus apply remains the way to restart that mount.
        if remote == "iCloud":
            console.say(
                f"skipping launchctl restart for iCloud mount ({mount_id}); "
                "restart via nucleus apply if needed."
            )
            continue
        label = f"local.cloud-mount.{mount_id}"
        target = _launchctl_target(_launchd_domain(label, uid), uid, label)
        if not stream.run(
            ("launchctl", "print", target),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        ).ok:
            console.warn(
                f"mount service {label} ({remote}) is not loaded; "
                "run nucleus apply to create/load it."
            )
        elif stream.run(
            ("launchctl", "kickstart", "-k", target),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        ).ok:
            console.say(f"restarted {label} ({remote})")
        else:
            console.warn(
                f"failed to restart {label} ({remote}); "
                "run nucleus apply if mount content remains stale."
            )


def _restart_systemd(rows: Sequence[tuple[str, str]]) -> None:
    """Restart each managed mount unit that is installed or already running."""
    if shutil.which("systemctl") is None:
        console.warn(
            "systemctl not found; cannot restart user cloud mount services on Linux."
        )
        return
    console.say("restarting managed Linux cloud mount services...")
    for mount_id, remote in rows:
        service = f"cloud-mount-{mount_id}.service"
        active = stream.run(
            ("systemctl", "--user", "is-active", "--quiet", service),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        ).ok
        enabled = stream.run(
            ("systemctl", "--user", "is-enabled", "--quiet", service),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        ).ok
        if not active and not enabled:
            console.warn(
                f"mount service {service} ({remote}) is not installed/enabled; "
                "run nucleus apply to create/load it."
            )
        elif stream.run(
            ("systemctl", "--user", "restart", service),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=sudo.with_noninteractive_env({}),
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        ).ok:
            console.say(f"restarted {service} ({remote})")
        else:
            console.warn(
                f"failed to restart {service} ({remote}); "
                "run nucleus apply if mount content remains stale."
            )


def _launchd_domain(label: str, uid: int) -> str:
    """Return the launchd domain that carries ``label``."""
    if stream.run(
        ("launchctl", "print", f"gui/{uid}/{label}"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=sudo.with_noninteractive_env({}),
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    ).ok:
        return "gui"
    if stream.run(
        ("launchctl", "print", f"user/{uid}/{label}"),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=sudo.with_noninteractive_env({}),
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    ).ok:
        return "user"
    # WHY gui: most user agents belong there, and the caller reports the job as
    # not loaded when it is in neither domain.
    return "gui"


def _launchctl_target(domain: str, uid: int, label: str) -> str:
    """Return the launchctl service target in its target syntax."""
    match domain:
        case "system":
            return f"system/{label}"
        case "gui" | "user":
            return f"{domain}/{uid}/{label}"
        case other:
            return f"{other}/{uid}/{label}"


def _apply(root: Path) -> int:
    """Run ``nucleus apply`` from the checkout and return its exit status."""
    console.say("running nucleus apply to converge cloud mount services...")
    try:
        completed = stream.run(
            (
                "nix",
                "--option",
                "warn-dirty",
                "false",
                "run",
                f"{root}/src#nucleus",
                "--",
                "apply",
            ),
            display=stream.Display.LIVE,
            label=_LABEL,
            env=dict(os.environ),
            # WHY inherited console: the nested apply passes the operator's
            # terminal through so interactive sudo prompts keep their tty.
            stdio=stream.Stdio.INHERIT,
            check=False,
        )
    except OSError as error:
        raise console.CloudError(f"cannot run nix: {error}") from error
    if not completed.ok:
        return completed.returncode
    console.say("setup complete")
    return 0
