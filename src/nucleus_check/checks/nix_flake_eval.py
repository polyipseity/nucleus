"""Step 03: the flake evaluates, its generated artifacts match, and config keys are known.

The shell step did four things: evaluate the flake and its dev shell, compare
two committed generated artifacts with their derivations, prove the Nix layer
evaluates without forwarded environment variables, and judge the managed
``nix.conf`` keys against the nix that consumes them. The artifact result is
still shared with step 10 through ``nucleus-apps-manifest.result``; the Python
runner starts one step at a time, so the shell's lock beside it is gone.

Every ``nix`` call goes through :func:`nucleus.core.process.run` in its own
process group with the run's deadline, because a stalled evaluator otherwise
outlives the step that started it. The two reasons the shell recorded for that
shape remain true: the calls write a shared evaluation cache, and a failure has
to name the target it failed on.
"""

import re
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, platform_, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.process import Completed
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The committed command manifest checked against its derivation."""
_MANIFEST = Path("src/modules/completions/nucleus-apps.json")

"""The committed Windows allow-list checked against its derivation."""
_WINGET = Path("src/hosts/Windows/system/winget-packages.json")

"""The block-shared artifact result step 03 writes and step 10 reads."""
_MANIFEST_RESULT = "nucleus-apps-manifest.result"

"""The host-to-platform registry the config-key guard reads."""
_HOST_REGISTRY = Path("src/modules/host-platform-registry.json")

"""The directory holding one managed config per host that deploys it."""
_CONFIG_DIR = Path("src/modules/configs/nix")

"""The setting whose presence tells the Determinate flavor from upstream Nix."""
_PROBE_SETTING = "lazy-trees"

"""The setting the managed config is parsed through."""
_PARSE_SETTING = "max-jobs"

"""The upstream defect the shell retried once with the eval cache disabled."""
_EVAL_CACHE_SIGNATURE = "don't know how to recreate store derivation"

"""The two host toplevels a hermetic evaluation must reach."""
_HERMETIC_TARGETS = (
    ("darwin", "darwinConfigurations.MacBook.config.system.build.toplevel"),
    ("nixos", "nixosConfigurations.NixOS.config.system.build.toplevel"),
)

"""The `grep -E` alternatives that name an environment-variable regression."""
_ENV_REGRESSION = re.compile(r"required argument 'repoRoot'|getEnv")


class _Session:
    """One step run's child environment, shared by every phase.

    The environment starts as the runner's, with ``NIX_CONFIG`` and
    ``NUCLEUS_REPO_ROOT`` set, and gains ``NIX_PATH`` after the pin phase so
    every later nix call resolves ``<nixpkgs>`` from the flake-locked input.
    """

    def __init__(self, context: StepContext) -> None:
        """Capture ``context`` and the environment its children inherit."""
        self.context = context
        self.environment = context.environment()

    def call(
        self, argv: Sequence[str], *, environment: Mapping[str, str] | None = None
    ) -> Completed:
        """Start one child in ``argv`` from the repository root, never raising."""
        return process.run(
            argv,
            cwd=self.context.repo_root,
            env=self.environment if environment is None else environment,
            timeout=self.context.remaining(),
            check=False,
            new_session=True,
        )


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Run every phase, returning 1 when any of them failed.

    ``paths`` is unused: the step reads the runner's split ``nix_paths`` list,
    exactly as the shell step read ``ctx[NIX_FILES]``. A scoped run with no
    ``.nix`` path evaluates nothing and says so; the config-key phase runs in
    every mode because it reads a file rather than the flake.
    """
    session = _Session(context)
    failed = False
    if _evaluation_applies(context):
        if not _pin(session):
            failed = True
        evaluated, system = _flake_eval(session)
        if not evaluated:
            failed = True
        if not _nucleus_apps(session):
            failed = True
        if system is None:
            report.print_step_message(
                context,
                "winget allow-list freshness not checked: nix config show system "
                "named no host system.",
            )
        elif not _winget(session, system):
            failed = True
        if not _hermetic(session):
            failed = True
        started = time.monotonic()
        if not _nixf_tidy(session):
            failed = True
        report.print_step_message(
            context,
            f"nix-flake-eval: nixf-tidy: {_duration(started)}",
        )
    else:
        report.print_step_message(
            context, "0 Nix files in scope — nothing to evaluate."
        )
    started = time.monotonic()
    if not _config_keys(context, session):
        failed = True
    report.print_step_message(
        context,
        f"nix-flake-eval: nix-conf-key check: {_duration(started)}",
    )
    return 1 if failed else 0


def _evaluation_applies(context: StepContext) -> bool:
    """Return whether this run has flake work, matching the shell's two modes."""
    if context.has_args:
        return bool(context.nix_paths)
    return True


def _pin(session: _Session) -> bool:
    """Point ``<nixpkgs>`` at the flake-locked input, or report why it cannot.

    The state word is ``reused`` when the caller pre-pinned the input and
    ``computed`` when this run built it, which is the word the shell printed.
    """
    started = time.monotonic()
    pinned = session.environment.get("NUCLEUS_PINNED_NIXPKGS", "")
    state = "reused" if pinned else "computed"
    ok = True
    if not pinned:
        completed = session.call(
            (
                "nix",
                "build",
                "--no-link",
                "--print-out-paths",
                f"{session.context.repo_root}/src#flakeInputs",
            )
        )
        out = completed.stdout.strip()
        if not completed.ok:
            report.print_step_error(
                session.context,
                "failed to build the flakeInputs derivation from "
                f"{session.context.repo_root}/src — cannot pin <nixpkgs>",
            )
            report.print_step_error(
                session.context,
                "hint: if nixpkgs fetch/GC/403 blocks resolution, pre-pin and "
                'rerun with NUCLEUS_PINNED_NIXPKGS="$NIX_PATH_PIN" <script> '
                "(no NIX_PATH=, no nix_path prefix)",
            )
            ok = False
        elif not (Path(out) / "nixpkgs").is_dir():
            report.print_step_error(
                session.context,
                f"flakeInputs output {out} has no nixpkgs/ directory — cannot "
                "pin <nixpkgs>",
            )
            ok = False
        else:
            pinned = f"{out.rstrip('/')}/nixpkgs"
    if pinned:
        session.environment["NUCLEUS_PINNED_NIXPKGS"] = pinned
        session.environment["NIX_PATH"] = f"nixpkgs={pinned}"
    report.print_step_message(
        session.context,
        f"nix-flake-eval: pin: {_duration(started)} ({state})",
    )
    return ok


def _flake_eval(session: _Session) -> tuple[bool, str | None]:
    """Evaluate the package set and the dev shell for this host's system.

    Returns the phase verdict and the system, because the winget phase decides
    from that system whether its derivation is buildable here. ``None`` means
    the probe named no system, and then no attribute below it is evaluated: an
    attribute keyed by an empty system fails on the attribute path, which names
    the wrong cause.
    """
    started = time.monotonic()
    shown = _run_nix(session, ("nix", "config", "show", "system"))
    system = shown.stdout.strip()
    if not shown.ok:
        report.print_step_error(
            session.context,
            f"nix config show system failed (exit {shown.returncode}): cannot "
            "evaluate the package set or the dev shell without a host system:",
        )
        _raw(shown.stderr)
        return False, None
    if not system:
        report.print_step_error(
            session.context,
            "nix config show system printed no system: cannot evaluate the "
            "package set or the dev shell without one",
        )
        return False, None
    packages = _run_nix(session, ("nix", "eval", f"path:./src#packages.{system}"))
    ok = packages.ok
    if ok:
        report.print_step_message(session.context, "nix flake evaluation passed.")
    else:
        _raw(packages.stdout + packages.stderr)
    report.print_step_message(
        session.context,
        f"nix-flake-eval: nix eval packages.{system}: {_duration(started)}",
    )

    started = time.monotonic()
    shell = _run_nix(
        session,
        ("nix", "eval", "--raw", f"path:./src#devShells.{system}.default.drvPath"),
    )
    if not shell.ok:
        report.print_step_error(
            session.context,
            f"nix flake evaluation failed for devShells.{system}.default.drvPath",
        )
        _raw(shell.stdout + shell.stderr)
        ok = False
    else:
        report.print_step_message(session.context, "nix devShell evaluation passed.")
    report.print_step_message(
        session.context,
        f"nix-flake-eval: nix eval devShells.{system}.default.drvPath: "
        f"{_duration(started)}",
    )
    return ok, system


def _nucleus_apps(session: _Session) -> bool:
    """Compare the committed command manifest with its derivation, or reuse step 10's answer."""
    started = time.monotonic()
    result = session.context.wave / _MANIFEST_RESULT
    cached = _read_result(result)
    if cached is not None:
        status, out, state = cached[0], cached[1], "reused"
    else:
        status, out, state = _build_manifest(session)
        _write_result(session.context, result, status, out)
    ok = True
    if status == "ok":
        report.print_step_message(
            session.context, "generated nucleus app manifest matches its derivation."
        )
    elif status == "stale":
        report.print_step_error(
            session.context,
            "src/modules/completions/nucleus-apps.json is stale — regenerate it "
            "from its derivation (see .agents/instructions/nucleus-apps.instructions.md)",
        )
        ok = False
    else:
        report.print_step_error(
            session.context,
            "failed to build ./src#nucleus-apps for the generated-artifact check",
        )
        ok = False
    report.print_step_message(
        session.context,
        f"nix-flake-eval: nucleus-apps build+cmp: {_duration(started)} ({state})",
    )
    return ok


def _build_manifest(session: _Session) -> tuple[str, str, str]:
    """Build ``./src#nucleus-apps`` and return its status, output, and state."""
    completed = _run_nix(
        session,
        ("nix", "build", "--no-link", "--print-out-paths", "./src#nucleus-apps"),
    )
    if not completed.ok:
        _raw(completed.stdout + completed.stderr)
        return "build_failed", "", "built"
    out = completed.stdout.strip()
    status = (
        "ok"
        if _same_bytes(Path(out), session.context.repo_root / _MANIFEST)
        else "stale"
    )
    return status, out, "built"


def _winget(session: _Session, system: str) -> bool:
    """Compare the Windows allow-list with its derivation where that build is possible."""
    started = time.monotonic()
    if system != "aarch64-darwin":
        report.print_step_message(
            session.context,
            "winget allow-list freshness not checked: ./src#winget-packages is "
            f"an aarch64-darwin derivation (host system: {system}).",
        )
        report.print_step_message(
            session.context,
            "nix-flake-eval: winget-packages build+cmp (aarch64-darwin): "
            f"{_duration(started)} (not checked)",
        )
        return True
    completed = _run_nix(
        session,
        ("nix", "build", "--no-link", "--print-out-paths", "./src#winget-packages"),
    )
    ok = True
    if not completed.ok:
        report.print_step_error(
            session.context,
            "failed to build ./src#winget-packages for the generated-artifact check",
        )
        _raw(completed.stdout + completed.stderr)
        ok = False
    elif not _same_bytes(
        Path(completed.stdout.strip()),
        session.context.repo_root / _WINGET,
    ):
        report.print_step_error(
            session.context,
            "src/hosts/Windows/system/winget-packages.json is stale — regenerate "
            "it from its derivation (see "
            ".agents/instructions/winget-dsc.instructions.md)",
        )
        ok = False
    else:
        report.print_step_message(
            session.context,
            "generated winget allow-list matches its derivation.",
        )
    report.print_step_message(
        session.context,
        "nix-flake-eval: winget-packages build+cmp (aarch64-darwin): "
        f"{_duration(started)}",
    )
    return ok


def _hermetic(session: _Session) -> bool:
    """Evaluate each host toplevel with ``NUCLEUS_REPO_ROOT`` removed.

    One target per invocation: a single call carrying both could not name the
    target it stalled on. ``--read-only`` is deliberately absent, because an
    evaluation must register the paths it produces for a cold store.
    """
    context = session.context
    environment = dict(session.environment)
    environment.pop("NUCLEUS_REPO_ROOT", None)
    ok = True
    for target, attribute in _HERMETIC_TARGETS:
        started = time.monotonic()
        completed = _run_nix(
            session,
            ("nix", "eval", "--raw", f"./src#{attribute}.drvPath"),
            environment=environment,
        )
        if completed.ok:
            report.print_step_message(
                context,
                f"hermetic eval: {target} toplevel passed ({_duration(started)})",
            )
            continue
        output = completed.stdout + completed.stderr
        # WHY name these causes: a stale eval-cache failure trips Nix's impurity
        # detector, and the raw message does not say what to do about it.
        if _ENV_REGRESSION.search(output):
            report.print_step_error(
                context,
                f"hermetic eval regressed to env-var dependency ({target} toplevel):",
            )
        elif "evaluation of cached failed attribute" in output:
            report.print_step_error(
                context,
                "hermetic eval hit a poisoned eval-cache record "
                f"({target} toplevel): an earlier evaluation of this attribute "
                "failed and Nix refuses to trust a later success. Clear the "
                "stale record, or fix the impure fetch that failed:",
            )
        else:
            report.print_step_error(
                context,
                f"hermetic eval failed for an unexpected reason ({target} toplevel):",
            )
        _raw(output)
        ok = False
    return ok


def _nixf_tidy(session: _Session) -> bool:
    """Lint each Nix file in scope and report its findings."""
    context = session.context
    files = (
        context.nix_paths
        if context.nix_paths
        else ()
        if context.has_args
        else context.cached_nix_paths
    )
    if not files:
        report.print_step_message(context, "0 Nix files in scope — nothing to lint.")
        return True
    failed = 0
    for relative in files:
        # WHY a shell child: `nixf-tidy` reads the file on stdin and the process
        # helper has no stdin argument, so the redirection stays one tiny form.
        completed = session.call(("bash", "-c", 'nixf-tidy < "$1"', "_", relative))
        if not completed.ok:
            report.print_step_error(
                context,
                f"{relative}: nixf-tidy failed (exit {completed.returncode}):",
            )
            _raw(completed.stdout + completed.stderr)
            failed += 1
            continue
        try:
            document = jsonio.loads(completed.stdout, source="nixf-tidy")
        except ValueError as error:
            report.print_step_error(context, f"{relative}: {error}")
            failed += 1
            continue
        issues = _array(document)
        for issue in issues:
            report.print_step_error(context, f"{relative}: {_nixf_issue(issue)}")
        if issues:
            failed += 1
    if failed:
        return False
    report.print_step_message(context, "nixf-tidy lint passed.")
    return True


def _nixf_issue(issue: JSON) -> str:
    """Return one nixf-tidy finding in the shell's ``sname: message`` shape."""
    body = _object(issue)
    if body is None:
        return "null: null"
    name = body.get("sname")
    message = body.get("message")
    if not isinstance(name, str):
        name = "null"
    if not isinstance(message, str):
        message = "null"
    return f"{name}: {message}"


def _config_keys(context: StepContext, session: _Session) -> bool:
    """Judge every managed setting against the nix that consumes the file.

    The check applies only where the host deploys the file and the running nix
    is the flavor that reads it. A host missing either clause is skipped, but a
    probe that fails for any other reason fails the check: a nix too broken to
    answer says nothing about applicability.
    """
    host = _host()
    relative = _CONFIG_DIR / f"nix.custom.{host}.conf"
    state, probe_error = _flavor_state(context, session, host)
    if state == "skip":
        detail = f", and this nix reports: {probe_error}" if probe_error else ""
        report.print_step_message(
            context,
            f"no managed nix config judged on {host}: keys are judged only under "
            f"the Determinate Nix that consumes the file{detail}",
        )
        return True
    if state == "broken":
        report.print_step_error(
            context,
            f"{relative}: nix could not report whether it knows the managed "
            f"settings: [{probe_error}]",
        )
        return False
    config = context.repo_root / relative
    if not config.is_file():
        report.print_step_error(context, f"{relative}: managed nix config not found")
        return False
    keys = _declared_keys(config)
    parsed = _run_nix(
        session,
        ("nix", "config", "show", _PARSE_SETTING),
        environment=_with_config(session.environment, config),
    )
    if not parsed.ok:
        report.print_step_error(
            context,
            f"{relative}: nix rejected the managed config: {parsed.stderr.strip()}",
        )
        return False
    unknown = False
    for line in parsed.stderr.splitlines():
        if "unknown setting" not in line:
            continue
        name = _unknown_name(line)
        if name in keys:
            unknown = True
            report.print_step_error(context, f"{relative}: {line}")
        else:
            report.print_step_message(
                context,
                f"unattributed warning from outside the managed config: {line}",
            )
    if unknown:
        return False
    report.print_step_message(
        context, f"managed nix config keys passed ({len(keys)} keys)."
    )
    return True


def _flavor_state(
    context: StepContext, session: _Session, host: str
) -> tuple[str, str]:
    """Return ``consumes``, ``skip``, or ``broken`` and the probe's stderr.

    Only macOS deploys the managed file, and the deployed path does not tell the
    flavors apart, so the probe asks for a setting upstream Nix does not know.
    Both accepted upstream answers put the quoted probe name directly after the
    phrase, so the match pins that adjacency; an unrelated warning must not
    switch the check off.
    """
    if not _flag_for_host(context, host, "darwin"):
        return "skip", ""
    completed = _run_nix(session, ("nix", "config", "show", _PROBE_SETTING))
    if completed.ok:
        return "consumes", ""
    error = completed.stderr.strip()
    if (
        f"could not find setting '{_PROBE_SETTING}'" in error
        or f"unknown setting '{_PROBE_SETTING}'" in error
    ):
        return "skip", error
    return "broken", error


def _flag_for_host(context: StepContext, host: str, flag: str) -> bool:
    """Return whether the platform for ``host`` carries ``flag`` enabled."""
    try:
        document = jsonio.read(context.repo_root / _HOST_REGISTRY)
    except OSError, ValueError:
        return False
    body = _object(document)
    if body is None:
        return False
    hosts = _object(body.get("hosts"))
    platforms = _object(body.get("platforms"))
    if hosts is None or platforms is None:
        return False
    entry = _object(hosts.get(host))
    if entry is None:
        return False
    name = entry.get("platform")
    if not isinstance(name, str):
        return False
    platform = _object(platforms.get(name))
    if platform is None:
        return False
    flags = _object(platform.get("flags"))
    if flags is None:
        return False
    return flags.get(flag) is True


def _host() -> str:
    """Return the canonical host name, or ``Unknown`` on an unsupported platform."""
    try:
        return platform_.host_name()
    except ValueError:
        # WHY: only the macOS and NixOS hosts carry a managed nix config, so
        # another platform leaves this check unjudged rather than failing.
        return "Unknown"


def _declared_keys(config: Path) -> tuple[str, ...]:
    """Return every setting name the managed config declares, in file order.

    Leading whitespace is stripped, then comments, blank lines, and any line
    without ``=`` are ignored. A name with characters outside the setting-name
    alphabet is not a setting and never reaches nix.
    """
    keys: list[str] = []
    for line in fs.read_text(config).splitlines():
        trimmed = line.lstrip()
        if not trimmed or trimmed.startswith("#") or "=" not in trimmed:
            continue
        key = trimmed.split("=", 1)[0].rstrip()
        if not key or re.search(r"[^A-Za-z0-9_-]", key):
            continue
        keys.append(key)
    return tuple(keys)


def _unknown_name(line: str) -> str:
    """Return the setting name an ``unknown setting`` warning names."""
    marker = "unknown setting "
    index = line.rfind(marker)
    if index < 0:
        return ""
    name = line[index + len(marker) :]
    if name.startswith("'"):
        end = name.find("'", 1)
        name = name[1:end] if end != -1 else name[1:]
    return name


def _with_config(environment: Mapping[str, str], config: Path) -> dict[str, str]:
    """Return ``environment`` with ``NIX_CONFIG`` replaced by ``config``'s text."""
    overridden = dict(environment)
    overridden["NIX_CONFIG"] = fs.read_text(config)
    return overridden


def _run_nix(
    session: _Session,
    argv: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
) -> Completed:
    """Run one nix child, retrying once on the known eval-cache defect signature.

    WHY the retry: a keep-derivations GC pass can remove a derivation the eval
    cache still names (NixOS/nix PR #15616), and the single retry with the cache
    disabled is the documented repair. Only that signature retries.
    """
    active = session.environment if environment is None else environment
    completed = session.call(argv, environment=active)
    if completed.ok or _EVAL_CACHE_SIGNATURE not in completed.stderr:
        return completed
    report.print_step_warning(
        session.context,
        f"detected {_EVAL_CACHE_SIGNATURE} (NixOS/nix PR #15616, "
        "keep-derivations GC); retrying once with eval-cache = false",
    )
    retry = dict(active)
    existing = retry.get("NIX_CONFIG", "")
    retry["NIX_CONFIG"] = (
        f"{existing}\neval-cache = false" if existing else "eval-cache = false"
    )
    return session.call(argv, environment=retry)


def _read_result(path: Path) -> tuple[str, str] | None:
    """Return the shared result's status and output path, or ``None`` when unusable."""
    try:
        text = fs.read_text(path)
    except OSError:
        return None
    status = ""
    out = ""
    for line in text.splitlines():
        if line.startswith("status="):
            status = line.removeprefix("status=")
        elif line.startswith("out="):
            out = line.removeprefix("out=")
    return (status, out) if status else None


def _write_result(context: StepContext, path: Path, status: str, out: str) -> None:
    """Record the shared result, reporting a write that could not complete."""
    try:
        fs.write_text_atomic(path, f"status={status}\nout={out}\n")
    except OSError as error:
        # WHY a warning: the build and comparison already answered the
        # question; only step 10 loses the chance to reuse the answer.
        report.print_step_warning(
            context, f"could not write the shared nucleus-apps result: {error}"
        )


def _same_bytes(built: Path, committed: Path) -> bool:
    """Return whether two files hold the same bytes; an unreadable one differs."""
    try:
        return built.read_bytes() == committed.read_bytes()
    except OSError:
        return False


def _raw(text: str) -> None:
    """Write a child's own text to stderr unchanged, as the shell step did.

    WHY no F2 marker: this is nix's output, not a line the step composed, and
    the shell runner passed a step's captured output through verbatim.
    """
    if text:
        stream.forward_text(sys.stderr, text if text.endswith("\n") else text + "\n")


def _duration(started: float) -> str:
    """Return the elapsed seconds in the shell's ``S.mmm s`` shape."""
    return f"{time.monotonic() - started:.3f} s"


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member
    # drops its type arguments, so name the shape the `isinstance` proved.
    return cast("Mapping[str, JSON]", value)


def _array(value: JSON) -> tuple[JSON, ...]:
    """Return ``value`` as a tuple of elements, empty when it is not a sequence."""
    if not isinstance(value, Sequence) or isinstance(value, str):
        return ()
    # WHY the cast: narrowing the recursive `JSON` alias's `Sequence` member
    # drops its type argument, so name the shape the `isinstance` proved.
    return tuple(cast("Sequence[JSON]", value))
