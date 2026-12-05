"""Where ``nucleus vm`` finds its checkout, its host, its VM tree, and its guests.

Every resolver mirrors a helper the shell entry point sourced:
``derive_repo_root``, ``resolve_nucleus_host``, ``vm_prepare_vm_command``'s
accelerator default, and ``vm_init``'s directory defaults. The values live in one
frozen record so a subcommand never reads a half-initialized global.
"""

import os
import platform
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from nucleus.core import repo
from nucleus_vm import console, credentials, manifest
from nucleus_vm.credentials import Credentials
from nucleus_vm.manifest import Vm
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("Context", "build", "prepare", "prepare_strict")

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"

"""The host name ``resolve_nucleus_host`` reports for each platform."""
_HOSTS = {"darwin": "MacBook", "linux": "NixOS"}

"""The MAC address prefix and port range the identity helpers reserve."""
_README = "README.md"


@dataclass(frozen=True, slots=True)
class Context:
    """The resolved paths and inputs one invocation operates on."""

    repo_root: Path
    host: str
    home: Path
    vm_dir: Path
    src_dir: Path
    manifest: Path
    vms_dir: Path
    templates_dir: Path
    accelerator: str
    vms: tuple[Vm, ...]
    credentials: Credentials | None = None

    @property
    def data_dir(self) -> Path:
        """Return the writable-disk directory ``data/``."""
        return self.vm_dir / "data"

    @property
    def scripts_dir(self) -> Path:
        """Return the generated start/stop script directory ``scripts/``."""
        return self.vm_dir / "scripts"

    @property
    def readme(self) -> Path:
        """Return the generated VM directory guide."""
        return self.vm_dir / _README

    def disk(self, vm_id: str) -> Path:
        """Return the writable disk path ``data/<id>.qcow2``."""
        return self.data_dir / f"{vm_id}.qcow2"

    def system_image(self, vm_type: str) -> Path:
        """Return the type-scoped system image path ``src/<type>/system image.qcow2``."""
        return self.src_dir / vm_type / "system image.qcow2"


def build(options: Options) -> Context:
    """Resolve the checkout, host, and VM tree without touching the filesystem.

    Raises:
        VmError: When no checkout can be determined or the manifest is missing.
    """
    repo_root = _repo_root(options.repo_root)
    host = _host()
    home = Path.home()
    vm_dir = (
        _expand_home(options.vm_dir_override)
        if options.vm_dir_override
        else home / "virtual machines"
    )
    manifest_path = repo_root / "src" / "modules" / "vms" / "VMs.json"
    vms = manifest.read(manifest_path)
    return Context(
        repo_root=repo_root,
        host=host,
        home=home,
        vm_dir=vm_dir,
        src_dir=vm_dir / "src",
        manifest=manifest_path,
        vms_dir=repo_root / "src" / "vms",
        templates_dir=repo_root / "src" / "vms" / "templates",
        accelerator=options.accelerator or _default_accelerator(),
        vms=vms,
    )


def prepare(options: Options, *, dry_run: bool) -> Context:
    """Return the provisioning context the shell's ``vm_prepare_vm_command`` built.

    Credentials degrade to none with a notice, because a missing secret file
    must not block provisioning of VMs that need no guest access. The VM tree,
    the type source directories, and the directory guide are then ensured.
    """
    base = build(options)
    resolved = _credentials(base)
    _ensure_tree(base, dry_run=dry_run)
    return replace(base, credentials=resolved)


def prepare_strict(options: Options) -> Context:
    """Return the context with credentials that must resolve, as upgrade and reset need.

    Raises:
        VmError: When credential resolution fails.
    """
    base = build(options)
    resolved = credentials.resolve(base.repo_root, base.host)
    return replace(base, credentials=resolved)


def _credentials(context: Context) -> Credentials | None:
    """Return resolved credentials, or ``None`` after reporting the reason."""
    try:
        resolved = credentials.resolve(context.repo_root, context.host)
    except console.VmError:
        console.say(
            "guest credential resolution failed; proceeding without drift detection"
        )
        return None
    if not resolved.ssh_public_key:
        console.warn("no SSH public key found; NixOS guest will use password auth only")
    return resolved


def _ensure_tree(context: Context, *, dry_run: bool) -> None:
    """Create the VM tree, the per-type source directories, and the guide."""
    for directory in (context.vm_dir, context.src_dir, context.scripts_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for vm_type in sorted({vm.type for vm in context.vms}):
        (context.src_dir / vm_type).mkdir(parents=True, exist_ok=True)
    _write_readme(context, dry_run=dry_run)


def _write_readme(context: Context, *, dry_run: bool) -> None:
    """Render the VM directory guide, in place when the template exists."""
    if dry_run:
        console.dry_run(f"write VM directory guide: {context.readme}")
        return
    short = f"{context.home}/virtual machines"
    template = context.templates_dir / _README
    if template.is_file():
        text = template.read_text(encoding="utf-8").replace("__VM_DIR_DISPLAY__", short)
        context.readme.write_text(text, encoding="utf-8")
        console.say(f"wrote VM directory guide: {context.readme} (template)")
        return
    console.warn(f"README template not found at {template}; writing minimal guide")
    context.readme.write_text(
        "# virtual machines\n\n"
        "This directory stores VM artifacts managed by `nucleus-vm`.\n",
        encoding="utf-8",
    )


def _repo_root(override: str) -> Path:
    """Return the checkout the override names, or the recorded live checkout."""
    if override:
        candidate = _expand_home(override)
        if not repo.is_checkout(candidate):
            raise console.VmError(f"--repo-root '{override}' is not a nucleus checkout")
        return candidate
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.VmError(str(error)) from error


def _host() -> str:
    """Return the provisioning host, honouring ``NUCLEUS_HOST``."""
    override = os.environ.get(_HOST_ENV)
    if override:
        return override
    return _HOSTS.get(sys.platform, "Unknown")


def _default_accelerator() -> str:
    """Return the accelerator the shell picked when the flag was absent."""
    if sys.platform == "darwin":
        return "tcg" if platform.machine() == "arm64" else "hvf"
    if sys.platform == "linux":
        return "kvm"
    return "tcg"


def _expand_home(value: str) -> Path:
    """Return ``value`` with a leading ``~/`` expanded, as the shell's users expect."""
    if value == "~":
        return Path.home()
    if value.startswith("~/"):
        return Path.home() / value.removeprefix("~/")
    return Path(value)
