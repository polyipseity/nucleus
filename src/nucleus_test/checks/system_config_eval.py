"""Step 04: the host configuration evaluates, and its graph is dry-run.

The dry run inspects the derivation graph without building any closure, so the
step finishes in minutes. Each host target is evaluated and dry-run on its own,
because a single call carrying both could not name the target it stalled on.

The machine age key must exist before dispatch, so the CI provisioning runs as
this step's prepare hook: a throwaway key and a placeholder secret under
``$TMPDIR`` let CI, which has no host key, evaluate the configuration at all.
The secret material is verified before the evaluation, because a secret wired
into ``sops.nix`` but absent from the encrypted files is a repository
inconsistency the evaluation cannot recover from.
"""

import os
import shutil
import stat
from pathlib import Path

from nucleus.core import stream, users
from nucleus.core.identity import Identity
from nucleus.core.platform_ import Host, current_host, host_name_for
from nucleus.core.process import Completed
from nucleus.core.steps import child
from nucleus.core.steps import label as step_label
from nucleus_test import report
from nucleus_test.registration import RunContext, machine_key_path, register_step
from nucleus_test.runner import RunnerError

"""Public API of this module."""
__all__ = ("run",)

"""The step's stable id."""
_ID = "system-config-eval"

"""The step's position in the run."""
_NUMBER = 4

"""The step's display name."""
_NAME = "System config eval and dry-run"

"""WHY 2.0: the dry run inspects the graph without building closures, and a cold
eval-cache miss on this host already exceeded 120 s, so the 600 s base is tight
on CI. The multiplier leaves headroom for a cold eval-cache miss."""
_MULTIPLIER = 2.0

"""The environment variable that moves the host ``sops.nix`` the check reads."""
_SOPS_NIX_ENV = "NUCLEUS_SOPS_NIX_FILE"

"""The throwaway key directory the CI provisioning writes, under ``$TMPDIR``."""
_CI_DIRECTORY = "nucleus-ci-sops"

"""The placeholder file the CI provisioning encrypts a dummy secret into."""
_CI_SECRET = "ci-dummy.sops.yaml"

"""The plaintext the CI provisioning encrypts."""
_CI_PLAINTEXT = "ci-dummy: dummy\n"

"""The key generator the CI provisioning runs, which Nix supplies."""
_AGE_KEYGEN = "age-keygen"

"""The template the CI provisioning deploys beside the generated key."""
_CI_SOPS_TEMPLATE = Path(__file__).resolve().parents[1] / "scripts" / "ci-sops.nix"

"""The domain package each supported host's configuration lives under."""
_HOST_PACKAGES = {
    "MacBook": "nucleus_macos",
    "NixOS": "nucleus_nixos",
}

"""The step label the prepare hook uses before a run context exists."""
_PREPARE_LABEL = step_label("test", _NUMBER, Identity(_ID, _NAME))


def run(context: RunContext, paths: tuple[str, ...]) -> int:
    """Verify the secret material, then evaluate and dry-run each host target.

    ``paths`` is unused: ``nucleus test`` takes no positional argument.
    """
    del paths
    host = _host_name()
    if not _sops_secrets_available(context, host):
        report.print_step_error(
            context, f"sops secret material unavailable for host {host}"
        )
        return 1
    targets = _targets(context, host)
    if targets is None:
        return 1
    ok = True
    for attribute, label in targets:
        if not _eval_and_dry_run(context, attribute, label):
            ok = False
    if ok:
        report.print_step_message(
            context, f"system-config-eval: checked targets: {len(targets)}"
        )
    return 0 if ok else 1


def _hidden_secret(argv: tuple[str, ...]) -> Completed:
    """Run one prepare secret child hidden and return its captured result."""
    return stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label=_PREPARE_LABEL,
        reason=stream.HiddenReason.SECRET,
        check=False,
    )


def provision_ci_sops(repo_root: Path) -> int:
    """Generate a throwaway machine key and placeholder secret when CI asks.

    CI has no host machine key, so the prerequisite that gates this step would
    skip it and the evaluation would never run there. The generated material
    lives under ``$TMPDIR`` and is reached through the same two overrides the
    unit tests use, so production behaviour is untouched and nothing lands in
    the checkout. A host without the key generator fails the run by naming it,
    rather than reporting the spawn's ``FileNotFoundError``: a prepare that
    cannot do its job must not silently skip the step it was written for.
    """
    del repo_root
    if not bool(os.environ.get("CI")):
        return 0
    key = machine_key_path()
    if key.is_file():
        return 0
    if shutil.which(_AGE_KEYGEN) is None:
        raise RunnerError(f"{_AGE_KEYGEN} is required but was not found in PATH")
    directory = Path(os.environ.get("TMPDIR") or "/tmp") / _CI_DIRECTORY
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        report.print_error(f"ci sops: cannot create {directory}")
        return 1
    machine = directory / "machine.txt"
    generated = _hidden_secret((_AGE_KEYGEN, "-o", str(machine)))
    if not generated.ok:
        report.print_error(
            "ci sops: age-keygen failed, age must be a nucleus test runtime input"
        )
        return 1
    machine.chmod(stat.S_IRUSR)
    public = _hidden_secret((_AGE_KEYGEN, "-y", str(machine)))
    if not public.ok:
        return 1
    sops_nix = directory / "sops.nix"
    try:
        sops_nix.write_text(
            _CI_SOPS_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8"
        )
        plaintext = directory / "ci-dummy.yaml"
        plaintext.write_text(_CI_PLAINTEXT, encoding="utf-8")
        encrypted = _hidden_secret(
            (
                "sops",
                "--config",
                "/dev/null",
                "encrypt",
                "--age",
                public.stdout.strip(),
                "--filename-override",
                _CI_SECRET,
                "--input-type",
                "yaml",
                "--output-type",
                "yaml",
                str(plaintext),
            )
        )
        if not encrypted.ok:
            report.print_error("ci sops: encrypting the placeholder secret failed")
            return 1
        (directory / _CI_SECRET).write_text(encrypted.stdout, encoding="utf-8")
    except OSError as error:
        report.print_error(f"ci sops: cannot write the placeholder material: {error}")
        return 1
    os.environ["NUCLEUS_MACHINE_AGE_KEY_FILE"] = str(machine)
    os.environ[_SOPS_NIX_ENV] = str(sops_nix)
    report.print_notice(f"ci sops: generated a throwaway machine key under {directory}")
    return 0


def _sops_secrets_available(context: RunContext, host: str) -> bool:
    """Return whether every secret in the host ``sops.nix`` decrypts and is present.

    A ``sopsFile`` path is relative to the directory holding ``sops.nix``. A host
    with no ``sops.nix`` has no overrides to verify, so the check passes.
    """
    configured = os.environ.get(_SOPS_NIX_ENV)
    package = _HOST_PACKAGES.get(host)
    if bool(configured):
        sops_nix = Path(configured)
    elif package is None:
        return True
    else:
        sops_nix = context.repo_root / "src" / package / "host" / "sops.nix"
    if not sops_nix.is_file():
        return True
    try:
        text = sops_nix.read_text(encoding="utf-8", errors="replace")
    except OSError:
        report.print_step_error(context, f"cannot read {sops_nix}")
        return False
    missing: list[str] = []
    name = ""
    for line in text.splitlines():
        if "sops.secrets." in line and '"' in line:
            name = line.split("sops.secrets.", 1)[1].lstrip('"').split('"', 1)[0]
            continue
        if "sopsFile = " not in line:
            continue
        declared = line.rsplit("sopsFile = ", 1)[1].rstrip().removesuffix(";")
        declared = declared.removeprefix('"').removesuffix('"')
        if not name or not declared:
            continue
        material = sops_nix.parent / declared
        if not material.is_file():
            missing.append(f"{name} (sopsFile {declared} missing)")
        else:
            decrypted = stream.run(
                ("sops", "--decrypt", str(material)),
                display=stream.Display.HIDDEN,
                label=context.label,
                reason=stream.HiddenReason.SECRET,
                cwd=context.repo_root,
                env=_key_environment(context),
                timeout=context.remaining(),
                check=False,
            )
            if not any(
                line.startswith(f"{name}:") for line in decrypted.stdout.splitlines()
            ):
                missing.append(f"{name} (not present in {declared})")
        name = ""
    if missing:
        report.print_step_message(
            context, "sops secret material unavailable: " + " ".join(missing)
        )
        return False
    return True


def _key_environment(context: RunContext) -> dict[str, str]:
    """Return the run's environment with the age key the decrypt needs."""
    environment = context.environment()
    environment["SOPS_AGE_KEY_FILE"] = str(machine_key_path())
    return environment


def _targets(context: RunContext, host: str) -> tuple[tuple[str, str], ...] | None:
    """Return the attributes this host evaluates, or ``None`` when it cannot.

    WHY toplevel rather than activationPackage on NixOS: the toplevel includes
    the embedded Home Manager closure (67.2 GiB, 22,940 drvs against
    activationPackage's 54.0 GiB, 19,517), so switching targets would hide a real
    regressions in the combined graph. The standalone Home Manager activation
    package is evaluated as a second target so the Linux path keeps both graphs.
    """
    if host == "MacBook":
        return (("darwinConfigurations.MacBook.system", "MacBook darwin system"),)
    if host == "NixOS":
        primary = _primary_user(context)
        if primary is None:
            return None
        return (
            (
                "nixosConfigurations.NixOS.config.system.build.toplevel",
                "NixOS toplevel (includes embedded HM)",
            ),
            (
                f"homeConfigurations.{primary}.activationPackage",
                f"NixOS home {primary} activationPackage",
            ),
        )
    report.print_step_error(context, f"unsupported host '{host}' in system config eval")
    return None


def _primary_user(context: RunContext) -> str | None:
    """Return the single primary NixOS Home Manager user, or ``None``.

    The assembly is ``nucleus.core.users``, the same code the packages layer
    reads, so this asks it rather than merging the domains a second time.
    """
    try:
        registry = users.assemble(context.repo_root, "NixOS")
    except users.RegistryError as error:
        report.print_step_error(context, "cannot read the NixOS user registry")
        report.print_step_error(context, str(error))
        return None
    primary = registry.get("primaryUser")
    if not isinstance(primary, str) or not primary:
        report.print_step_error(
            context,
            "system-config-eval: could not resolve primary NixOS Home Manager user",
        )
        return None
    return primary


def _eval_and_dry_run(context: RunContext, attribute: str, label: str) -> bool:
    """Evaluate ``attribute``'s derivation and dry-run its graph."""
    report.print_step_message(
        context, f"system-config-eval: checking {label}: {attribute}"
    )
    evaluated = stream.run(
        ("nix", "eval", "--raw", f"./src#{attribute}.drvPath"),
        display=stream.Display.HIDDEN,
        label=context.label,
        reason=stream.HiddenReason.PROTOCOL,
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
    )
    derivation = evaluated.stdout.strip()
    if not evaluated.ok:
        report.print_step_error(
            context, f"system-config-eval: nix eval failed for {label}: {attribute}"
        )
        _show(context, evaluated.stderr)
        return False
    if not derivation:
        report.print_step_error(
            context,
            f"system-config-eval: nix eval returned an empty drvPath for "
            f"{label}: {attribute}",
        )
        return False
    report.print_step_message(
        context, f"system-config-eval: {label} drvPath={derivation}"
    )
    dry_run = child.run(context, ("nix", "build", "--dry-run", f"./src#{attribute}"))
    if not dry_run.ok:
        report.print_step_error(
            context,
            f"system-config-eval: nix build --dry-run failed for {label}: {attribute}",
        )
        return False
    report.print_step_message(context, f"system-config-eval: ok {label}")
    return True


def _show(context: RunContext, text: str) -> None:
    """Report a hidden protocol child's failed output under the step label."""
    for line in text.splitlines():
        if line:
            report.print_step_error(context, line)


def _host_name() -> str:
    """Return the host name the target table and ``sops.nix`` paths use."""
    host = current_host()
    if host == Host.WINDOWS:
        raise RunnerError(f"no system config eval target for host {host}")
    return host_name_for(host)


register_step(
    _NUMBER,
    _ID,
    _NAME,
    run,
    requires=("nix", "sops-machine-key"),
    multiplier=_MULTIPLIER,
    tools=("nix", "sops"),
    prepare=provision_ci_sops,
)
