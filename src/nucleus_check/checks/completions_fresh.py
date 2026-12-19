"""Step 10: generated completions, their inventories, and their help agree.

The generated zsh file comes from ``nucleus_check.completions.generate``,
which owns the spec rendering, so the step runs it in check mode instead of
growing a second generator that would have to match the first byte for byte. The
help/spec comparison is Python: it runs each app's ``--help`` and reflects a
PowerShell twin's declared parameters, so a flag that source text merely
mentions is not counted as bindable.

The ``nucleus-apps.json`` freshness build is shared with step 03 through
``nucleus-apps-manifest.result`` in the run's wave directory. The shell needed a
lock beside it because its steps ran as parallel children; the Python runner
starts one step at a time, so only the result file remains.
"""

import re
import shlex
import shutil
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, process
from nucleus.core.command import command_argv
from nucleus.core.jsonio import JSON
from nucleus.core.platform_ import Host, current_host
from nucleus.core.process import Completed
from nucleus_check import report
from nucleus_check.completions import generate
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The canonical nucleus app binary manifest."""
_MANIFEST = Path("src/modules/completions/nucleus-apps.json")

"""The CLI spec that owns every flag the completions render."""
_SPEC = Path("src/modules/completions/nucleus-cli-spec.json")

"""The directory holding the generated zsh completion file."""
_ZSH_DIR = Path("src/modules/completions/zsh")

"""The single generated zsh completion file's name."""
_ZSH_FILE = "_nucleus"

"""The generator that writes, and with ``--check`` verifies, the zsh file."""
_GENERATOR = "nucleus_check.completions.generate"

"""The PowerShell profile carrying the generated flag inventory and completers."""
_PROFILE = Path("src/scripts/shell/profile.ps1.in")

"""The shared build-and-compare result step 03 also writes."""
_MANIFEST_RESULT = "nucleus-apps-manifest.result"

"""Whitespace that grep's ``[[:space:]]`` matches inside one line."""
_BLANK = r"[^\S\n]*"

"""The longest prefix a provider command is extracted from."""
_CALL_PROGRAM = re.compile(r"_call_program '[^']*' ")

"""The shell syntax a provider line may not hide beyond a plain ``|`` pipeline."""
_SHELL_SYNTAX = re.compile(r"[&;<>()`$]")

"""The generator's own line for a check run whose output differs."""
# ref: nucleus_check.completions.generate --check prints this line, and
# exits 1, only in the branch that found differing checked-in files.
_STALE_REPORT = "generated completions are stale"


class _ReflectionError(Exception):
    """A PowerShell reflection that could not answer what it declares."""


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Check the generated completions and every inventory they feed.

    The step declares ``Mode.FULL``, so the runner never starts it in a scoped
    run: the inventories span the CLI spec command set, and ``paths`` is never
    consulted.
    """
    commands = _commands(context)
    if commands is None:
        return 1
    if not _manifest_matches(context):
        return 1
    if not _generated_matches(context):
        return 1
    if not _inventories(context, commands):
        return 1
    if not _introspection(context, commands):
        return 1
    if not _providers(context, commands):
        return 1
    if not _drift(context):
        return 1
    report.print_step_message(context, "completions freshness passed.")
    return 0


def _commands(context: StepContext) -> tuple[str, ...] | None:
    """Return the CLI spec's command names, or ``None`` after reporting why not."""
    spec = context.repo_root / _SPEC
    if not spec.is_file():
        report.print_step_error(context, f"nucleus CLI spec not found: {spec}")
        return None
    try:
        document = jsonio.read(spec)
    except (OSError, ValueError) as error:
        report.print_step_error(context, str(error))
        return None
    body = _object(document)
    if body is None:
        report.print_step_error(context, f"{_SPEC}: not a JSON object")
        return None
    names: list[str] = []
    for entry in _array(body.get("apps")):
        app = _object(entry)
        if app is None:
            continue
        name = app.get("name")
        if isinstance(name, str) and name:
            names.append(name)
    commands = tuple(names)
    if not commands:
        report.print_step_error(
            context, f"nucleus CLI spec contains no commands: {spec}"
        )
        return None
    return commands


def _manifest_matches(context: StepContext) -> bool:
    """Check the committed manifest against its flake derivation, or the shared result."""
    started = time.monotonic()
    status, state = _manifest_status(context)
    if status == "ok":
        report.print_step_message(
            context, "nucleus app manifest matches its flake derivation."
        )
    elif status == "not_applicable":
        report.print_step_notice(
            context,
            "nucleus app manifest freshness not checked: Nix is unavailable "
            "on this host",
        )
        return True
    elif status == "stale":
        report.print_step_error(
            context,
            "src/modules/completions/nucleus-apps.json is stale — regenerate it "
            "from ./src#nucleus-apps",
        )
        return False
    elif status == "build_failed":
        report.print_step_error(
            context,
            "failed to build ./src#nucleus-apps for the generated-artifact check",
        )
        return False
    else:
        report.print_step_error(
            context,
            f"the shared nucleus-apps result carries unknown status '{status}'",
        )
        return False
    report.print_step_message(
        context,
        "completions-fresh: nucleus-apps manifest build+cmp: "
        f"{_duration(started)} ({state})",
    )
    return True


def _manifest_status(context: StepContext) -> tuple[str, str]:
    """Return the shared result, building and recording it when none exists.

    ``ok``, ``stale``, and ``build_failed`` are the statuses step 03 writes and
    this step reads; the state is ``reused`` or ``built`` for the timing line.
    ``not_applicable`` answers a host without Nix, where the derivation the
    comparison needs cannot be built at all.
    """
    result = context.wave / _MANIFEST_RESULT
    cached = _read_manifest_result(result)
    if cached is not None:
        return cached[0], "reused"
    if shutil.which("nix") is None:
        return "not_applicable", "skipped"
    manifest = context.repo_root / _MANIFEST
    # WHY a bare nix call: `run_nix` wrapped the shell step's build for parallel
    # step children and for its eval-cache repair; this runner starts one step
    # at a time, and a build that still hits that nix defect fails here loudly.
    completed = process.run(
        (
            "nix",
            "build",
            "--no-link",
            "--print-out-paths",
            f"{context.repo_root / 'src'}#nucleus-apps",
        ),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    report.print_step_output(context, replace(completed, stdout=""))
    out = ""
    if completed.ok:
        out = completed.stdout.strip()
        status = "ok" if _same_bytes(Path(out), manifest) else "stale"
    else:
        status = "build_failed"
    _write_manifest_result(context, result, status, out)
    return status, "built"


def _same_bytes(built: Path, manifest: Path) -> bool:
    """Return whether two files hold the same bytes.

    A path that cannot be read is a mismatch, which is what ``cmp -s`` reported.
    """
    try:
        return built.read_bytes() == manifest.read_bytes()
    except OSError:
        return False


def _read_manifest_result(path: Path) -> tuple[str, str] | None:
    """Return the recorded status and output path, or ``None`` when none is usable."""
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


def _write_manifest_result(
    context: StepContext, path: Path, status: str, out: str
) -> None:
    """Record the shared result, reporting a write that could not complete."""
    try:
        fs.write_text_atomic(path, f"status={status}\nout={out}\n")
    except OSError as error:
        # WHY a warning: the build and comparison already answered the
        # question; only later steps lose the chance to reuse the answer.
        report.print_step_warning(
            context, f"could not write the shared nucleus-apps result: {error}"
        )


def _generated_matches(context: StepContext) -> bool:
    """Report a missing generated file, then run the generator in check mode.

    WHY presence first: the generator reports a file it did not find as one more
    diff, so a missing file would otherwise read as stale output.
    """
    zsh_file = context.repo_root / _ZSH_DIR / _ZSH_FILE
    if not zsh_file.is_file():
        report.print_step_error(
            context,
            f"missing zsh completion file src/modules/completions/zsh/{_ZSH_FILE}",
        )
        return False
    started = time.monotonic()
    completed = process.run(
        (
            sys.executable,
            "-c",
            (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                f"from {_GENERATOR} import main; raise SystemExit(main(sys.argv[2:]))"
            ),
            str(context.repo_root / "src"),
            "--check",
        ),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    report.print_step_output(context, completed)
    if not completed.ok:
        _generator_failure(context, completed)
        return False
    _say_phase(context, "nucleus_check.completions.generate --check", started)
    return True


def _generator_failure(context: StepContext, completed: Completed) -> None:
    """Report why the generator run failed, calling the files stale only if it did.

    WHY read the child's report: the generator exits 1 both for stale files and
    for a run that could not finish, so the status alone cannot tell the reader
    whether regenerating is the fix. Only its own diff report means stale.
    """
    if _STALE_REPORT in completed.stderr:
        report.print_step_error(
            context,
            "generated completions are stale: regenerate with the "
            "nucleus_check.completions.generate module",
        )
        return
    detail = _first_line(completed.stderr)
    message = f"{_GENERATOR} --check failed (exit {completed.returncode})"
    report.print_step_error(context, f"{message}: {detail}" if detail else message)


def _first_line(text: str) -> str:
    """Return the first line of ``text`` that carries anything, or ``""``."""
    for line in text.splitlines():
        if line.strip():
            return line
    return ""


def _inventories(context: StepContext, commands: tuple[str, ...]) -> bool:
    """Check the single PowerShell completer and every spec command's flag inventory.

    The generated zsh file itself is the generator's question; this phase reads
    only the profile it feeds.
    """
    started = time.monotonic()
    try:
        profile = fs.read_text(context.repo_root / _PROFILE)
    except OSError as error:
        report.print_step_error(context, str(error))
        return False
    # Anchored at the line start: a comment or a longer command name is not
    # the single completer registration.
    completer = r"^Register-ArgumentCompleter -CommandName nucleus(?=\s|$)"
    count = len(re.findall(completer, profile, re.MULTILINE))
    if count != 1:
        report.print_step_error(
            context,
            "expected exactly one pwsh completer entry for nucleus in "
            f"src/scripts/shell/profile.ps1.in, found {count}",
        )
        return False
    for command in commands:
        pascal = generate.pascal_case(command)
        # WHY require the DEFINITION: the completer body names the same
        # variable, so a match anywhere in the file went green with nothing
        # defining it.
        definition = rf"^[$]nucleus{re.escape(pascal)}Flags{_BLANK}="
        if re.search(definition, profile, re.MULTILINE) is None:
            report.print_step_error(
                context,
                f"missing pwsh flag inventory $nucleus{pascal}Flags for "
                f"nucleus {command} in src/scripts/shell/profile.ps1.in",
            )
            return False
    # Every referenced flag inventory must be defined: the generated region is
    # the only definition site, so a completer naming an unemitted variable
    # completes nothing.
    references = sorted(set(re.findall(r"[$]nucleus[A-Za-z0-9]*Flags", profile)))
    undefined = [
        reference
        for reference in references
        if re.search(rf"^[$]{re.escape(reference[1:])}{_BLANK}=", profile, re.MULTILINE)
        is None
    ]
    if undefined:
        report.print_step_error(
            context,
            "profile.ps1.in references flag inventories nothing defines: "
            + " ".join(undefined),
        )
        return False
    _say_phase(context, "inventory checks", started)
    return True


def _command_body(text: str, command: str) -> str | None:
    """Return one embedded command function's body, or ``None`` when it is absent.

    The generator emits each command as ``_nucleus_<command>() { ... }`` at column
    zero, so the body ends at the closing brace the generator places there.
    """
    header = f"_nucleus_{command}() {{"
    body: list[str] = []
    inside = False
    closed = False
    for line in text.splitlines():
        if not inside:
            if line == header:
                inside = True
            continue
        if line == "}":
            closed = True
            break
        body.append(line)
    return "\n".join(body) if inside and closed else None


def _introspection(context: StepContext, commands: tuple[str, ...]) -> bool:
    """Check that every ``--list-*`` a zsh command body wires exists in ``--help``."""
    started = time.monotonic()
    zsh_path = context.repo_root / _ZSH_DIR / _ZSH_FILE
    try:
        text = fs.read_text(zsh_path)
    except OSError as error:
        report.print_step_error(context, str(error))
        return False
    for command in commands:
        body = _command_body(text, command)
        if body is None:
            report.print_step_error(
                context,
                f"completion file lacks a function for nucleus {command}: {zsh_path}",
            )
            return False
        if "_call_program" not in body:
            continue
        # WHY the entry point decides the help source: a command still reached
        # through scripts/<command>.sh answers from that shim on a host that can
        # run it, and a command whose shim was retired answers from the Python
        # entry point, which is the only implementation left.
        # WHY command_argv rather than ``-m nucleus``: a store bundle carries its
        # packages in ``$out/src`` and puts that path on ``sys.path`` inside its
        # own body, so a bare ``-m nucleus`` child cannot import the command
        # there. Only the checkout-installed environment resolves it, which is
        # why this probe passed locally and failed in CI.
        shim = _posix_shim(context, command)
        help_argv = (
            ("bash", str(shim), "--help")
            if shim is not None
            else command_argv(context.repo_root / "src", command, "--help")
        )
        completed = process.run(
            help_argv,
            cwd=context.repo_root,
            env=context.environment(),
            timeout=context.remaining(),
            check=False,
            new_session=True,
        )
        # WHY flags come from stdout alone: help output is stdout-only per the
        # output-format contract, so stderr carries no flag. It does carry the
        # reason a probe failed, which the exit status alone cannot name.
        if not completed.ok:
            detail = _first_line(completed.stderr)
            message = f"nucleus {command}: --help failed during introspection"
            report.print_step_error(
                context, f"{message}: {detail}" if detail else message
            )
            return False
        flags = sorted(set(re.findall(r"--list-[a-z0-9-]+", body)))
        for flag in flags:
            if flag not in completed.stdout:
                report.print_step_error(
                    context,
                    f"nucleus {command}: completion wires {flag} but --help output "
                    "lacks it",
                )
                return False
    _say_phase(context, "help/--list-* introspection", started)
    return True


def _providers(context: StepContext, commands: tuple[str, ...]) -> bool:
    """Check that every dynamic completion provider command exits zero.

    Each generated line runs as its own argv pipeline, so the probe asks the
    same question on every host and reports the child's own reason when it fails.
    """
    started = time.monotonic()
    zsh_path = context.repo_root / _ZSH_DIR / _ZSH_FILE
    try:
        text = fs.read_text(zsh_path)
    except OSError as error:
        report.print_step_error(context, str(error))
        return False
    for command in commands:
        body = _command_body(text, command)
        if body is None:
            report.print_step_error(
                context,
                f"completion file lacks a function for nucleus {command}: {zsh_path}",
            )
            return False
        for provider in _provider_commands(body):
            line = provider
            if "$words" in line:
                if "endpoint --list-endpoints" not in line:
                    # A context-dependent provider with no safe concrete value
                    # to substitute cannot be exercised here.
                    _skip_provider(
                        context, command, provider, "no concrete $words value"
                    )
                    continue
                service = _first_service_with_endpoints(context)
                if service is None:
                    _skip_provider(
                        context,
                        command,
                        provider,
                        "no service answers --list-endpoints",
                    )
                    continue
                line = line.replace('"$words[2]"', service).replace(
                    "$words[2]", service
                )
            stages = _provider_stages(context, line)
            if stages is None:
                report.print_step_error(
                    context,
                    f"nucleus {command}: completion provider command cannot be run "
                    f"without a shell: {provider}",
                )
                return False
            completed = _run_stages(context, stages)
            if completed is not None:
                report.print_step_error(
                    context,
                    f"nucleus {command}: completion provider command exited with "
                    f"status {completed.returncode}: {provider}",
                )
                # WHY only stderr: a provider's stdout is the candidate list the
                # completion offers, so the reason a probe failed is its stderr.
                report.print_step_output(context, replace(completed, stdout=""))
                return False
    _say_phase(context, "provider commands", started)
    return True


def _provider_stages(
    context: StepContext, line: str
) -> tuple[tuple[str, ...], ...] | None:
    """Return the argv stages ``line`` runs as a pipeline, or ``None``.

    WHY argv rather than a shell: this repository forbids ``bash`` on Windows,
    and an MSYS shell re-quotes a Windows interpreter path and a multi-line
    ``-c`` program. A generated provider is a command with arguments, or such a
    command piped into ``jq``, so each stage runs as its own argv and the probe
    behaves the same on all three hosts. ``None`` means the line holds shell
    syntax no argv can express, which the caller reports instead of skipping.
    """
    try:
        tokens = shlex.split(line)
    except ValueError:
        # WHY report rather than raise: a line this step cannot read is a defect
        # in the generated file, and the caller names it in the failure.
        return None
    stages: list[tuple[str, ...]] = []
    stage: list[str] = []
    for token in tokens:
        if token == "|":
            if not stage:
                return None
            stages.append(tuple(stage))
            stage = []
        elif _SHELL_SYNTAX.search(token):
            return None
        else:
            stage.append(token)
    if not stage:
        return None
    stages.append(tuple(stage))
    # WHY the rewrite comes last: it inlines this module's child driver, whose
    # parentheses and arguments belong to no shell, so the guard above reads the
    # line the completion itself runs.
    return (_repo_provider(context, stages[0]), *stages[1:])


def _run_stages(
    context: StepContext, stages: tuple[tuple[str, ...], ...]
) -> Completed | None:
    """Run each argv stage in order, feeding one stage's stdout to the next.

    Returns the stage that exited non-zero, or ``None`` when every stage did.
    Checking every stage is stricter than a shell pipeline's last-stage status,
    and the returned stage's own stderr says why it failed.
    """
    pending: str | None = None
    for stage in stages:
        completed = process.run(
            stage,
            cwd=context.repo_root,
            env=context.environment(),
            input=pending,
            timeout=context.remaining(),
            check=False,
            new_session=True,
        )
        if not completed.ok:
            return completed
        pending = completed.stdout
    return None


def _skip_provider(context: StepContext, command: str, provider: str, why: str) -> None:
    """Report a provider the step could not exercise, naming it and the reason.

    WHY not a silent skip: an endpoint listing that fails yields no candidate,
    and the phase would otherwise read as a clean check of that provider.
    """
    report.print_step_message(
        context, f"nucleus {command}: skipped provider ({why}): {provider}"
    )


def _repo_provider(context: StepContext, argv: tuple[str, ...]) -> tuple[str, ...]:
    """Return ``argv`` with a leading ``nucleus <command>`` run from the checkout.

    The dev checkout is ahead of any installed binary, and no shell forwarder
    remains, so the provider runs the checkout's own entry point. The argv is the
    shared command driver, which names the checkout's ``src``, because a store
    bundle conveys its packages inside its own body and a ``-m nucleus`` child
    cannot import them there.
    """
    if len(argv) < 2 or argv[0] != "nucleus":
        return argv
    return (
        *command_argv(context.repo_root / "src", argv[1]),
        *argv[2:],
    )


def _first_service_with_endpoints(context: StepContext) -> str | None:
    """Return a service that answers ``--list-endpoints``, or ``None``.

    A listing that fails yields no candidates, which is what the shell's
    ``|| true`` did; the probe's failure is the selection signal. Both run
    ``nucleus svc`` from this checkout, since ``scripts/svc.sh`` is gone and the
    completion provider names the same command.
    """
    source = context.repo_root / "src"
    listing = process.run(
        command_argv(source, "svc", "--list-services"),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    if not listing.ok:
        return None
    for name in listing.stdout.splitlines():
        if not name:
            continue
        probe = process.run(
            command_argv(source, "svc", "endpoint", "--list-endpoints", name),
            cwd=context.repo_root,
            env=context.environment(),
            timeout=context.remaining(),
            check=False,
            new_session=True,
        )
        if probe.ok:
            return name
    return None


def _provider_commands(text: str) -> tuple[str, ...]:
    """Return the provider commands a completion body wires, deduplicated."""
    found: set[str] = set()
    for line in text.splitlines():
        matches = list(_CALL_PROGRAM.finditer(line))
        if matches:
            found.add(line[matches[-1].end() :])
    return tuple(sorted(found))


def _drift(context: StepContext) -> bool:
    """Compare every app's help flags with its spec flags and its pwsh parameters."""
    started = time.monotonic()
    spec_path = context.repo_root / _SPEC
    if not spec_path.is_file():
        report.print_step_error(context, f"nucleus CLI spec not found: {spec_path}")
        return False
    try:
        errors = _drift_errors(context, jsonio.read(spec_path))
    except (OSError, ValueError) as error:
        report.print_step_error(context, str(error))
        return False
    if errors:
        for line in errors:
            report.print_step_error(context, line)
        report.print_step_error(context, "help/spec drift detected")
        return False
    _say_phase(context, "help/spec drift", started)
    return True


def _drift_errors(context: StepContext, spec: JSON) -> tuple[str, ...]:
    """Return every help/spec mismatch, empty when the two agree."""
    body = _object(spec)
    if body is None:
        return ("CLI spec is not a JSON object",)
    errors: list[str] = []
    for entry in _array(body.get("apps")):
        app = _object(entry)
        if app is None:
            continue
        name = app.get("name")
        if isinstance(name, str) and name:
            errors.extend(_app_drift(context, name, app))
    return tuple(errors)


def _app_drift(context: StepContext, name: str, app: Mapping[str, JSON]) -> list[str]:
    """Return the mismatches for one app against its own help source.

    A PowerShell twin is reflected even when the POSIX help exists, because the
    spec's Windows flags must be bindable parameters there too.
    """
    posix = _spec_flags(app, "posix")
    windows = _spec_flags(app, "windows")
    windows_globals: set[str] = set()
    _flag_longs(app.get("globalFlags"), "windows", windows_globals)
    help_path = _posix_shim(context, name)
    ps1 = _resolve_script(context.repo_root, name, "ps1")
    bash_error: str | None = None
    if help_path is not None:
        completed = process.run(
            ("bash", str(help_path), "--help"),
            cwd=context.repo_root,
            env=context.environment(),
            timeout=context.remaining(),
            check=False,
            new_session=True,
        )
        if completed.ok:
            found = _extract_long_flags(completed.stdout + "\n" + completed.stderr)
            errors = [
                f"{name}: help flag {flag} missing from spec"
                for flag in sorted(found - posix)
            ]
            errors += [
                f"{name}: spec flag {flag} missing from help"
                for flag in sorted(posix - found)
            ]
            if ps1 is not None:
                errors.extend(
                    _reflection_errors(context, name, ps1, windows, windows_globals)
                )
            return errors
        bash_error = (completed.stdout + "\n" + completed.stderr).strip()
    if ps1 is not None:
        return _reflection_errors(context, name, ps1, windows, windows_globals)
    if bash_error is not None:
        return [f"{name}: --help failed (exit non-zero): {bash_error}"]
    # WHY the python entry point is the last source: a command whose shim was
    # retired has no script to read, and its help is the only implementation
    # left, so there is no path to report. A name with no package either really
    # has no help source, which is its own error.
    package = f"src/nucleus_{name.replace('-', '_')}"
    if not (context.repo_root / package).is_dir():
        return [
            (
                f"{name}: help source not found: no scripts/{name}.sh, "
                f"scripts/{name}.ps1, or {package}"
            )
        ]
    return _python_flag_errors(context, name, posix | windows)


def _posix_shim(context: StepContext, name: str) -> Path | None:
    """Return ``name``'s POSIX shim when this host can run it, or ``None``.

    WHY the host decides alone: ``scripts/<name>.sh`` is a POSIX entry point,
    and this repository runs bash on the two POSIX hosts and never on Windows.
    A ``bash`` found on Windows is the WSL launcher, whose answer to ``--help``
    is its own "no installed distributions" error rather than the command's, so
    the shim is no help source there and the Python entry point is.
    """
    if current_host() is Host.WINDOWS:
        return None
    return _resolve_script(context.repo_root, name, "sh")


def _resolve_script(root: Path, name: str, extension: str) -> Path | None:
    """Return ``name``'s script under ``scripts/``, or ``None`` when it is gone.

    Only a file the tree holds is a help source, so absence is ``None`` rather
    than a path the caller would report as if it were there.
    """
    script = root / "scripts" / f"{name}.{extension}"
    return script if script.exists() else None


def _extract_long_flags(text: str) -> set[str]:
    """Return every ``--long`` flag a help text advertises."""
    found: set[str] = set()
    for line in text.splitlines():
        if re.match(r"^(usage|Usage):", line):
            # Usage bracket groups, including nested [=<...>].
            for group in re.findall(r"\[([^\]]*(?:\[[^\]]*\][^\]]*)*)\]", line):
                found.update(re.findall(r"--[a-z0-9][a-z0-9-]*", group))
        match = re.match(
            r"^[ \t]*((?:-|--)[a-z0-9][a-z0-9-]*"
            r"(?:\s*[|,]\s*(?:-|--)[a-z0-9][a-z0-9-]*)*)",
            line,
        )
        if match:
            found.update(re.findall(r"--[a-z0-9][a-z0-9-]*", match.group(1)))
    return found


def _spec_flag_applies(flag: Mapping[str, JSON], platform: str) -> bool:
    """Return whether ``flag`` is declared for ``platform``, or for every platform."""
    platforms = flag.get("platforms")
    if platforms is None:
        return True
    if not isinstance(platforms, list) or not platforms:
        return True
    return platform in platforms


def _spec_flags(app: Mapping[str, JSON], platform: str) -> set[str]:
    """Return every spec long flag ``app`` declares for ``platform``."""
    found: set[str] = set()
    _flag_longs(app.get("globalFlags"), platform, found)
    for subcommand in _array(app.get("subcommands")):
        body = _object(subcommand)
        if body is not None:
            _flag_longs(body.get("flags"), platform, found)
    return found


def _flag_longs(entries: JSON, platform: str, found: set[str]) -> None:
    """Add the long spellings ``entries`` declares for ``platform`` to ``found``."""
    for entry in _array(entries):
        flag = _object(entry)
        if flag is None:
            continue
        long = flag.get("long")
        if isinstance(long, str) and long and _spec_flag_applies(flag, platform):
            found.add(long)


def _reflection_errors(
    context: StepContext,
    name: str,
    ps1: Path,
    flags: set[str],
    globals_only: set[str] | None = None,
) -> list[str]:
    """Return the spec flags a PowerShell twin does not bind as parameters."""
    try:
        tokens, count = _declared_tokens(context, ps1)
    except _ReflectionError as error:
        return [f"{name}: pwsh reflection failed: {error}"]
    if count == 0:
        # WHY Python answers instead: a .ps1 that declares no parameters is a
        # handover shim, so the flags the spec promises are the Python command's
        # to bind, and asking PowerShell about them would only ask about a file
        # that decides nothing.
        # WHY globals only: a subcommand flag belongs to a verb the shim hands
        # over wholesale, and the Python command's own help is where that verb
        # answers for it.
        return _python_flag_errors(
            context, name, flags if globals_only is None else globals_only
        )
    return [
        f"{name}: spec flag {flag} not bindable in pwsh (missing declared "
        "parameter/alias)"
        for flag in sorted(flags)
        if _norm(flag) not in tokens
    ]


def _python_flag_errors(context: StepContext, name: str, flags: set[str]) -> list[str]:
    """Return the spec flags a handover shim's Python command does not accept."""
    completed = process.run(
        command_argv(context.repo_root / "src", name, "--help"),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    if not completed.ok:
        return [f"{name}: --help failed through the python entry point"]
    return [
        f"{name}: spec flag {flag} not accepted by the python command"
        for flag in sorted(flags)
        if flag not in completed.stdout
    ]


def _declared_tokens(context: StepContext, ps1: Path) -> tuple[set[str], int]:
    """Return the parameter names and aliases ``ps1`` binds, with the count.

    WHY reflection: ``Get-Command`` is the bindability contract, so source text
    is not evidence that a flag reaches the parameter binder.
    """
    if shutil.which("pwsh") is None:
        raise _ReflectionError("pwsh is required for pwsh bindability reflection")
    quoted = str(ps1).replace("'", "''")
    command = (
        "$c=Get-Command -Name '"
        + quoted
        + "' -ErrorAction Stop; "
        + "@($c.Parameters.GetEnumerator() | ForEach-Object { "
        + "[pscustomobject]@{name=$_.Key; aliases=@($_.Value.Aliases)} }) | "
        + "ConvertTo-Json -Compress -Depth 4"
    )
    completed = process.run(
        ("pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    if not completed.ok:
        raise _ReflectionError((completed.stdout + "\n" + completed.stderr).strip())
    return _tokens(completed.stdout)


def _tokens(raw_text: str) -> tuple[set[str], int]:
    """Return the parameter tokens and their count from the reflection's JSON."""
    raw = raw_text.strip()
    if not raw or raw == "null":
        document: JSON = None
    else:
        try:
            document = jsonio.loads(raw, source="pwsh reflection")
        except ValueError as error:
            raise _ReflectionError(str(error)) from error
    items = _reflected_items(document)
    tokens: set[str] = set()
    for item in items:
        body = _object(item)
        if body is None:
            continue
        name = body.get("name")
        if isinstance(name, str) and name:
            tokens.add(_norm(name))
        aliases = body.get("aliases")
        if isinstance(aliases, str) and aliases:
            tokens.add(_norm(aliases))
        elif isinstance(aliases, Sequence) and not isinstance(aliases, str):
            for alias in aliases:
                if isinstance(alias, str) and alias:
                    tokens.add(_norm(alias))
    return tokens, len(items)


def _reflected_items(document: JSON) -> tuple[JSON, ...]:
    """Return the reflection's parameter entries, one object or a list of them."""
    if document is None:
        return ()
    if isinstance(document, Mapping):
        return (document,)
    return _array(document)


def _norm(text: str) -> str:
    """Return ``text`` as the reflection's parameter comparison spells it."""
    return text.replace("-", "").lower()


def _say_phase(context: StepContext, label: str, started: float) -> None:
    """Report one successful phase and how long it took."""
    report.print_step_message(
        context, f"completions-fresh: {label}: {_duration(started)}"
    )


def _duration(started: float) -> str:
    """Return the elapsed seconds in the shell's ``S.mmm s`` shape."""
    return f"{time.monotonic() - started:.3f} s"


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, JSON]", value)


def _array(value: JSON) -> tuple[JSON, ...]:
    """Return ``value`` as a tuple of elements, empty when it is not a sequence."""
    if not isinstance(value, Sequence) or isinstance(value, str):
        return ()
    # WHY the cast: narrowing the recursive `JSON` alias's `Sequence` member
    # drops its type argument, so name the shape the `isinstance` just proved.
    return tuple(cast("Sequence[JSON]", value))
