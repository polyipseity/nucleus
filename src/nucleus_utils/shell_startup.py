"""Python handlers behind the minimal zsh startup shim.

The zsh initialization template only performs unavoidable zsh setup: history
options, completion loading, hook registration, and one-line wrapper
trampolines. Every decision those wrappers rely on lives in these
``nucleus utils shell`` verbs so the shell carries no second implementation and
no generated script text.
"""

import hashlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import BinaryIO, TextIO, cast

from nucleus.core import stream
from nucleus_macos import icloud_hooks
from nucleus_utils import usage

"""Public API of this module."""
__all__ = (
    "Export",
    "ScrubResult",
    "Unset",
    "encode_actions",
    "run_zsh_agent_session",
    "run_zsh_hook",
    "run_zsh_mkdir",
    "run_zsh_run_command",
    "run_zsh_scrub_env",
    "scrub_environment",
    "zsh_hook",
)

"""The label every shell command line carries."""
_LABEL = "shell"

"""The store prefix the stale-path check inspects."""
_STORE_ROOT = "/nix/store/"

"""The store directory used for bare-entry existence checks."""
_STORE_DIRECTORY = "/nix/store"

"""A Nix store path's first segment carries a 32-character hash."""
_STORE_HASH = re.compile(r"[0-9a-z]{32}(?:[-.].*)?")

"""Nix base32 excludes e, so this 32-character hash never names a real store path."""
_PLACEHOLDER_STORE_HASH = "e" * 32

"""Characters that end the store path candidate inside a scalar value."""
_SCALAR_DELIMITER = re.compile(r'[\s:"()]')

"""Environment variable names that must be valid shell identifiers."""
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

"""Exported colon-separated variables whose dead components are dropped."""
_COLON_VARIABLES: tuple[str, ...] = (
    "PATH",
    "MANPATH",
    "LD_LIBRARY_PATH",
    "CPATH",
    "C_INCLUDE_PATH",
    "CPLUS_INCLUDE_PATH",
    "OBJC_INCLUDE_PATH",
    "LIBRARY_PATH",
    "PKG_CONFIG_PATH",
    "PYTHONPATH",
    "PERL5LIB",
    "TERMINFO_DIRS",
)

"""Colon-separated variables that are never inspected as scalars."""
_COLON_VARIABLE_SET = frozenset(_COLON_VARIABLES)

"""Toolchain variables whose stale paths mean apply must reconverge them."""
_TOOLCHAIN_VARIABLES = frozenset(
    {
        "CC",
        "CXX",
        "LD",
        "DEVELOPER_DIR",
        "SDKROOT",
        "LIBRARY_PATH",
        "NIX_SSL_CERT_FILE",
        "CMAKE_C_COMPILER_LAUNCHER",
        "CMAKE_CXX_COMPILER_LAUNCHER",
    }
)

"""zsh special, tied, or readonly parameters that scalar scrubbing skips.

zsh refuses writes or unsets on these parameters, or keeps them tied to
another parameter, so the scalar pass leaves them alone.
"""
_UNTOUCHABLE_SCALARS = frozenset(
    {
        "ARGC",
        "ARGV",
        "CDPATH",
        "COLUMNS",
        "EGID",
        "EUID",
        "FIGNORE",
        "FPATH",
        "FUNCNEST",
        "GID",
        "HISTCHARS",
        "HISTCMD",
        "HISTSIZE",
        "HOME",
        "IFS",
        "KEYBOARD_HACK",
        "LANG",
        "LINES",
        "LINENO",
        "MAILPATH",
        "MANPATH",
        "MODULE_PATH",
        "NULLCMD",
        "OPTARG",
        "OPTIND",
        "PATH",
        "PPID",
        "PROMPT",
        "PROMPT2",
        "PROMPT3",
        "PROMPT4",
        "PS1",
        "PS2",
        "PS3",
        "PS4",
        "PSVAR",
        "RANDOM",
        "READNULLCMD",
        "SAVEHIST",
        "SECONDS",
        "SHLVL",
        "SPROMPT",
        "TERM",
        "TERMINFO_DIRS",
        "TRY_BLOCK_ERROR",
        "TRY_BLOCK_INTERRUPT",
        "TTYIDLE",
        "UID",
        "USERNAME",
        "WATCH",
        "WORDCHARS",
        "ZSH_EVAL_CONTEXT",
        "ZSH_SUBSHELL",
        "aliases",
        "argv",
        "builtins",
        "cdpath",
        "commands",
        "dirstack",
        "dis_aliases",
        "dis_builtins",
        "dis_functions",
        "dis_functions_source",
        "dis_galiases",
        "dis_patchars",
        "dis_reswords",
        "dis_saliases",
        "fignore",
        "fpath",
        "funcfiletrace",
        "funcsourcetrace",
        "funcstack",
        "functions",
        "functions_source",
        "functrace",
        "galiases",
        "histchars",
        "history",
        "historywords",
        "jobdirs",
        "jobstates",
        "jobtexts",
        "keymaps",
        "mailpath",
        "manpath",
        "module_path",
        "nameddirs",
        "options",
        "parameters",
        "patchars",
        "path",
        "pipestatus",
        "prompt",
        "psvar",
        "reswords",
        "saliases",
        "status",
        "termcap",
        "terminfo",
        "userdirs",
        "usergroups",
        "watch",
        "widgets",
        "zsh_eval_context",
        "zsh_scheduled_events",
    }
)

"""Report prefix for stale store-path messages."""
_STALE_PREFIX = "this shell inherited nix store paths that no longer exist; dropped: "

"""Remedy printed when a dead path belongs to the devShell."""
_DEVSHELL_REMEDY = (
    "those devShell tools are gone; re-enter the devShell "
    "(direnv reload, or exit and re-enter) to restore them."
)

"""Remedy printed when a dead path belongs to a managed toolchain variable."""
_TOOLCHAIN_REMEDY = (
    "toolchain paths are stale; run nucleus apply to converge stable symlinks."
)

"""Error printed when system-wide Python is invoked outside a scope."""
_PYTHON_BAN = (
    "shell: error: system-wide Python is banned to prevent accidental modifications.\n"
    "         Use one of these approaches instead:\n"
    "         - nix develop     (activate project devShell with scoped Python)\n"
    "         - uv run <cmd>    (run Python via uv package manager)\n"
    "         - uv venv         (create per-project venv managed by uv)\n"
    "         - ./venv/bin/python (use pre-existing project venv)\n"
)

"""Error printed when system-wide pip is invoked outside a scope."""
_PIP_BAN = (
    "shell: error: system-wide pip is banned to prevent breaking system dependencies.\n"
    "         Use one of these approaches instead:\n"
    "         - nix develop     (activate project devShell with scoped Python+pip)\n"
    "         - uv pip install  (use uv to manage project dependencies)\n"
    "         - uv venv         (create per-project venv managed by uv)\n"
    "         - ./venv/bin/pip  (use pre-existing project venv)\n"
)

"""Error printed when srt is unavailable for the pi wrapper."""
_SRT_REQUIRED = (
    "error: srt (sandbox-runtime) is required but not installed. "
    "Run 'nucleus apply' to install it.\n"
)

"""NODE_OPTIONS flag scoped to the srt-wrapped pi process."""
_NODE_OPTIONS_FLAG = "--network-family-autoselection-attempt-timeout=10000"

"""Warnings printed when a managed dev tool and its default copy are absent."""
_DEV_TOOL_WARNINGS: Mapping[str, str] = MappingProxyType(
    {
        "bun": (
            "shell: warning: managed bun is unavailable right now.\n"
            "         For development, use one of these managed entrypoints:\n"
            "         - Enter a project directory with .envrc "
            "(direnv auto-loads the devShell)\n"
            "         - Or use the user-scoped default toolchain installed by "
            "nucleus apply\n"
            "         Shell shortcuts -n* (bun) also work inside a devShell.\n"
        ),
        "cargo": (
            "shell: warning: managed cargo is unavailable right now.\n"
            "         For Rust development, use one of these managed entrypoints:\n"
            "         - Enter a project directory with .envrc "
            "(direnv auto-loads the devShell)\n"
            "         - Or add a rust-toolchain.toml file to this directory\n"
        ),
        "rustc": (
            "shell: warning: managed rustc is unavailable right now.\n"
            "         For Rust development, use one of these managed entrypoints:\n"
            "         - Enter a project directory with .envrc "
            "(direnv auto-loads the devShell)\n"
            "         - Or add a rust-toolchain.toml file to this directory\n"
        ),
        "uv": (
            "shell: warning: managed uv is unavailable right now.\n"
            "         For Python development, use one of these managed entrypoints:\n"
            "         - Enter a project directory with .envrc "
            "(direnv auto-loads the devShell)\n"
            "         - Or use the user-scoped default toolchain installed by "
            "nucleus apply\n"
        ),
    }
)

"""Dev tools dispatched through the managed-dev-tool path."""
_MANAGED_DEV_TOOLS = frozenset({"bun", "cargo", "rustc", "uv"})

"""Managed dev tools that use a rust-toolchain.toml file in the cwd."""
_RUST_TOOLCHAIN_TOOLS = frozenset({"cargo", "rustc"})

"""Banned commands and their exact stderr messages."""
_BANNED_COMMANDS: Mapping[str, str] = MappingProxyType(
    {
        "npm": (
            "shell: error: system-wide npm is not used in this environment.\n"
            "         Use bun equivalents instead:\n"
            "         - bun install     (install packages)\n"
            "         - bun add <pkg>   (add a dependency)\n"
            "         - bun x <cmd>     (run one-shot package commands, replaces npx)\n"
            "         - bun run         (run package.json scripts)\n"
            "         Shell shortcuts -n* (bun) also work.\n"
        ),
        "npx": (
            "shell: error: system-wide npx is not used in this environment.\n"
            "         Use bun x <cmd> for one-shot package execution instead.\n"
        ),
        "node": (
            "shell: error: system-wide Node.js is not used in this environment.\n"
            "         Use bun as the JavaScript runtime instead:\n"
            "         - bun <script>   (run a script)\n"
            "         - bun run        (run package.json scripts)\n"
        ),
        "corepack": (
            "shell: error: corepack is not used in this environment.\n"
            "         Use bun for package management instead.\n"
        ),
        "rm": "shell: error: rm is disabled. Use safe-rm or rip2 instead.\n",
        "del": "shell: error: del is disabled. Use safe-rm or rip2 instead.\n",
        "rd": "shell: error: rd is disabled. Use safe-rm or rip2 instead.\n",
        "rmdir": "shell: error: rmdir is disabled. Use safe-rm or rip2 instead.\n",
        "erase": "shell: error: erase is disabled. Use safe-rm or rip2 instead.\n",
        "ri": "shell: error: ri is disabled. Use safe-rm or rip2 instead.\n",
        "unlink": "shell: error: unlink is disabled. Use safe-rm or rip2 instead.\n",
        "shred": "shell: error: shred is disabled. Use safe-rm or rip2 instead.\n",
    }
)

"""Events the zsh hook verb accepts."""
_HOOK_EVENTS = frozenset({"startup", "chpwd", "precmd"})

"""Signature shared by zsh hook handlers."""
type HookHandler = Callable[[str, Path, str], None]


@dataclass(frozen=True, slots=True)
class Unset:
    """Unset one inherited environment variable."""

    name: str


@dataclass(frozen=True, slots=True)
class Export:
    """Replace one inherited environment variable with a filtered value."""

    name: str
    value: str


"""One published environment action."""
type EnvironmentAction = Unset | Export


@dataclass(frozen=True, slots=True)
class ScrubResult:
    """Actions and stderr lines produced by one environment scrub."""

    actions: tuple[EnvironmentAction, ...]
    messages: tuple[str, ...]


def _path_exists(path: Path) -> bool:
    """Return whether a host path exists, following symlinks as a shell test does."""
    return path.exists()


def _component_is_dead(component: str, path_exists: Callable[[Path], bool]) -> bool:
    """Return whether a colon-list component is a missing hashed store path."""
    if not component.startswith(_STORE_ROOT):
        return False
    head = component[len(_STORE_ROOT) :].split("/", 1)[0]
    if _STORE_HASH.fullmatch(head) is None:
        return False
    if head[:32] == _PLACEHOLDER_STORE_HASH:
        return False
    return not path_exists(Path(component))


def _scalar_drop(value: str, path_exists: Callable[[Path], bool]) -> str | None:
    """Return the first dead scalar store candidate in a value, if any."""
    remaining = value
    while _STORE_ROOT in remaining:
        _, _, remaining = remaining.partition(_STORE_ROOT)
        delimiter = _SCALAR_DELIMITER.search(remaining)
        tail = remaining[: delimiter.start()] if delimiter is not None else remaining
        candidate = _STORE_ROOT + tail
        head = tail.split("/", 1)[0]
        if _STORE_HASH.fullmatch(head) is None:
            continue
        if head[:32] == _PLACEHOLDER_STORE_HASH:
            continue
        bare = Path(f"{_STORE_DIRECTORY}/{head}")
        if path_exists(bare):
            continue
        return candidate
    return None


def scrub_environment(
    environment: Mapping[str, str],
    path_exists: Callable[[Path], bool] = _path_exists,
) -> ScrubResult:
    """Compute zsh environment repairs for store paths that no longer exist."""
    actions: list[EnvironmentAction] = []
    dropped: list[str] = []
    nix_dropped = False
    toolchain_dropped = False

    for name in _COLON_VARIABLES:
        raw = environment.get(name)
        if raw is None or raw == "":
            continue
        kept: list[str] = []
        seen: set[str] = set()
        dropped_count = 0
        total = 0
        for component in raw.split(":"):
            total += 1
            if _component_is_dead(component, path_exists):
                dropped_count += 1
                continue
            if not component:
                kept.append("")
            elif component not in seen:
                seen.add(component)
                kept.append(component)
        if dropped_count == 0:
            continue
        actions.append(Export(name=name, value=":".join(kept)))
        dropped.append(f"{name} ({dropped_count} of {total} entries)")
        if name.startswith("NIX_"):
            nix_dropped = True
        if name in _TOOLCHAIN_VARIABLES:
            toolchain_dropped = True

    for name in sorted(environment):
        if _IDENTIFIER.fullmatch(name) is None:
            continue
        if name.startswith(("__nucleus_", "__nuc_")):
            continue
        if name == "_" or name == "parameters":
            continue
        if name in _COLON_VARIABLE_SET or name in _UNTOUCHABLE_SCALARS:
            continue
        value = environment[name]
        if _STORE_ROOT not in value:
            continue
        candidate = _scalar_drop(value, path_exists)
        if candidate is None:
            continue
        actions.append(Unset(name=name))
        dropped.append(f"{name}={candidate}")
        if name.startswith("NIX_"):
            nix_dropped = True
        if name in _TOOLCHAIN_VARIABLES:
            toolchain_dropped = True

    messages: list[str] = []
    if dropped:
        messages.append(f"{_STALE_PREFIX}{', '.join(dropped)}")
        if nix_dropped:
            messages.append(_DEVSHELL_REMEDY)
        if toolchain_dropped:
            messages.append(_TOOLCHAIN_REMEDY)
    return ScrubResult(actions=tuple(actions), messages=tuple(messages))


def encode_actions(actions: Sequence[EnvironmentAction]) -> str:
    """Encode actions for the zsh shim's NUL-delimited action protocol."""
    chunks: list[str] = []
    for action in actions:
        if isinstance(action, Unset):
            chunks.append(f"unset\x00{action.name}\x00")
        else:
            chunks.append(f"export\x00{action.name}\x00{action.value}\x00")
    return "".join(chunks)


def _write_stream(stream: TextIO, text: str) -> None:
    """Write UTF-8 text to a stream, preserving unencodable path bytes."""
    buffer = getattr(stream, "buffer", None)
    if buffer is None:
        stream.write(text)
        return
    cast("BinaryIO", buffer).write(text.encode("utf-8", errors="surrogateescape"))


def run_zsh_scrub_env(args: tuple[str, ...]) -> int:
    """Handle ``zsh-scrub-env``: emit repairs and print the report on stderr."""
    if args:
        return _refuse()
    result = scrub_environment(os.environ)
    _write_stream(sys.stdout, encode_actions(result.actions))
    for line in result.messages:
        _write_stream(sys.stderr, f"{line}\n")
    return 0


def _shell_session_id() -> str:
    """Return the parent login shell process id used as the hook session key."""
    return str(os.getppid())


def _session_directory(session: str) -> Path:
    """Return the per-session directory holding hook memo files."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = (
        Path(runtime)
        if runtime is not None and runtime != ""
        else Path(tempfile.gettempdir())
    )
    user = os.getuid() if hasattr(os, "getuid") else 0
    return base / f"nucleus-zsh-{user}-{session}"


def _status(returncode: int) -> int:
    """Convert a child return code to the status a shell observes."""
    return 128 - returncode if returncode < 0 else returncode


def _spawn(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run argv with inherited streams and return its shell exit status."""
    try:
        completed = stream.run(
            argv,
            display=stream.Display.LIVE,
            label=_LABEL,
            cwd=cwd,
            env=env,
            unset_env=(
                ()
                if env is None
                else tuple(name for name in os.environ if name not in env)
            ),
            check=False,
            stdio=stream.Stdio.INHERIT,
        )
    except FileNotFoundError:
        _write_stream(sys.stderr, f"{argv[0]}: command not found\n")
        return 127
    return _status(completed.returncode)


def _resolved_command(name: str) -> tuple[str | None, bool]:
    """Resolve a PATH command and report whether it points into the store."""
    executable = shutil.which(name)
    if executable is None:
        return None, False
    resolved = Path(executable).resolve(strict=False).as_posix()
    return executable, executable.startswith(_STORE_ROOT) or resolved.startswith(
        _STORE_ROOT
    )


def _spawn_if_found(name: str, executable: str | None, args: Sequence[str]) -> int:
    """Run a resolved command, or report the shell-style not-found status."""
    if executable is None:
        _write_stream(sys.stderr, f"{name}: command not found\n")
        return 127
    return _spawn((executable, *args))


def _python_scope_active() -> bool:
    """Return whether a virtualenv or conda environment scopes Python and pip."""
    return bool(os.environ.get("VIRTUAL_ENV")) or bool(os.environ.get("CONDA_PREFIX"))


def _run_python_command(name: str, args: Sequence[str]) -> int:
    """Run python or python3 under scope or nix store rules, else ban it."""
    executable, in_store = _resolved_command(name)
    if _python_scope_active() or in_store:
        return _spawn_if_found(name, executable, args)
    if name == "python3":
        return _run_python_command("python", args)
    _write_stream(sys.stderr, _PYTHON_BAN)
    return 1


def _run_pip_command(name: str, args: Sequence[str]) -> int:
    """Run pip or pip3 under an active Python scope, else ban it."""
    if _python_scope_active():
        return _spawn_if_found(name, shutil.which(name), args)
    if name == "pip3":
        return _run_pip_command("pip", args)
    _write_stream(sys.stderr, _PIP_BAN)
    return 1


def _run_managed_dev_tool(
    name: str, default_dev_tools: Path, args: Sequence[str]
) -> int:
    """Run a system-install-only dev tool through its allowed entrypoints."""
    if os.environ.get("DIRENV_DIR", "") != "":
        executable = shutil.which(name)
        if executable is not None:
            return _spawn((executable, *args))
    if name in _RUST_TOOLCHAIN_TOOLS and (Path.cwd() / "rust-toolchain.toml").is_file():
        executable = shutil.which(name)
        if executable is not None:
            return _spawn((executable, *args))
    fallback = default_dev_tools / "bin" / name
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return _spawn((str(fallback), *args))
    return 127


def _run_pi(args: Sequence[str]) -> int:
    """Run pi wrapped in srt with the process-scoped NODE_OPTIONS flag."""
    srt = shutil.which("srt")
    if srt is None:
        _write_stream(sys.stderr, _SRT_REQUIRED)
        return 1
    env = dict(os.environ)
    previous = env.get("NODE_OPTIONS", "")
    env["NODE_OPTIONS"] = (
        f"{previous} {_NODE_OPTIONS_FLAG}" if previous else _NODE_OPTIONS_FLAG
    )
    return _spawn((srt, "command", "pi", "--", *args), env=env)


def _run_pi_unrestricted(args: Sequence[str]) -> int:
    """Run the PATH-resolved pi application outside the sandbox."""
    executable = shutil.which("pi")
    if executable is None:
        _write_stream(sys.stderr, "pi: command not found\n")
        return 127
    return _spawn((executable, *args))


def _run_wrapper_command(name: str, default_dev_tools: str, args: Sequence[str]) -> int:
    """Dispatch one named zsh wrapper command to its handler."""
    if name in ("python", "python3"):
        return _run_python_command(name, args)
    if name in ("pip", "pip3"):
        return _run_pip_command(name, args)
    if name in _MANAGED_DEV_TOOLS:
        status = _run_managed_dev_tool(name, Path(default_dev_tools), args)
        if status != 127:
            return status
        _write_stream(sys.stderr, _DEV_TOOL_WARNINGS[name])
        return 1
    if name == "pi":
        return _run_pi(args)
    if name == "pi-unrestricted":
        return _run_pi_unrestricted(args)
    banned = _BANNED_COMMANDS.get(name)
    if banned is not None:
        _write_stream(sys.stderr, banned)
        return 1
    _write_stream(sys.stderr, f"shell: error: unknown wrapper command: {name}\n")
    return 1


def run_zsh_run_command(args: tuple[str, ...]) -> int:
    """Handle ``zsh-run-command <name> <default-dev-tools> [args...]``."""
    if len(args) < 2 or not args[0] or not args[1]:
        return _refuse()
    return _run_wrapper_command(args[0], args[1], args[2:])


def _prek_hook(event: str, pwd: Path, session: str) -> None:
    """Install prek hooks once per repository per shell session."""
    if event not in ("startup", "chpwd"):
        return
    git = shutil.which("git")
    if git is None:
        return
    prek = shutil.which("prek")
    if prek is None:
        return
    probe = stream.run(
        (git, "-C", str(pwd), "rev-parse", "--show-toplevel"),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if probe.returncode != 0:
        return
    repo_root = probe.stdout.rstrip("\r\n")
    if not repo_root:
        return
    if not (Path(repo_root) / "prek.toml").is_file():
        return
    session_dir = _session_directory(session)
    key = hashlib.sha256(
        repo_root.encode("utf-8", errors="surrogateescape")
    ).hexdigest()
    in_progress = session_dir / f"prek-in-progress-{key}"
    checked = session_dir / f"prek-checked-{key}"
    if in_progress.exists() or checked.exists():
        return
    session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        in_progress.touch()
        completed = stream.run(
            (prek, "install", "--quiet"),
            display=stream.Display.LIVE,
            label=_LABEL,
            cwd=Path(repo_root),
            check=False,
            stdio=stream.Stdio.INHERIT,
        )
        if completed.returncode == 0:
            checked.touch()
        else:
            status = _status(completed.returncode)
            _write_stream(
                sys.stderr,
                f"prek: error: failed to install hooks in {repo_root} (exit {status})\n",
            )
            checked.touch()
    finally:
        in_progress.unlink(missing_ok=True)


def _icloud_hook(event: str, pwd: Path, session: str) -> None:
    """Run the configured iCloud exclusion scan for one hook event."""
    del session
    icloud_hooks.run_hook(event, pwd)


"""Handlers invoked for each zsh hook event."""
_HOOK_HANDLERS: tuple[HookHandler, ...] = (_prek_hook, _icloud_hook)


def zsh_hook(event: str, pwd: Path, session: str) -> int:
    """Run every registered zsh hook handler for one event."""
    for handler in _HOOK_HANDLERS:
        handler(event, pwd, session)
    return 0


def run_zsh_hook(args: tuple[str, ...]) -> int:
    """Handle ``zsh-hook <event> <pwd>``."""
    if len(args) != 2 or args[0] not in _HOOK_EVENTS or not args[1]:
        return _refuse()
    return zsh_hook(args[0], Path(args[1]), session=_shell_session_id())


def run_zsh_mkdir(args: tuple[str, ...]) -> int:
    """Handle ``zsh-mkdir <cwd> [args...]``."""
    if not args or not args[0]:
        return _refuse()
    return icloud_hooks.run_mkdir(Path(args[0]), args[1:], _spawn)


def run_zsh_agent_session(args: tuple[str, ...]) -> int:
    """Handle ``zsh-agent-session <env-var-names> <devin-path>``."""
    if len(args) != 2:
        return _refuse()
    names, devin_path = args
    for name in names.split():
        if os.environ.get(name, "") != "":
            return 0
    if devin_path and Path(devin_path).exists():
        return 0
    return 1


def _refuse() -> int:
    """Print the shell-verb usage on stderr and return a usage error."""
    _write_stream(sys.stderr, usage.SHELL)
    return 1
