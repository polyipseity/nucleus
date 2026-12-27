"""The Hermes profile on Windows: its skill trees, ``.env``, and autostart.

``Sync-HermesConfig.ps1`` pointed ``HERMES_HOME`` at a managed ``~/.hermes``, linked
the CLI and gateway configs and the ``harness-bridge`` plugin, converged both skill
trees from one registry, rendered the two ``.env`` files from the user SOPS
secrets, and carried the gateway through an ``HKCU`` Run value rather than an SCM
service.

The skill convergence is the part with real reasoning, so it is pure here: the
registry owns the links, the blacklist prunes upstream-seeded copies with OR
semantics over name and category, and every removal is recorded in
``.curator_suppressed`` so Hermes does not seed it back.
"""

import re
import shutil
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeVar, cast

from nucleus.core import jsonio, output, process, stream, user_overlay
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import config_deploy, small

"""Public API of this module."""
__all__ = (
    "HermesError",
    "Secret",
    "Skill",
    "blacklisted",
    "converge",
    "env_text",
    "registry",
    "secrets",
    "suppress",
)

"""The command every reported line carries."""
_LABEL = "hermes-config"

"""The registry the skill links and the blacklist come from."""
_REGISTRY = Path("src", "nucleus_utils", "configs", "hermes-skills.json")

"""The overlay file holding the CLI config, which Hermes reads as ``config.yaml``."""
_CLI_CONFIG = Path("config.yml")

"""The overlay file holding the gateway profile config."""
_GATEWAY_CONFIG = Path("profiles", "gateway", "config.yml")

"""The plugin this step links into the profile."""
_PLUGIN = Path("plugins", "harness-bridge")

"""The plugin's overlay source, relative to the hermes config directory."""
_PLUGIN_SOURCE = "plugins/harness-bridge"

"""The marker whose presence opts a profile out of bundled-skill seeding."""
_NO_BUNDLED = ".no-bundled-skills"

"""The file recording removed skills so Hermes does not seed them again."""
_SUPPRESSED = ".curator_suppressed"

"""The Run value that carries the gateway at logon."""
_RUN_VALUE = "nucleus-hermes-gateway"

"""The gateway command line the Run value carries."""
_RUN_COMMAND = "hermes --profile gateway gateway run --replace"

"""The marker a skill directory carries to be recognised as a skill."""
_SKILL = "SKILL.md"

"""A ``Status:`` line in ``hermes plugins show`` output."""
_ENABLED = re.compile(r"Status:\s*enabled")


class HermesError(RuntimeError):
    """A required input is missing or a managed path holds something else."""


@dataclass(frozen=True, slots=True)
class Skill:
    """One registry link: a managed skill and where its source lives."""

    name: str
    """The directory name the link takes in each skills tree."""

    source: str
    """The source, relative to the repository root."""


@dataclass(frozen=True, slots=True)
class Secret:
    """One secret the ``.env`` files carry."""

    name: str
    """The name in the SOPS document."""

    env_var: str
    """The variable the ``.env`` line declares."""


def registry(
    document: Mapping[str, JSON],
) -> tuple[tuple[Skill, ...], frozenset[str], frozenset[str]]:
    """Return the links, blacklisted names, and blacklisted categories.

    Raises:
        HermesError: When the document omits ``links`` or ``blacklist``, since a
            partial registry would silently unmanage every skill.
    """
    links = document.get("links")
    blacklist = document.get("blacklist")
    if not isinstance(links, list):
        raise HermesError("the skill registry declares no links")
    if not isinstance(blacklist, Mapping):
        raise HermesError("the skill registry declares no blacklist")
    declared = cast("Mapping[str, JSON]", blacklist)
    return (
        tuple(
            _skill(cast("Mapping[str, JSON]", row))
            for row in cast("list[JSON]", links)
            if isinstance(row, Mapping)
        ),
        _names(declared, "names"),
        _names(declared, "categories"),
    )


def _skill(row: Mapping[str, JSON]) -> Skill:
    """Return one registry link.

    Raises:
        HermesError: When the entry omits its name or its source.
    """
    return Skill(name=str(_member(row, "name")), source=str(_member(row, "source")))


def _names(blacklist: Mapping[str, JSON], key: str) -> frozenset[str]:
    """Return one blacklist list as a set.

    Raises:
        HermesError: When the key is absent or not a list.
    """
    declared = blacklist.get(key)
    if not isinstance(declared, list):
        raise HermesError(f"the skill blacklist declares no {key}")
    return frozenset(str(item) for item in cast("list[JSON]", declared))


def _member(row: Mapping[str, JSON], key: str) -> JSON:
    """Return ``row[key]``.

    Raises:
        HermesError: When the key is absent, because a link without it is unusable.
    """
    if key not in row:
        raise HermesError(f"a registry entry declares no {key}")
    return row[key]


def blacklisted(
    name: str, category: str, *, names: frozenset[str], categories: frozenset[str]
) -> bool:
    """Answer whether ``name`` or ``category`` is blacklisted, with OR semantics."""
    return name in names or bool(category) and category in categories


def suppress(names: Iterable[str], *, existing: Sequence[str] = ()) -> tuple[str, ...]:
    """Return the suppression list with ``names`` added, sorted case-sensitively.

    Differently cased names stay distinct, matching the POSIX ``sort -u``.
    """
    kept = {line for line in existing if line and not line.startswith("#")}
    kept.update(names)
    return tuple(sorted(kept))


def secrets(document: Mapping[str, JSON]) -> tuple[Secret, ...]:
    """Return the user-scoped secrets the ``.env`` files carry.

    Only the ``hermes-agent`` consumer with a ``user`` SOPS source belongs here;
    system secrets stay with litellm.

    Raises:
        HermesError: When the catalog declares no ``secrets`` array.
    """
    declared = document.get("secrets")
    if not isinstance(declared, list):
        raise HermesError("the env-secrets catalog declares no secrets")
    found: list[Secret] = []
    for row in cast("list[JSON]", declared):
        if not isinstance(row, Mapping):
            continue
        entry = cast("Mapping[str, JSON]", row)
        consumers = entry.get("consumers")
        if not isinstance(consumers, list) or "hermes-agent" not in consumers:
            continue
        if entry.get("sopsSource") != "user":
            continue
        found.append(
            Secret(
                name=str(_member(entry, "name")), env_var=str(_member(entry, "envVar"))
            )
        )
    return tuple(found)


def env_text(declared: Sequence[Secret], values: Mapping[str, str]) -> str:
    """Return the dotenv document for ``declared``.

    Raises:
        HermesError: When a declared secret has no decrypted value, because writing
            an empty variable would silently break the gateway.
    """
    lines: list[str] = []
    for secret in declared:
        if secret.name not in values:
            raise HermesError(f"SOPS user secrets are missing {secret.name}")
        lines.append(f"{secret.env_var}={values[secret.name]}")
    return "\n".join(lines)


def converge(
    home: Path,
    repo_root: Path,
    user: str,
    *,
    enabled: bool,
    allow_builtin_skills: bool = True,
    effects: _Effects | None = None,
    decrypt: Callable[[Path, str], Mapping[str, str]] | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge one user's Hermes profile.

    ``decrypt`` receives the repository root and a username and answers that
    user's decrypted secrets, which the caller resolves because the identity
    chain is the apply's to bind.

    Raises:
        HermesError: When a managed path holds a real directory or file, because
            replacing it would destroy operator state.
    """
    applied = (
        _default_effects(report=report, stage=stage) if effects is None else effects
    )
    if decrypt is not None:
        applied = replace(applied, decrypt_user_secrets=decrypt)
    root = home / ".hermes"
    plugin = root / _PLUGIN
    if not enabled:
        _unlink(plugin, applied)
        applied.remove_service("hermes-gateway")
        applied.remove_run_value(_RUN_VALUE)
        _report(Level.NOTICE, "disabled - skipping")
        return
    (home / "data" / "hermes-agent").mkdir(parents=True, exist_ok=True)
    applied.remove_service("hermes-gateway")
    applied.set_env("HERMES_HOME", str(root))
    if not applied.symlinks_allowed():
        _report(
            Level.WARNING,
            "cannot create the Hermes profile links without elevation or Developer Mode",
        )
        applied.remove_run_value(_RUN_VALUE)
        return
    _ensure_real_directory(root)
    applied.remove_task("HermesGateway")
    applied.remove_startup_items("*hermes*")
    gateway = root / "profiles" / "gateway"
    gateway.mkdir(parents=True, exist_ok=True)
    for name, relative, target in (
        ("hermes-cli-config", _CLI_CONFIG, root / "config.yaml"),
        ("hermes-gateway-config", _GATEWAY_CONFIG, gateway / "config.yaml"),
    ):
        _config_link(name, user, relative, target, repo_root, applied)
    applied.directory_link("hermes-repo", repo_root, root / "repo")
    links, names, categories = registry(
        _read_json(repo_root / _REGISTRY, "skill registry")
    )
    for skills in (root / "skills", gateway / "skills"):
        _converge_skills(
            skills, links, names, categories, repo_root, allow_builtin_skills, applied
        )
    declared = secrets(_read_json(_env_catalog(repo_root, user), "env-secrets catalog"))
    if declared:
        values = applied.decrypt_user_secrets(repo_root, user)
        text = env_text(declared, values)
        for target in (root / ".env", gateway / ".env"):
            applied.write_secret(target, text)
    if applied.find_application("hermes") is not None:
        applied.set_run_value(_RUN_VALUE, _RUN_COMMAND)
    else:
        _report(Level.WARNING, "hermes binary not found - cannot set gateway autostart")
    _converge_plugin(plugin, repo_root, applied)


def _config_link(
    name: str,
    user: str,
    relative: Path,
    target: Path,
    repo_root: Path,
    effects: _Effects,
) -> None:
    """Deploy one writable config symlink, refusing to replace a real file.

    Raises:
        HermesError: When a real file holds the target.
    """
    if target.is_symlink() or not target.exists():
        deployment = config_deploy.deploy_user_writable_symlink(
            name, user, "hermes", relative.as_posix(), repo_root, target
        )
        effects.set_protection(_LABEL, target)
        _report(Level.NOTICE, deployment.message)
        return
    raise HermesError(
        f"{target} exists and is not a symlink; fix manually and re-apply"
    )


def _converge_skills(
    directory: Path,
    links: Sequence[Skill],
    names: frozenset[str],
    categories: frozenset[str],
    repo_root: Path,
    allow_builtin: bool,
    effects: _Effects,
) -> None:
    """Link every registry skill and prune every blacklisted upstream copy."""
    _ensure_skills_directory(directory, effects)
    marker = directory.parent / _NO_BUNDLED
    if allow_builtin:
        if marker.exists():
            marker.unlink()
    else:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            "This profile opted out of bundled-skill seeding.\n"
            "Delete this file to re-enable sync.\n"
        )
    stale = directory / f"{_LABEL}-reference"
    if stale.is_symlink():
        effects.remove_protected(_LABEL, stale)
    for skill in links:
        source = repo_root / skill.source.replace("/", "\\")
        if blacklisted(skill.name, "", names=names, categories=categories):
            effects.remove_protected(_LABEL, directory / skill.name)
            _suppress(directory, (skill.name,))
            continue
        if not source.is_dir():
            raise HermesError(f"registry skill source not found: {source}")
        effects.directory_link(f"{_LABEL}-{skill.name}", source, directory / skill.name)
    _prune_seeded(directory, names, categories, effects)


def _prune_seeded(
    directory: Path,
    names: frozenset[str],
    categories: frozenset[str],
    effects: _Effects,
) -> None:
    """Remove upstream-seeded skills the blacklist names, never a managed link."""
    for entry in sorted(directory.iterdir()) if directory.is_dir() else ():
        if entry.is_symlink() or not entry.is_dir():
            continue
        if (entry / _SKILL).is_file():
            if blacklisted(entry.name, "", names=names, categories=categories):
                _suppress(directory, (entry.name,))
                effects.remove_blacklisted(entry)
            continue
        for child in sorted(entry.iterdir()):
            if child.is_symlink() or not child.is_dir():
                continue
            if not (child / _SKILL).is_file():
                continue
            if blacklisted(child.name, entry.name, names=names, categories=categories):
                _suppress(directory, (child.name,))
                effects.remove_blacklisted(child)


def _suppress(directory: Path, removed: Iterable[str]) -> None:
    """Record removed skills so Hermes does not seed them again."""
    marker = directory / _SUPPRESSED
    existing = marker.read_text().splitlines() if marker.is_file() else []
    marker.write_text("\n".join(suppress(removed, existing=existing)) + "\n")


def _ensure_skills_directory(directory: Path, effects: _Effects) -> None:
    """Converge one skills path to a writable directory.

    Raises:
        HermesError: When a real file holds the path.
    """
    if directory.is_symlink():
        effects.remove_protected(_LABEL, directory)
    elif directory.exists() and not directory.is_dir():
        raise HermesError(f"refusing to replace the file {directory}")
    directory.mkdir(parents=True, exist_ok=True)


def _ensure_real_directory(path: Path) -> None:
    """Require ``path`` to be a real directory, creating it when absent.

    Raises:
        HermesError: When a symlink or a file holds the path.
    """
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise HermesError(f"{path} is not a real directory; remove it and re-apply")
    path.mkdir(parents=True, exist_ok=True)


def _converge_plugin(plugin: Path, repo_root: Path, effects: _Effects) -> None:
    """Link the harness-bridge plugin and enable it through the CLI.

    Raises:
        HermesError: When a real directory holds the plugin path, when the CLI does
            not see the plugin, or when enabling it fails.
    """
    if plugin.is_symlink() or not plugin.exists():
        effects.directory_link(
            f"{_LABEL}-plugin",
            user_overlay.resolve_user_config_file(
                _LABEL, "hermes", _PLUGIN_SOURCE, repo_root
            ),
            plugin,
        )
    else:
        raise HermesError(
            f"{plugin} is not a managed symlink; a hand-installed plugin must be "
            "removed before apply can manage the bridge"
        )
    cli = effects.find_application("hermes")
    if cli is None:
        _report(
            Level.WARNING,
            "hermes binary not found - cannot enable the harness-bridge plugin",
        )
        return
    shown = effects.run((str(cli), "plugins", "show", "harness-bridge"))
    if not shown.ok:
        raise HermesError(f"hermes does not see the harness-bridge plugin at {plugin}")
    if _ENABLED.search(shown.output) is not None:
        return
    enabled = effects.run(
        (str(cli), "plugins", "enable", "harness-bridge", "--no-allow-tool-override")
    )
    if not enabled.ok:
        raise HermesError(
            f"'hermes plugins enable harness-bridge' failed (exit {enabled.returncode})"
        )
    verified = effects.run((str(cli), "plugins", "show", "harness-bridge"))
    if not verified.ok or _ENABLED.search(verified.output) is None:
        raise HermesError(
            "the harness-bridge plugin is still not enabled after 'plugins enable'"
        )
    _report(Level.NOTICE, "enabled the harness-bridge plugin")


def _unlink(path: Path, effects: _Effects) -> bool:
    """Remove the managed link at ``path``, answering whether it existed."""
    if not path.is_symlink() and not path.exists():
        return False
    effects.remove_protected(_LABEL, path)
    _report(Level.NOTICE, f"removed {path}")
    return True


def _env_catalog(repo_root: Path, user: str) -> Path:
    """Return the env-secrets catalog for ``user``, which replaces the default whole.

    Raises:
        HermesError: When neither the user's catalog nor the default exists.
    """
    for candidate in (
        repo_root / "src" / "users" / user / "env-secrets.json",
        repo_root / "src" / "users" / "default" / "env-secrets.json",
    ):
        if candidate.is_file():
            return candidate
    raise HermesError(f"env-secrets catalog not found for {user}")


def _read_json(path: Path, what: str) -> Mapping[str, JSON]:
    """Return ``path`` as an object.

    Raises:
        HermesError: When the file is absent or is not an object.
    """
    if not path.is_file():
        raise HermesError(f"{what} not found at {path}")
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        raise HermesError(f"{what} is not an object: {path}")
    return cast("Mapping[str, JSON]", document)


@dataclass(frozen=True, slots=True)
class _Result:
    """What one program invocation answered."""

    ok: bool
    """Whether it exited zero."""

    returncode: int
    """The exit code, kept for the reported line."""

    output: str
    """The combined output."""


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    decrypt_user_secrets: Callable[[Path, str], Mapping[str, str]]
    """Decrypt one user's SOPS document into name-to-value pairs."""

    directory_link: Callable[[str, Path, Path], None]
    """Link the second path at the third, protecting the result."""

    find_application: Callable[[str], Path | None]
    """Return the application's executable, or ``None`` when absent."""

    remove_blacklisted: Callable[[Path], None]
    """Remove an upstream-seeded skill directory, never a link."""

    remove_protected: Callable[[str, Path], None]
    """Clear the delete protection and remove one managed link."""

    remove_run_value: Callable[[str], None]
    """Remove one per-user Run value."""

    remove_service: Callable[[str], None]
    """Remove an SCM service this step no longer uses."""

    remove_startup_items: Callable[[str], None]
    """Remove startup-folder items matching a pattern."""

    remove_task: Callable[[str], None]
    """Remove a scheduled task an earlier install left behind."""

    run: Callable[[Sequence[str]], _Result]
    """Run one program and answer its combined output."""

    set_env: Callable[[str, str], None]
    """Set one per-user environment variable."""

    set_protection: Callable[[str, Path], None]
    """Apply the delete protection to a managed link."""

    set_run_value: Callable[[str, str], None]
    """Set one per-user Run value."""

    symlinks_allowed: Callable[[], bool]
    """Answer whether this session can create a symlink."""

    write_secret: Callable[[Path, str], None]
    """Write one secret file with its access restricted to the user."""


def _default_effects(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> _Effects:
    """Return the effects bound to the real Windows boundaries."""

    result = TypeVar("result")

    def bind(callback: Callable[..., result]) -> Callable[..., result]:
        """Bind the run's report and stage to one default effect callback."""

        def bound(*args: object, **kwargs: object) -> result:
            """Bind the report and stage into the callback call."""
            return callback(*args, **kwargs, report=report, stage=stage)

        return bound

    return _Effects(
        decrypt_user_secrets=bind(_decrypt_user_secrets),
        directory_link=bind(_directory_link),
        find_application=lambda name: (
            Path(found) if (found := shutil.which(name)) is not None else None
        ),
        remove_blacklisted=bind(_remove_blacklisted),
        remove_protected=bind(_remove_protected),
        remove_run_value=bind(_remove_run_value),
        remove_service=bind(_remove_service),
        remove_startup_items=bind(_remove_startup_items),
        remove_task=bind(_remove_task),
        run=bind(_run),
        set_env=bind(_set_env),
        set_protection=bind(small.set_delete_protection),
        set_run_value=bind(_set_run_value),
        symlinks_allowed=bind(_symlinks_allowed),
        write_secret=bind(_write_secret),
    )


def _directory_link(
    name: str,
    source: Path,
    link: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Link ``source`` at ``link``, protecting it.

    Raises:
        HermesError: When a real directory holds the link path.
    """
    if link.is_symlink():
        small.remove_delete_protection(name, link, report=report, stage=stage)
        link.unlink()
    elif link.exists():
        raise HermesError(f"refusing to replace the real directory {link}")
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(source, target_is_directory=True)
    small.set_delete_protection(name, link, report=report, stage=stage)


def _remove_protected(
    name: str,
    path: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Clear the delete protection and remove one managed link."""
    small.remove_delete_protection(name, path, report=report, stage=stage)
    if path.is_symlink() or path.exists():
        path.unlink()


def _remove_blacklisted(path: Path) -> None:
    """Remove an upstream-seeded skill directory, never a link."""
    if path.is_symlink() or not path.is_dir():
        return
    shutil.rmtree(path)


def _run(
    arguments: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> _Result:
    """Run one program, keeping both streams so a diagnostic is never hidden."""
    completed = stream.run(
        tuple(arguments),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    combined = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    return _Result(
        ok=completed.ok, returncode=completed.returncode, output=combined.strip()
    )


def _powershell(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Run one PowerShell program.

    Raises:
        HermesError: When it fails, because the converged state then does not hold.
    """
    completed = stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise HermesError(
            f"PowerShell step failed (exit {completed.returncode}): {completed.stderr}"
        )


def _set_env(
    name: str,
    value: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Set one per-user environment variable."""
    _powershell(
        f"[Environment]::SetEnvironmentVariable('{name}', '{value}', 'User')",
        report=report,
        stage=stage,
    )


def _set_run_value(
    name: str,
    command: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Set one per-user Run value."""
    _powershell(
        "$key = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'; "
        "if (-not (Test-Path -LiteralPath $key)) { New-Item -Path $key -Force > $null }; "
        f"New-ItemProperty -Path $key -Name '{name}' -Value '{command}' "
        "-PropertyType String -Force > $null",
        report=report,
        stage=stage,
    )


def _remove_run_value(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Remove one per-user Run value, treating absence as converged."""
    _powershell(
        "$key = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'; "
        "if (Test-Path -LiteralPath $key) { "
        f"Remove-ItemProperty -Path $key -Name '{name}' -ErrorAction SilentlyContinue }}",
        report=report,
        stage=stage,
    )


def _remove_service(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Remove an SCM service this step no longer uses, treating absence as converged."""
    _powershell(
        f"$s = Get-Service -Name '{name}' -ErrorAction SilentlyContinue; "
        f"if ($s) {{ if ($s.Status -ne 'Stopped') {{ Stop-Service -Name '{name}' -Force }}; "
        f"& sc.exe delete '{name}' > $null }}",
        report=report,
        stage=stage,
    )


def _remove_task(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Remove a scheduled task an earlier install left behind."""
    _powershell(
        f"$t = Get-ScheduledTask -TaskName '{name}' -ErrorAction SilentlyContinue; "
        f"if ($t) {{ Unregister-ScheduledTask -TaskName '{name}' -Confirm:$false }}",
        report=report,
        stage=stage,
    )


def _remove_startup_items(
    pattern: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Remove startup-folder items matching ``pattern``."""
    _powershell(
        "$dir = Join-Path -Path $env:APPDATA -ChildPath "
        "'Microsoft\\Windows\\Start Menu\\Programs\\Startup'; "
        f"Get-ChildItem -Path $dir -Filter '{pattern}' -ErrorAction SilentlyContinue | "
        "Remove-Item -Force",
        report=report,
        stage=stage,
    )


def _symlinks_allowed(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Answer whether this session can create a symlink."""
    return _run(
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            (
                "if (([Security.Principal.WindowsPrincipal]"
                "[Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole("
                "[Security.Principal.WindowsBuiltInRole]::Administrator)) { exit 0 }; "
                "$p = Get-ItemProperty -Path "
                "'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\AppModelUnlock' "
                "-Name AllowDevelopmentWithoutDevLicense -ErrorAction SilentlyContinue; "
                "if ($p -and $p.AllowDevelopmentWithoutDevLicense -eq 1) { exit 0 }; exit 1"
            ),
        ),
        report=report,
        stage=stage,
    ).ok


def _write_secret(
    target: Path,
    text: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write one secret file, restricted to the current user.

    Raises:
        HermesError: When the access restriction fails, because the secret would
            then be readable by more than its owner.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    completed = stream.run(
        (
            process.executable("icacls"),
            str(target),
            "/inheritance:r",
            "/grant:r",
            f"{_identity(report=report, stage=stage)}:(F)",
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise HermesError(
            f"could not restrict the ACL on {target} (icacls exit {completed.returncode})"
        )


def _identity(*, report: stream.Report | None = None, stage: str = "rebuild") -> str:
    """Return the current Windows identity, as ``icacls`` names it."""
    return _run(
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            "[Security.Principal.WindowsIdentity]::GetCurrent().Name",
        ),
        report=report,
        stage=stage,
    ).output


def _decrypt_user_secrets(repo_root: Path, user: str) -> Mapping[str, str]:
    """Decrypt one user's SOPS document into name-to-value pairs.

    Raises:
        HermesError: When the document is absent or decrypts to something other than
            an object.
    """
    raise HermesError(
        "no secret decryption is configured; the apply injects the resolved chain"
    )


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
