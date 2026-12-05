"""Step 01: formatting and linting across the tree, then Packer validation.

``treefmt`` owns every formatter in the tree, Packer included. The Packer phase
stays a child process, because Packer resolves its plugins and reads each
template in that template's own directory; this module decides what to run,
filters one documented warning, and enforces the ``packer_validate`` annotation
that authorizes the filter.
"""

import os
import platform
import re
import shutil
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import cast

from nucleus.core import jsonio, process
from nucleus.core.jsonio import JSON
from nucleus.core.process import Completed
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The templates a run validates, relative to the checkout."""
_VM_DIRECTORIES = ("src/vms/NixOS", "src/vms/Windows")

"""The template the annotation gate reads."""
_WINDOWS_TEMPLATE = Path("src") / "vms" / "Windows" / "packer.pkr.hcl"

"""The NixOS ISO digest source, as the shell read it with ``jq``."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The annotation an ``iso_checksum`` resolving to ``none`` must carry on its line."""
_ANNOTATION = "# check-suppress:packer_validate:"

"""The values ``iso_checksum`` resolves to when it skips verification."""
_NONE_CHECKSUMS = frozenset({"none", '"none"', "'none'"})

"""The warning line the filter hides."""
_WARNING_START = re.compile(r"Warning: A checksum of .none. was specified")

"""The line that ends the hidden warning block."""
_WARNING_END = re.compile(r"\(source code not available\)")

"""An empty JSON object, returned where the shell's ``jq`` fell back to ``{}``."""
_EMPTY_OBJECT: Mapping[str, JSON] = MappingProxyType({})

"""The ``-var`` values each template needs, keyed by its VM directory name."""
_VARIABLES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "NixOS": (
            "guest_username=dummy",
            "guest_password=dummy",
            "guest_hostname=dummy",
            "nixos_iso_url=https://dummy.iso",
        ),
        "Windows": (
            "windows_iso=dummy.iso",
            "hostfwd=dummy",
            "guest_hostname=dummy",
        ),
        "macOS": (
            "macos_version=14.0",
            "vm_id=dummy",
            "cpus=2",
            "memory_gib=4",
            "disk_size_gib=40",
            "guest_username=dummy",
            "guest_password=dummy",
            "ssh_username=dummy",
            "ssh_password=dummy",
            "tart_image_ref=dummy",
            "vm_hostname=dummy",
        ),
    }
)


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Format and lint the tree or ``paths``, then validate the Packer templates.

    A run without positional paths formats the whole tree and validates every
    template; a scoped run formats only ``paths`` and validates only when one of
    them is a template, reporting that it validated none when it has none.
    Returns ``treefmt``'s exit code when formatting fails, otherwise the Packer
    phase's.
    """
    treefmt = process.run(
        ("treefmt", *paths) if context.has_args else ("treefmt",),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        # WHY: each child leads its own process group, so the deadline takes the
        # grandchildren a formatter or Packer spawned along with it.
        new_session=True,
    )
    report.print_step_output(context, treefmt)
    if not treefmt.ok:
        report.print_step_error(
            context, f"treefmt failed with exit code {treefmt.returncode}"
        )
        return treefmt.returncode
    report.print_step_message(context, "treefmt OK.")

    if context.has_args and not context.packer_paths:
        report.print_step_message(
            context, "0 Packer templates in scope — check-packer not run."
        )
        return 0
    packer_exit = _validate_packer(context)
    if packer_exit == 0:
        report.print_step_message(context, "Packer template validation passed.")
    return packer_exit


def _validate_packer(context: StepContext) -> int:
    """Validate every Packer template and return the phase's exit code.

    The scope paths only reached the deleted verb's ``packer fmt`` phase, which
    ``--validate-only`` skipped, so validation covers the same templates a full
    run covers.
    """
    if os.environ.get("SANDBOX_RUNTIME") == "1":
        report.print_step_notice(
            context, "Packer validation skipped (SRT sandbox blocks Unix sockets)"
        )
        return 0
    packer = shutil.which("packer")
    if packer is None:
        report.print_step_error(context, "packer is required but was not found in PATH")
        return 1
    digest = _nixos_digest(context)
    if digest is None:
        return 1
    if _check_annotations(context) != 0:
        return 1
    environment = _environment(context)
    directories = _directories(context)
    for directory in directories:
        target = context.repo_root / directory
        if target.is_dir():
            # WHY: the plugin download may already be cached, so the preflight
            # tolerates a failure; the validation below is what decides the step.
            _init(context, packer, target, environment)
    failures = sum(
        1
        for directory in directories
        if _validate_directory(context, packer, directory, digest, environment) != 0
    )
    if failures:
        report.print_step_error(
            context, f"Packer validation failed with {failures} error(s)"
        )
        return 1
    return 0


def _directories(context: StepContext) -> tuple[str, ...]:
    """Return the templates to validate, reporting the macOS skip off Darwin.

    The macOS template needs the Tart plugin, which exists on macOS only.
    """
    if sys.platform == "darwin":
        return (*_VM_DIRECTORIES, "src/vms/macOS")
    report.print_step_message(
        context,
        "skipping macOS Packer template validation (requires Tart plugin on macOS)",
    )
    return _VM_DIRECTORIES


def _nixos_digest(context: StepContext) -> str | None:
    """Return the NixOS ISO digest for this machine, or none after reporting why not.

    The lookup is the shell's ``jq`` expression: the ``vm-setup.nixos-iso`` entry
    for this machine's nixpkgs architecture, and ``none`` when the lockfile has
    no digest for it, which makes the template skip checksum verification.
    """
    arch = _nix_arch()
    if arch is None:
        report.print_step_error(
            context,
            "unsupported architecture "
            f"'{platform.machine()}' for NixOS ISO checksum lookup",
        )
        return None
    try:
        document = jsonio.read(context.repo_root / _LOCKFILE)
    except (OSError, ValueError) as error:
        report.print_step_error(context, str(error))
        return None
    iso = _object(_object(_object(document).get("vm-setup")).get("nixos-iso"))
    digest = _object(iso.get(arch)).get("digest")
    return digest if isinstance(digest, str) else "none"


def _nix_arch() -> str | None:
    """Return the nixpkgs architecture name for this machine, or none when unsupported."""
    machine = platform.machine()
    if machine == "x86_64":
        return "x86_64-linux"
    if machine in {"aarch64", "arm64"}:
        return "aarch64-linux"
    return None


def _object(value: JSON) -> Mapping[str, JSON]:
    """Return ``value`` as a JSON object, or the empty object when it is not one."""
    if isinstance(value, Mapping):
        # WHY: the ``JSON`` alias's ``Mapping`` member loses its type arguments
        # under ``isinstance``, so restore what the check just proved.
        return cast("Mapping[str, JSON]", value)
    return _EMPTY_OBJECT


def _check_annotations(context: StepContext) -> int:
    """Fail when an ``iso_checksum`` resolving to ``none`` lacks its annotation.

    Only the Windows template carries such a checksum, and the warning filter is
    authorized by that annotation, so this gate runs before any validation. The
    offending line is named, because the annotation belongs on that line.
    """
    template = context.repo_root / _WINDOWS_TEMPLATE
    if not template.is_file():
        return 0
    lines = tuple(template.read_text(encoding="utf-8").splitlines())
    violations = tuple(line for line in lines if _resolves_to_none(line, lines))
    for line in violations:
        report.print_step_error(
            context,
            "iso_checksum resolves to 'none' without "
            f"'{_ANNOTATION}' annotation: {line}",
        )
    if violations:
        report.print_step_error(context, "packer_validate annotation check failed")
        return 1
    return 0


def _resolves_to_none(line: str, lines: tuple[str, ...]) -> bool:
    """Return whether ``line`` sets ``iso_checksum`` to ``none`` without the annotation.

    A ``var.<name>`` reference resolves through that variable's declaration, so
    the Windows default of ``"none"`` is caught at the line that consumes it.
    """
    match = re.match(r"\s*iso_checksum\s*=", line)
    if match is None:
        return False
    effective = _without_whitespace(line[match.end() :].split("#", 1)[0])
    variable = re.fullmatch(r"var\.([A-Za-z0-9_]+)", effective)
    if variable is not None:
        default = _variable_default(lines, variable.group(1))
        if default is None:
            return False
        effective = default
    return effective in _NONE_CHECKSUMS and _ANNOTATION not in line


def _variable_default(lines: tuple[str, ...], name: str) -> str | None:
    """Return variable ``name``'s whitespace-free default, or none when it declares none.

    The scan is the shell's ``awk`` lookup: the first ``default`` line inside the
    variable's declaration, stopping at the closing brace.
    """
    declaration = f'variable "{name}"'
    inside = False
    for line in lines:
        if declaration in line:
            inside = True
            continue
        if not inside:
            continue
        match = re.match(r"\s*default\s*=", line)
        if match is not None:
            return _without_whitespace(line[match.end() :])
        if re.match(r"\}", line) is not None:
            return None
    return None


def _without_whitespace(text: str) -> str:
    """Return ``text`` with every whitespace character removed, as the shell's ``sed`` did."""
    return re.sub(r"\s+", "", text)


def _environment(context: StepContext) -> dict[str, str]:
    """Return the environment every Packer child receives, sharing one plugin cache.

    The cache pattern is the one Packer's plugin documentation recommends. The
    shell read the variable as ``${PACKER_PLUGIN_CACHE_DIR:-...}``, where an
    empty value counts as unset, so an empty value takes the shared default too.
    """
    environment = context.environment()
    if not environment.get("PACKER_PLUGIN_CACHE_DIR"):
        environment["PACKER_PLUGIN_CACHE_DIR"] = str(
            Path.home() / ".cache" / "packer" / "plugins"
        )
    return environment


def _init(
    context: StepContext, packer: str, target: Path, environment: Mapping[str, str]
) -> Completed:
    """Download ``target``'s plugins through ``packer init`` and replay its output."""
    completed = process.run(
        (packer, "init", "."),
        cwd=target,
        env=environment,
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    report.print_step_output(context, completed)
    return completed


def _validate_directory(
    context: StepContext,
    packer: str,
    directory: str,
    digest: str,
    environment: Mapping[str, str],
) -> int:
    """Validate one template in its own directory and return its exit code.

    Plugins are installed again here because a template resolves them from its
    own directory; the filter then hides only the documented checksum warning,
    and the exit code stays authoritative.
    """
    target = context.repo_root / directory
    report.print_step_message(context, f"validating {directory}...")
    if not target.is_dir():
        report.print_step_error(context, f"path not found: {target}")
        return 1
    if not _init(context, packer, target, environment).ok:
        return 1
    completed = process.run(
        (packer, "validate", *_variables(target.name, digest), "."),
        cwd=target,
        env=environment,
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    report.print_step_output(
        context,
        replace(
            completed,
            stdout=_filtered(completed.stdout),
            stderr=_filtered(completed.stderr),
        ),
    )
    return completed.returncode


def _variables(name: str, digest: str) -> tuple[str, ...]:
    """Return the ``-var`` flags ``name``'s template needs to validate.

    ``digest`` fills the NixOS checksum variable, so a validation never reaches
    for the real ISO.
    """
    values = _VARIABLES[name]
    if name == "NixOS":
        values = (*values, f"nixos_iso_checksum={digest}")
    return tuple(flag for value in values for flag in ("-var", value))


def _filtered(text: str) -> str:
    """Return ``text`` without the known checksum-``none`` warning block.

    A checksum value of ``none`` is the only value Microsoft's unstable Windows
    11 ISO downloads allow the template to ship, so Packer's warning is expected
    there; the annotation gate above proves the warning is authorized before the
    filter hides it. The exit code still covers every failure. A block that never
    reaches ``(source code not available)`` is not the documented warning, so it
    replays unchanged rather than truncating the output.
    """
    kept: list[str] = []
    hidden: list[str] = []
    skipping = False
    for line in text.splitlines():
        if _WARNING_START.search(line):
            skipping = True
        if skipping:
            if _WARNING_END.search(line):
                skipping = False
                hidden.clear()
            else:
                hidden.append(line)
            continue
        kept.append(line)
    if skipping:
        kept.extend(hidden)
    return "\n".join(kept)
