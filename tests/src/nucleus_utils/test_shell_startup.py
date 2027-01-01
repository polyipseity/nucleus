"""Tests for the Python handlers behind the minimal zsh startup shim."""

import hashlib
import importlib
import io
import os
import re
import select
import shlex
import signal
import subprocess
import sys
import time
import types
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal, NoReturn

import pytest

from nucleus import main as nucleus_main
from nucleus.core import identity as identity_module
from nucleus.core import process, stream
from nucleus.core.cli import Subcommand, render_help
from nucleus_logs import activity
from nucleus_utils import shell, shell_startup
from nucleus_utils.shell_startup import Export, ScrubResult, Unset
from nucleus_utils.spec import COMMAND_SPEC
from tests.scripts_support import require_tool
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""Repository root inferred from this test module's path."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The temporary log root name each test points ``NUCLEUS_LOG_DIR`` at."""
_LOG_DIR = "logs"

"""The plain shell log identity."""
_SHELL_PLAIN_IDENTITY = "shell-shell"

"""The plain shell log file name."""
_SHELL_PLAIN_LOG = "shell-shell.log"

"""The git hook plain log identity and file name."""
_GIT_HOOK_PLAIN_IDENTITY = "shell-git-hook-installation"

"""The git hook plain log file name."""
_GIT_HOOK_PLAIN_LOG = "shell-git-hook-installation.log"

"""The git hook event log identity."""
_GIT_HOOK_EVENT_IDENTITY = "shell-git-hook-installation.events"

"""The git hook event log file name."""
_GIT_HOOK_EVENT_LOG = "shell-git-hook-installation.events.log"

"""Runs of newlines normalized to one space in plain and terminal lines."""
_NEWLINE_RUN = re.compile(r"[\r\n]+")


@pytest.fixture(autouse=True)
def _isolated_logs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the USER activity log root at the test's temporary directory."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / _LOG_DIR))


"""The owner token every provisioned integration terminal line carries."""
_OWNER_TOKEN = "nucleus: "


def _terminal(expected: str) -> str:
    """Return the owned single-line terminal form of a multiline expectation."""
    return _OWNER_TOKEN + _NEWLINE_RUN.sub(" ", expected.rstrip("\n")) + "\n"


def _plain_records(
    tmp_path: Path, identity: str, log_name: str
) -> list[activity.PlainRecord]:
    """Decode every plain activity line written under ``log_name``."""
    path = tmp_path / _LOG_DIR / log_name
    if not path.exists():
        return []
    return [
        activity.decode_plain(identity, line, path=str(path), line_number=index)
        for index, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
    ]


def _event_records(
    tmp_path: Path, identity: str, log_name: str
) -> list[activity.ActivityRecord]:
    """Decode every structured activity line written under ``log_name``."""
    path = tmp_path / _LOG_DIR / log_name
    if not path.exists():
        return []
    return [
        activity.decode_line(identity, line, path=str(path), line_number=index)
        for index, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
    ]


"""A dead Nix store path with a valid 32-character hash."""
_DEAD_STORE = "/nix/store/" + "0" * 32 + "-dead"

"""A second dead Nix store path with a valid 32-character hash."""
_DEAD_OTHER = "/nix/store/" + "2" * 32 + "-other"

"""A live Nix store path with a valid 32-character hash."""
_LIVE_STORE = "/nix/store/" + "1" * 32 + "-live"

"""A Nix placeholder store path that never names a real store path."""
_PLACEHOLDER_STORE = "/nix/store/" + "e" * 32 + "-placeholder"

"""Exact wrapper trampolines the minimal zsh shim must keep."""
_EXPECTED_WRAPPERS = (
    "python",
    "python3",
    "pip",
    "pip3",
    "bun",
    "cargo",
    "rustc",
    "uv",
    "pi",
    "npm",
    "npx",
    "node",
    "corepack",
    "rm",
    "del",
    "rd",
    "rmdir",
    "erase",
    "ri",
    "unlink",
    "shred",
)

"""Messages blocked commands must print on stderr."""
_BANNED_EXPECTED: Mapping[str, str] = {
    "npm": (
        "shell integration: error: system-wide npm is not used in this environment.\n"
        "         Use bun equivalents instead:\n"
        "         - bun install     install packages\n"
        "         - bun add <pkg>   add a dependency\n"
        "         - bun x <cmd>     run one-shot package commands, replacing npx\n"
        "         - bun run         run package.json scripts\n"
        "         Shell shortcuts -n* for bun also work.\n"
    ),
    "npx": (
        "shell integration: error: system-wide npx is not used in this environment.\n"
        "         Use bun x <cmd> for one-shot package execution instead.\n"
    ),
    "node": (
        "shell integration: error: system-wide Node.js is not used in this environment.\n"
        "         Use bun as the JavaScript runtime instead:\n"
        "         - bun <script>   run a script\n"
        "         - bun run        run package.json scripts\n"
    ),
    "corepack": (
        "shell integration: error: corepack is not used in this environment.\n"
        "         Use bun for package management instead.\n"
    ),
    "rm": "shell integration: error: rm is disabled. Use safe-rm or rip2 instead.\n",
    "del": "shell integration: error: del is disabled. Use safe-rm or rip2 instead.\n",
    "rd": "shell integration: error: rd is disabled. Use safe-rm or rip2 instead.\n",
    "rmdir": "shell integration: error: rmdir is disabled. Use safe-rm or rip2 instead.\n",
    "erase": "shell integration: error: erase is disabled. Use safe-rm or rip2 instead.\n",
    "ri": "shell integration: error: ri is disabled. Use safe-rm or rip2 instead.\n",
    "unlink": "shell integration: error: unlink is disabled. Use safe-rm or rip2 instead.\n",
    "shred": "shell integration: error: shred is disabled. Use safe-rm or rip2 instead.\n",
}

"""Messages managed dev tools warn when unavailable."""
_DEV_TOOL_WARNINGS: Mapping[str, str] = {
    "bun": (
        "shell integration: warning: managed bun is unavailable right now.\n"
        "         For development, use one of these managed entrypoints:\n"
        "         - Enter a project directory with .envrc, "
        "direnv auto-loads the devShell\n"
        "         - Or use the user-scoped default toolchain installed by "
        "nucleus apply\n"
        "         Shell shortcuts -n* for bun also work inside a devShell.\n"
    ),
    "cargo": (
        "shell integration: warning: managed cargo is unavailable right now.\n"
        "         For Rust development, use one of these managed entrypoints:\n"
        "         - Enter a project directory with .envrc, "
        "direnv auto-loads the devShell\n"
        "         - Or add a rust-toolchain.toml file to this directory\n"
    ),
    "rustc": (
        "shell integration: warning: managed rustc is unavailable right now.\n"
        "         For Rust development, use one of these managed entrypoints:\n"
        "         - Enter a project directory with .envrc, "
        "direnv auto-loads the devShell\n"
        "         - Or add a rust-toolchain.toml file to this directory\n"
    ),
    "uv": (
        "shell integration: warning: managed uv is unavailable right now.\n"
        "         For Python development, use one of these managed entrypoints:\n"
        "         - Enter a project directory with .envrc, "
        "direnv auto-loads the devShell\n"
        "         - Or use the user-scoped default toolchain installed by "
        "nucleus apply\n"
    ),
}

"""Exact Python ban message."""
_PYTHON_BAN = (
    "shell integration: error: system-wide Python is banned to prevent accidental modifications.\n"
    "         Use one of these approaches instead:\n"
    "         - nix develop, activate project devShell with scoped Python\n"
    "         - uv run <cmd>, run Python via uv package manager\n"
    "         - uv venv, create per-project venv managed by uv\n"
    "         - ./venv/bin/python, use pre-existing project venv\n"
)

"""Exact pip ban message."""
_PIP_BAN = (
    "shell integration: error: system-wide pip is banned to prevent breaking system dependencies.\n"
    "         pip is allowed only with an active virtual environment, "
    "VIRTUAL_ENV or CONDA_PREFIX.\n"
    "         Use one of these approaches instead:\n"
    "         - uv pip install, use uv to manage project dependencies\n"
    "         - uv venv, create per-project venv managed by uv\n"
    "         - ./venv/bin/pip, use pre-existing project venv\n"
)

"""Exact error message when srt is absent."""
_SRT_REQUIRED = (
    "shell integration: error: srt, the sandbox runtime, is required but not installed. "
    "Run 'nucleus apply' to install it.\n"
)

"""The NODE_OPTIONS flag scoped to the srt-wrapped pi child."""
_NODE_OPTIONS_FLAG = "--network-family-autoselection-attempt-timeout=10000"


class ExecCalled(Exception):
    """Raised by the fake ``os.execve`` after recording one exec call."""

    def __init__(
        self, path: str, argv: tuple[str, ...], env: Mapping[str, str]
    ) -> None:
        """Store the recorded path, argument vector, and environment."""
        super().__init__(path)
        self.path = path
        self.argv = argv
        self.env = env


def _install_exec(
    monkeypatch: pytest.MonkeyPatch,
    *,
    raises: BaseException | None = None,
) -> list[tuple[str, tuple[str, ...], Mapping[str, str]]]:
    """Patch ``os.execve`` to record calls and raise ``ExecCalled`` or one error."""
    calls: list[tuple[str, tuple[str, ...], Mapping[str, str]]] = []

    def fake_execve(path: str, argv: Sequence[str], env: Mapping[str, str]) -> NoReturn:
        """Record one direct exec call and stop the handler."""
        recorded = (path, tuple(argv), dict(env))
        calls.append(recorded)
        if raises is not None:
            raise raises
        raise ExecCalled(path, tuple(argv), dict(env))

    monkeypatch.setattr(shell_startup.os, "execve", fake_execve)
    return calls


def _expect_exec(
    monkeypatch: pytest.MonkeyPatch,
    verb_args: tuple[str, ...],
) -> tuple[str, tuple[str, ...], Mapping[str, str]]:
    """Invoke a wrapper and return the recorded direct exec call."""
    _install_exec(monkeypatch)
    with pytest.raises(ExecCalled) as raised:
        invoke_utils(shell, verb_args)
    return raised.value.path, raised.value.argv, raised.value.env


def _patch_which(
    monkeypatch: pytest.MonkeyPatch, executables: Mapping[str, str | None]
) -> None:
    """Patch PATH lookups to return the configured executable for each name."""
    monkeypatch.setattr(
        shell_startup.shutil,
        "which",
        lambda name: (
            executables.get(name)
            if name in executables
            else (name if name.startswith("/") else None)
        ),
    )


def _repo_with_prek_config(tmp_path: Path) -> Path:
    """Create a repository directory that opted into prek hooks."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "prek.toml").write_text("[repos]\n", encoding="utf-8")
    return repo


def _session_key(repo: Path) -> str:
    """Return the hook session key for ``repo``."""
    return hashlib.sha256(
        str(repo).encode("utf-8", errors="surrogateescape")
    ).hexdigest()


def _hook_run(
    repo: Path,
    *,
    prek_returncode: int = 0,
    probe_returncode: int = 0,
    probe_stdout: str | None = None,
) -> Callable[..., process.Completed]:
    """Return a fake ``stream.run`` reporting the repository probe and install status."""

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record hook child calls and answer as git or prek."""
        argv_tuple = tuple(argv)
        if argv_tuple[0] == "/fake/git":
            return process.Completed(
                argv=argv_tuple,
                returncode=probe_returncode,
                stdout=(f"{repo}\n" if probe_stdout is None else probe_stdout),
                stderr="",
            )
        return process.Completed(
            argv=argv_tuple, returncode=prek_returncode, stdout="", stderr=""
        )

    return run


def _render_init_zsh() -> str:
    """Render init.zsh with sample token values matching default.nix."""
    text = (_REPO_ROOT / "src/nucleus_utils/shell/init.zsh").read_text(encoding="utf-8")
    replacements = {
        "__AGENT_ENV_VAR_NAMES__": "AGENT CLAUDE_CODE",
        "__AGENT_DEVIN_POSIX_PATH__": "/nonexistent-nucleus-devin",
        "__DEFAULT_DEV_TOOLS_PATH__": "/nix/store/default-dev-tools",
        "__MACOS_ICLOUD_HOOKS__": "",
    }
    for token, value in replacements.items():
        text = text.replace(token, value)
    return text


def test_scrub_removes_dead_scalar_with_report_and_devshell_remedy() -> None:
    """A dead NIX_CC scalar is unset and reports the devShell remedy."""
    result = shell_startup.scrub_environment(
        {"NIX_CC": f"{_DEAD_STORE}/bin/cc"}, lambda _path: False
    )

    assert result.actions == (Unset("NIX_CC"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist, dropped: "
            f"NIX_CC={_DEAD_STORE}/bin/cc"
        ),
        (
            "those devShell tools are gone, re-enter the devShell with direnv "
            "reload or by exiting and re-entering to restore them."
        ),
    )


def test_scrub_keeps_scalar_when_bare_store_entry_exists() -> None:
    """The bare store entry re-check leaves an existing directory untouched."""
    result = shell_startup.scrub_environment(
        {"NIX_CC": f"{_DEAD_STORE}/bin/cc"},
        lambda path: path.as_posix() == _DEAD_STORE,
    )

    assert result == ScrubResult(actions=(), messages=())


def test_scrub_scans_past_live_bare_entry_to_later_dead_path() -> None:
    """A live first candidate does not hide a later dead store path in the value."""
    result = shell_startup.scrub_environment(
        {"NIX_FLAGS": f"{_LIVE_STORE}/bin/cc:{_DEAD_STORE}/bin/ld"},
        lambda path: path.as_posix() == _LIVE_STORE,
    )

    assert result.actions == (Unset("NIX_FLAGS"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist, dropped: "
            f"NIX_FLAGS={_DEAD_STORE}/bin/ld"
        ),
        (
            "those devShell tools are gone, re-enter the devShell with direnv "
            "reload or by exiting and re-entering to restore them."
        ),
    )


def test_scrub_stops_scalar_candidate_at_delimiter() -> None:
    """The report candidate ends at whitespace, colon, quote, or parenthesis."""
    result = shell_startup.scrub_environment(
        {"NIX_CC": f'"{_DEAD_STORE}/bin/cc" trailing'},
        lambda _path: False,
    )

    assert result.actions == (Unset("NIX_CC"),)
    assert result.messages[0].endswith(f"dropped: NIX_CC={_DEAD_STORE}/bin/cc")


def test_scrub_ignores_non_hash_and_bare_store_values() -> None:
    """Non-hash store segments and a bare /nix/store value are left alone."""
    result = shell_startup.scrub_environment(
        {
            "NIX_A": "/nix/store/not-a-hash/bin/tool",
            "NIX_B": "/nix/store",
        },
        lambda _path: False,
    )

    assert result == ScrubResult(actions=(), messages=())


def test_scrub_keeps_nix_placeholder_colon_component() -> None:
    """A placeholder store path in PATH produces no action or message."""
    result = shell_startup.scrub_environment(
        {"PATH": f"/usr/bin:{_PLACEHOLDER_STORE}/bin"},
        lambda _path: False,
    )

    assert result == ScrubResult(actions=(), messages=())


def test_scrub_keeps_nix_placeholder_scalar_value() -> None:
    """A placeholder store path in a scalar variable produces no action or message."""
    result = shell_startup.scrub_environment(
        {"NIX_CFLAGS_COMPILE": f"-fmacro-prefix-map=/real={_PLACEHOLDER_STORE}"},
        lambda _path: False,
    )

    assert result == ScrubResult(actions=(), messages=())


def test_scrub_scans_past_nix_placeholder_to_later_dead_scalar() -> None:
    """A placeholder candidate does not hide a later dead store path in a scalar."""
    result = shell_startup.scrub_environment(
        {"NIX_CFLAGS_COMPILE": f"{_PLACEHOLDER_STORE}/a {_DEAD_STORE}/b"},
        lambda _path: False,
    )

    assert result.actions == (Unset("NIX_CFLAGS_COMPILE"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist, dropped: "
            f"NIX_CFLAGS_COMPILE={_DEAD_STORE}/b"
        ),
        (
            "those devShell tools are gone, re-enter the devShell with direnv "
            "reload or by exiting and re-entering to restore them."
        ),
    )


def test_scrub_leaves_special_and_internal_params_untouched() -> None:
    """Special, tied, internal, and invalid names are never unset."""
    dead = f"{_DEAD_STORE}/bin/tool"
    result = shell_startup.scrub_environment(
        {
            "HOME": dead,
            "LANG": dead,
            "TERM": dead,
            "SHLVL": dead,
            "FPATH": dead,
            "CDPATH": dead,
            "__nucleus_state": dead,
            "__nuc_state": dead,
            "_": dead,
            "parameters": dead,
            "not-valid-name": dead,
        },
        lambda _path: False,
    )

    assert result == ScrubResult(actions=(), messages=())


def test_scrub_filters_path_preserving_order_deduping_and_counting() -> None:
    """PATH drops dead entries, keeps first live order, and reports counts."""
    raw = f"/usr/bin:{_DEAD_STORE}/bin:/bin:/usr/bin:/bin:/usr/local/bin"
    result = shell_startup.scrub_environment({"PATH": raw}, lambda _path: False)

    assert result.actions == (Export("PATH", "/usr/bin:/bin:/usr/local/bin"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist, dropped: "
            "PATH, 1 of 6 entries"
        ),
    )


def test_scrub_preserves_empty_colon_entries_and_non_hash_store_components() -> None:
    """Empty entries and a non-hash store segment survive when another entry dies."""
    raw = f":/nix/store/not-a-hash/bin:{_DEAD_STORE}/bin:/usr/bin"
    result = shell_startup.scrub_environment({"PATH": raw}, lambda _path: False)

    assert result.actions == (Export("PATH", ":/nix/store/not-a-hash/bin:/usr/bin"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist, dropped: "
            "PATH, 1 of 4 entries"
        ),
    )


def test_scrub_leaves_colon_var_untouched_without_dead_component() -> None:
    """No dead component means no export and no deduplication."""
    result = shell_startup.scrub_environment(
        {"PATH": "/usr/bin:/bin:/usr/bin"}, lambda _path: False
    )

    assert result == ScrubResult(actions=(), messages=())


def test_scrub_reports_toolchain_remedy_without_devshell_remedy() -> None:
    """A dead LIBRARY_PATH component triggers only the toolchain remedy."""
    result = shell_startup.scrub_environment(
        {"LIBRARY_PATH": f"{_DEAD_STORE}/lib:/usr/lib"},
        lambda _path: False,
    )

    assert result.actions == (Export("LIBRARY_PATH", "/usr/lib"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist, dropped: "
            "LIBRARY_PATH, 1 of 2 entries"
        ),
        "toolchain paths are stale, run nucleus apply to converge stable symlinks.",
    )


def test_scrub_reports_both_remedies_for_nix_toolchain_scalar() -> None:
    """A dead NIX_SSL_CERT_FILE sets both NIX_* and toolchain flags."""
    result = shell_startup.scrub_environment(
        {"NIX_SSL_CERT_FILE": f"{_DEAD_STORE}/certs/ca.pem"},
        lambda _path: False,
    )

    assert result.actions == (Unset("NIX_SSL_CERT_FILE"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist, dropped: "
            f"NIX_SSL_CERT_FILE={_DEAD_STORE}/certs/ca.pem"
        ),
        (
            "those devShell tools are gone, re-enter the devShell with direnv "
            "reload or by exiting and re-entering to restore them."
        ),
        "toolchain paths are stale, run nucleus apply to converge stable symlinks.",
    )


def test_scrub_orders_colon_exports_before_scalar_unsets() -> None:
    """Colon variables run in declared order, then scalars sorted by name."""
    result = shell_startup.scrub_environment(
        {
            "PATH": f"{_DEAD_STORE}/bin:/usr/bin",
            "ZED": f"{_DEAD_OTHER}/bin/z",
            "ALPHA": f"{_DEAD_OTHER}/bin/a",
        },
        lambda _path: False,
    )

    assert [action.name for action in result.actions] == [
        "PATH",
        "ALPHA",
        "ZED",
    ]
    assert result.messages[0] == (
        "this shell inherited nix store paths that no longer exist, dropped: "
        f"PATH, 1 of 2 entries, ALPHA={_DEAD_OTHER}/bin/a, "
        f"ZED={_DEAD_OTHER}/bin/z"
    )


def test_encode_actions_uses_nul_delimited_records() -> None:
    """The stdout protocol encodes each export and unset with NUL separators."""
    encoded = shell_startup.encode_actions(
        (Export("PATH", "/bin:/usr/bin"), Unset("NIX_CC"))
    )

    assert encoded == "export\x00PATH\x00/bin:/usr/bin\x00unset\x00NIX_CC\x00"


def test_zsh_scrub_env_writes_actions_and_reports(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command writes encoded actions to stdout and reports to stderr."""
    monkeypatch.setattr(
        shell_startup,
        "scrub_environment",
        lambda _environment: ScrubResult(
            actions=(Export("PATH", "/usr/bin"),),
            messages=("report line",),
        ),
    )

    assert invoke_utils(shell, ("zsh-scrub-env",)) == 0
    captured = capsys.readouterr()
    assert captured.out == "export\x00PATH\x00/usr/bin\x00"
    assert captured.err == f"{_OWNER_TOKEN}shell integration: warning: report line\n"


def test_zsh_scrub_env_prints_nothing_when_clean(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A clean environment exits 0 without output."""
    monkeypatch.setattr(
        shell_startup,
        "scrub_environment",
        lambda _environment: ScrubResult(actions=(), messages=()),
    )

    assert invoke_utils(shell, ("zsh-scrub-env",)) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_zsh_scrub_env_refuses_arguments(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unexpected arguments print the `shell` verb usage."""
    assert invoke_utils(shell, ("zsh-scrub-env", "extra")) == 2
    assert capsys.readouterr().err != ""


def test_zsh_scrub_env_reads_inherited_environment_as_actions(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command reads os.environ through the default path check."""
    monkeypatch.setattr(
        shell_startup.os,
        "environ",
        {
            "NUCLEUS_LOG_DIR": os.environ["NUCLEUS_LOG_DIR"],
            "NIX_CC": f"{_DEAD_STORE}/cc",
        },
    )

    assert invoke_utils(shell, ("zsh-scrub-env",)) == 0
    captured = capsys.readouterr()
    assert captured.out == "unset\x00NIX_CC\x00"
    assert captured.err.startswith(
        f"{_OWNER_TOKEN}shell integration: warning: this shell inherited nix store paths that no longer exist, dropped: "
    )


def test_agent_session_detects_nonempty_named_environment_variable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Any non-empty named variable returns 0 even without the marker path."""
    monkeypatch.setenv("TEST_AGENT_MARKER", "1")
    monkeypatch.delenv("TEST_AGENT_OTHER", raising=False)

    assert (
        invoke_utils(
            shell,
            (
                "zsh-agent-session",
                "TEST_AGENT_OTHER TEST_AGENT_MARKER",
                str(tmp_path / ".devin"),
            ),
        )
        == 0
    )


def test_agent_session_empty_variable_is_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A set-but-empty variable does not start agent mode."""
    monkeypatch.setenv("TEST_AGENT_EMPTY", "")

    assert (
        invoke_utils(
            shell,
            (
                "zsh-agent-session",
                "TEST_AGENT_EMPTY",
                str(tmp_path / ".devin"),
            ),
        )
        == 1
    )


def test_agent_session_detects_devin_marker_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Devin marker path existence alone returns 0."""
    monkeypatch.delenv("TEST_AGENT_NONE", raising=False)
    marker = tmp_path / ".devin"
    marker.mkdir()

    assert (
        invoke_utils(shell, ("zsh-agent-session", "TEST_AGENT_NONE", str(marker))) == 0
    )


def test_agent_session_detects_devin_marker_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A Devin marker path exists even when it is a file."""
    monkeypatch.delenv("TEST_AGENT_NONE", raising=False)
    marker = tmp_path / ".devin"
    marker.write_text("marker", encoding="utf-8")

    assert (
        invoke_utils(shell, ("zsh-agent-session", "TEST_AGENT_NONE", str(marker))) == 0
    )


def test_agent_session_refuses_wrong_argument_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Missing arguments print the `shell` verb usage."""
    assert invoke_utils(shell, ("zsh-agent-session", "ONLY_ONE")) == 2
    assert capsys.readouterr().err != ""


def test_python_with_virtualenv_execs_resolved_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VIRTUAL_ENV lets python exec its resolved PATH binary directly."""
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(monkeypatch, {"python": "/venv/bin/python"})

    path, argv, env = _expect_exec(
        monkeypatch,
        ("zsh-run-command", "python", "/default", "-c", "print(1)"),
    )

    assert path == "/venv/bin/python"
    assert argv == ("/venv/bin/python", "-c", "print(1)")
    assert env["VIRTUAL_ENV"] == "/venv"


def test_python3_with_conda_execs_resolved_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CONDA_PREFIX also activates the scoped Python allowance."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setenv("CONDA_PREFIX", "/conda")
    _patch_which(monkeypatch, {"python3": "/conda/bin/python3"})

    path, argv, env = _expect_exec(
        monkeypatch, ("zsh-run-command", "python3", "/default", "--version")
    )

    assert path == "/conda/bin/python3"
    assert argv == ("/conda/bin/python3", "--version")
    assert env["CONDA_PREFIX"] == "/conda"


def test_python_nix_store_path_is_allowed_without_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A python resolving into /nix/store is allowed without a venv."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    store_python = f"{_LIVE_STORE}/bin/python"
    _patch_which(monkeypatch, {"python": store_python})

    path, argv, env = _expect_exec(
        monkeypatch, ("zsh-run-command", "python", "/default", "-V")
    )

    assert path == store_python
    assert argv == (store_python, "-V")
    assert "VIRTUAL_ENV" not in env


def test_python3_falls_back_to_store_python(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-store python3 execs python's store resolution."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(
        monkeypatch,
        {"python3": "/usr/bin/python3", "python": f"{_LIVE_STORE}/bin/python"},
    )

    path, argv, _env = _expect_exec(
        monkeypatch, ("zsh-run-command", "python3", "/default", "-c", "x")
    )

    assert path == f"{_LIVE_STORE}/bin/python"
    assert argv == (f"{_LIVE_STORE}/bin/python", "-c", "x")


def test_python_without_scope_or_store_prints_ban(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """System python is blocked with the expected guidance message."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(monkeypatch, {"python": "/usr/bin/python"})
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "python", "/default", "-V")) == 1
    assert capsys.readouterr().err == _terminal(_PYTHON_BAN)
    assert calls == []


def test_python3_without_scope_or_store_prints_python_ban(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blocked python3 falls through to python's ban message."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(
        monkeypatch, {"python3": "/usr/bin/python3", "python": "/usr/bin/python"}
    )
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "python3", "/default", "-V")) == 1
    assert capsys.readouterr().err == _terminal(_PYTHON_BAN)
    assert calls == []


def test_python_missing_in_scope_reports_127(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A scoped python command that is missing reports status 127."""
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    _patch_which(monkeypatch, {"python": None})
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "python", "/default", "-V")) == 127
    assert capsys.readouterr().err == "python: command not found\n"
    assert calls == []


def test_pip3_scoped_execs_resolved_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pip3 under a scope execs its resolved binary."""
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    _patch_which(monkeypatch, {"pip3": "/venv/bin/pip3"})

    path, argv, _env = _expect_exec(
        monkeypatch, ("zsh-run-command", "pip3", "/default", "list")
    )

    assert path == "/venv/bin/pip3"
    assert argv == ("/venv/bin/pip3", "list")


def test_pip_store_path_is_still_banned_without_scope(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """pip has no nix store allowance; pip3 falls back to the pip ban."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(
        monkeypatch,
        {
            "pip3": f"{_LIVE_STORE}/bin/pip3",
            "pip": f"{_LIVE_STORE}/bin/pip",
        },
    )
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "pip3", "/default", "list")) == 1
    assert capsys.readouterr().err == _terminal(_PIP_BAN)
    assert calls == []


def test_managed_dev_tool_uses_direnv_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """DIRENV_DIR execs a PATH dev tool directly."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DIRENV_DIR", "/project/.direnv")
    _patch_which(monkeypatch, {"bun": "/devshell/bin/bun"})

    path, argv, _env = _expect_exec(
        monkeypatch, ("zsh-run-command", "bun", "/default", "add", "x")
    )

    assert path == "/devshell/bin/bun"
    assert argv == ("/devshell/bin/bun", "add", "x")


def test_cargo_uses_rust_toolchain_file_in_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """cargo with rust-toolchain.toml in the cwd execs the PATH binary."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "rust-toolchain.toml").write_text(
        '[toolchain]\nchannel = "stable"\n', encoding="utf-8"
    )
    monkeypatch.delenv("DIRENV_DIR", raising=False)
    _patch_which(monkeypatch, {"cargo": "/rust/bin/cargo"})

    path, argv, _env = _expect_exec(
        monkeypatch, ("zsh-run-command", "cargo", "/default", "check")
    )

    assert path == "/rust/bin/cargo"
    assert argv == ("/rust/bin/cargo", "check")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX executable-bit fallback")
def test_managed_dev_tool_falls_back_to_default_bin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When PATH and devShell miss, the default toolchain binary runs."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DIRENV_DIR", raising=False)
    _patch_which(monkeypatch, {"uv": None})
    default_root = tmp_path / "default-dev-tools"
    fallback = default_root / "bin" / "uv"
    fallback.parent.mkdir(parents=True)
    fallback.write_text("#!/bin/sh\n", encoding="utf-8")
    fallback.chmod(0o755)

    path, argv, _env = _expect_exec(
        monkeypatch, ("zsh-run-command", "uv", str(default_root), "run", "x")
    )

    assert path == str(fallback)
    assert argv == (str(fallback), "run", "x")


@pytest.mark.parametrize(
    ("name", "expected"),
    [(name, _DEV_TOOL_WARNINGS[name]) for name in _DEV_TOOL_WARNINGS],
)
def test_managed_dev_tool_missing_warns_and_returns_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    expected: str,
) -> None:
    """A missing managed dev tool prints its exact warning and returns 1."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DIRENV_DIR", raising=False)
    _patch_which(monkeypatch, {name: None})
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", name, str(tmp_path), "arg")) == 1
    assert capsys.readouterr().err == _terminal(expected)
    assert calls == []


def test_managed_dev_tool_exec_not_found_warns_and_returns_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A vanished managed dev tool reports not-found and maps to warning status."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DIRENV_DIR", "/dev")
    _patch_which(monkeypatch, {"bun": "/dev/bin/bun"})
    _install_exec(monkeypatch, raises=FileNotFoundError("/dev/bin/bun"))

    assert invoke_utils(shell, ("zsh-run-command", "bun", str(tmp_path), "x")) == 1
    assert capsys.readouterr().err == (
        "/dev/bin/bun: command not found\n" + _terminal(_DEV_TOOL_WARNINGS["bun"])
    )


def test_managed_dev_tool_exec_permission_returns_126(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unexecutable managed dev tool reports cannot-execute status 126."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DIRENV_DIR", "/dev")
    _patch_which(monkeypatch, {"bun": "/dev/bin/bun"})
    _install_exec(monkeypatch, raises=PermissionError("/dev/bin/bun"))

    assert invoke_utils(shell, ("zsh-run-command", "bun", str(tmp_path), "x")) == 126
    assert capsys.readouterr().err == "/dev/bin/bun: cannot execute\n"


@pytest.mark.parametrize(
    "extra_args",
    [(), ("--help",), ("-c", "echo hi"), ("--", "--raw")],
)
def test_pi_wraps_srt_and_forwards_exact_arguments(
    monkeypatch: pytest.MonkeyPatch,
    extra_args: tuple[str, ...],
) -> None:
    """pi execs srt with a -- separator and exact forwarded arguments."""
    monkeypatch.delenv("NODE_OPTIONS", raising=False)
    _patch_which(monkeypatch, {"srt": "/srt/bin/srt"})

    path, argv, env = _expect_exec(
        monkeypatch, ("zsh-run-command", "pi", "/default", *extra_args)
    )

    assert path == "/srt/bin/srt"
    assert argv == ("/srt/bin/srt", "command", "pi", "--", *extra_args)
    assert env["NODE_OPTIONS"] == _NODE_OPTIONS_FLAG


def test_pi_appends_node_options_without_mutating_parent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An existing NODE_OPTIONS is appended in the exec environment only."""
    monkeypatch.setenv("NODE_OPTIONS", "--trace-warnings")
    _patch_which(monkeypatch, {"srt": "/srt/bin/srt"})

    path, argv, env = _expect_exec(
        monkeypatch, ("zsh-run-command", "pi", "/default", "--help")
    )

    assert os.environ["NODE_OPTIONS"] == "--trace-warnings"
    assert path == "/srt/bin/srt"
    assert argv == ("/srt/bin/srt", "command", "pi", "--", "--help")
    assert env["NODE_OPTIONS"] == f"--trace-warnings {_NODE_OPTIONS_FLAG}"


def test_pi_missing_srt_reports_error_and_returns_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing srt prints the expected message and runs nothing."""
    _patch_which(monkeypatch, {"srt": None})
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "pi", "/default", "--help")) == 1
    assert capsys.readouterr().err == _terminal(_SRT_REQUIRED)
    assert calls == []


def test_exec_file_not_found_reports_127(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A vanished resolved executable reports command-not-found status 127."""
    _patch_which(monkeypatch, {"srt": "/missing/bin/srt"})
    calls = _install_exec(monkeypatch, raises=FileNotFoundError("/missing/bin/srt"))

    assert invoke_utils(shell, ("zsh-run-command", "pi", "/default", "--help")) == 127
    assert capsys.readouterr().err == "/missing/bin/srt: command not found\n"
    assert len(calls) == 1


def test_exec_permission_error_reports_126(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blocked resolved executable reports cannot-execute status 126."""
    _patch_which(monkeypatch, {"srt": "/blocked/bin/srt"})
    _install_exec(monkeypatch, raises=PermissionError("/blocked/bin/srt"))

    assert invoke_utils(shell, ("zsh-run-command", "pi", "/default", "--help")) == 126
    assert capsys.readouterr().err == "/blocked/bin/srt: cannot execute\n"


def test_wrapper_direct_exec_does_not_use_stream_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wrapper execs in place and never starts a streamed child process."""
    monkeypatch.setenv("DIRENV_DIR", "/project/.direnv")
    _patch_which(monkeypatch, {"uv": "/devshell/bin/uv"})
    calls = _install_exec(monkeypatch)

    def fail(*_args: object, **_kwargs: object) -> NoReturn:
        """Fail if a wrapper delegates to the stream runner."""
        raise AssertionError("wrapper must not spawn a streamed child")

    monkeypatch.setattr(shell_startup.stream, "run", fail)

    with pytest.raises(ExecCalled):
        invoke_utils(shell, ("zsh-run-command", "uv", "/default", "run", "x"))
    assert len(calls) == 1


def test_nucleus_noninteractive_flag_env_passes_through_wrapper_handoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The top-level --non-interactive flag exports strict mode to the wrapper exec."""
    monkeypatch.setenv("DIRENV_DIR", "/project/.direnv")
    monkeypatch.delenv("NUCLEUS_NONINTERACTIVE", raising=False)
    _patch_which(monkeypatch, {"uv": "/devshell/bin/uv"})
    calls = _install_exec(monkeypatch)

    with pytest.raises(ExecCalled) as raised:
        nucleus_main(
            [
                "--non-interactive",
                "utils",
                "shell",
                "zsh-run-command",
                "uv",
                "/default",
                "run",
                "x",
            ]
        )

    assert raised.value.path == "/devshell/bin/uv"
    assert raised.value.env["NUCLEUS_NONINTERACTIVE"] == "1"
    assert len(calls) == 1


def test_wrapper_exec_inherits_strict_and_session_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wrapper hands the inherited environment, including strict mode, to execve."""
    monkeypatch.setenv("DIRENV_DIR", "/project/.direnv")
    monkeypatch.setenv("NUCLEUS_NONINTERACTIVE", "1")
    _patch_which(monkeypatch, {"uv": "/devshell/bin/uv"})

    path, argv, env = _expect_exec(
        monkeypatch, ("zsh-run-command", "uv", "/default", "run", "x")
    )

    assert path == "/devshell/bin/uv"
    assert argv == ("/devshell/bin/uv", "run", "x")
    assert env["NUCLEUS_NONINTERACTIVE"] == "1"
    assert env["DIRENV_DIR"] == "/project/.direnv"
    assert env["PATH"] == os.environ["PATH"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [(name, _BANNED_EXPECTED[name]) for name in _BANNED_EXPECTED],
)
def test_banned_wrappers_print_their_message_and_return_1(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    expected: str,
) -> None:
    """Every JS and deletion wrapper prints its expected message and returns 1."""
    calls = _install_exec(monkeypatch)
    _patch_which(monkeypatch, {})

    assert invoke_utils(shell, ("zsh-run-command", name, "/default", "x")) == 1
    assert capsys.readouterr().err == _terminal(expected)
    assert calls == []


def test_unknown_wrapper_reports_error_and_returns_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unrecognized wrapper fails loudly rather than silently spawning."""
    calls = _install_exec(monkeypatch)
    _patch_which(monkeypatch, {})

    assert invoke_utils(shell, ("zsh-run-command", "ifconfig", "/default")) == 1
    assert (
        capsys.readouterr().err
        == f"{_OWNER_TOKEN}shell integration: error: unknown wrapper command: ifconfig\n"
    )
    assert calls == []


def test_zsh_run_command_refuses_missing_arguments(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Missing name or default path prints the `shell` verb usage."""
    assert invoke_utils(shell, ("zsh-run-command",)) == 2
    assert capsys.readouterr().err != ""
    assert invoke_utils(shell, ("zsh-run-command", "python")) == 2
    assert capsys.readouterr().err != ""


def test_shell_wrapper_ban_logs_plain_error_without_structured_events(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A banned wrapper prints its error and appends one plain shell line only."""
    _patch_which(monkeypatch, {})
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "npm", "/default", "x")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == _terminal(_BANNED_EXPECTED["npm"])
    assert calls == []
    records = _plain_records(tmp_path, _SHELL_PLAIN_IDENTITY, _SHELL_PLAIN_LOG)
    assert [record.level for record in records] == ["error"]
    assert records[0].message == _NEWLINE_RUN.sub(
        " ",
        _BANNED_EXPECTED["npm"].removeprefix("shell integration: error: ").rstrip("\n"),
    )
    assert list((tmp_path / _LOG_DIR).glob("*events*")) == []


def test_shell_wrapper_dev_tool_warning_logs_plain_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing managed dev tool prints its warning and appends one plain line."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DIRENV_DIR", raising=False)
    _patch_which(monkeypatch, {"bun": None})
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "bun", str(tmp_path), "arg")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == _terminal(_DEV_TOOL_WARNINGS["bun"])
    assert calls == []
    records = _plain_records(tmp_path, _SHELL_PLAIN_IDENTITY, _SHELL_PLAIN_LOG)
    assert [record.level for record in records] == ["warning"]
    assert records[0].message == _NEWLINE_RUN.sub(
        " ",
        _DEV_TOOL_WARNINGS["bun"]
        .removeprefix("shell integration: warning: ")
        .rstrip("\n"),
    )
    assert list((tmp_path / _LOG_DIR).glob("*events*")) == []


def test_shell_diagnostic_notice_writes_stdout_and_plain_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A notice diagnostic goes to stdout and appends its plain notice line."""
    shell_startup._diagnostic("notice", "something changed")

    captured = capsys.readouterr()
    assert (
        captured.out
        == f"{_OWNER_TOKEN}{identity_module.SHELL.name}: something changed\n"
    )
    assert captured.err == ""
    records = _plain_records(tmp_path, _SHELL_PLAIN_IDENTITY, _SHELL_PLAIN_LOG)
    assert [(record.level, record.message) for record in records] == [
        ("notice", "something changed")
    ]


def test_the_profile_template_carries_the_shell_label_token() -> None:
    """The shared profile leaves its label to the token the startup injects."""
    text = (_REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in").read_text(
        encoding="utf-8"
    )
    assert f'"{_OWNER_TOKEN}__NUCLEUS_SHELL_LABEL__:' in text
    assert "nucleus: shell:" not in text


def test_the_nix_shell_label_matches_the_python_identity() -> None:
    """The Nix shell label constant matches the Python shell identity name."""
    text = (_REPO_ROOT / "src/nucleus_utils/shell/label.nix").read_text(
        encoding="utf-8"
    )
    assert f'name = "{identity_module.SHELL.name}";' in text


def test_shell_scrub_env_logs_each_warning_plain_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each scrub-env warning prints to stderr and appends a plain warning line."""
    monkeypatch.setattr(
        shell_startup.os,
        "environ",
        {
            "NUCLEUS_LOG_DIR": os.environ["NUCLEUS_LOG_DIR"],
            "PATH": f"{_DEAD_STORE}/bin:/usr/bin",
        },
    )

    assert invoke_utils(shell, ("zsh-scrub-env",)) == 0

    captured = capsys.readouterr()
    assert captured.out == "export\x00PATH\x00/usr/bin\x00"
    message = (
        "this shell inherited nix store paths that no longer exist, "
        "dropped: PATH, 1 of 2 entries"
    )
    assert captured.err == f"{_OWNER_TOKEN}shell integration: warning: {message}\n"
    records = _plain_records(tmp_path, _SHELL_PLAIN_IDENTITY, _SHELL_PLAIN_LOG)
    assert [(record.level, record.message) for record in records] == [
        ("warning", message)
    ]


@pytest.mark.parametrize("event", ["startup", "chpwd"])
def test_git_hook_install_logs_attempt_plain_and_prints_terminal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    event: str,
) -> None:
    """A successful install logs an attempt, a plain line, and a notice."""
    repo = _repo_with_prek_config(tmp_path)
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    monkeypatch.setattr(shell_startup.stream, "run", _hook_run(repo))

    assert shell_startup.hook(event, repo, "session") == 0

    captured = capsys.readouterr()
    message = f"installed hooks in {repo}"
    assert captured.out == f"{_OWNER_TOKEN}git hook installation: {message}\n"
    assert captured.err == ""
    events = _event_records(tmp_path, _GIT_HOOK_EVENT_IDENTITY, _GIT_HOOK_EVENT_LOG)
    assert events == [
        activity.GitHookAttempt(
            timestamp=events[0].timestamp,
            repo=str(repo),
            outcome="installed",
            message=message,
        )
    ]
    plain = _plain_records(tmp_path, _GIT_HOOK_PLAIN_IDENTITY, _GIT_HOOK_PLAIN_LOG)
    assert [(record.level, record.message) for record in plain] == [("notice", message)]


def test_git_hook_missing_prek_logs_skip_and_warns_without_prek_child(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A repo opting into prek warns and logs missing-prek without running prek."""
    repo = _repo_with_prek_config(tmp_path)
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": None})
    calls: list[tuple[str, ...]] = []
    fake_run = _hook_run(repo)

    def record_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record child argv and delegate to the fake hook run."""
        calls.append(tuple(argv))
        return fake_run(argv, **options)

    monkeypatch.setattr(shell_startup.stream, "run", record_run)

    assert shell_startup.hook("startup", repo, "session") == 0

    captured = capsys.readouterr()
    message = f"prek binary not found, skipped hook installation for {repo}"
    assert captured.out == ""
    assert captured.err == f"{_OWNER_TOKEN}git hook installation: warning: {message}\n"
    assert calls == [("/fake/git", "-C", str(repo), "rev-parse", "--show-toplevel")]
    events = _event_records(tmp_path, _GIT_HOOK_EVENT_IDENTITY, _GIT_HOOK_EVENT_LOG)
    assert events == [
        activity.GitHookSkip(
            timestamp=events[0].timestamp,
            repo=str(repo),
            reason="missing-prek",
        )
    ]
    plain = _plain_records(tmp_path, _GIT_HOOK_PLAIN_IDENTITY, _GIT_HOOK_PLAIN_LOG)
    assert [(record.level, record.message) for record in plain] == [
        ("warning", message)
    ]


@pytest.mark.parametrize(
    ("prefix", "reason", "message_template"),
    [
        (
            "prek-in-progress",
            "in-progress",
            "hooks install already in progress in {repo}",
        ),
        ("prek-checked", "already-checked", "hooks already checked in {repo}"),
    ],
)
def test_git_hook_session_marker_logs_skip_silently(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    prefix: str,
    reason: Literal["in-progress", "already-checked"],
    message_template: str,
) -> None:
    """An in-progress or checked marker logs a skip record and stays silent."""
    repo = _repo_with_prek_config(tmp_path)
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    (session_dir / f"{prefix}-{_session_key(repo)}").touch()
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: session_dir
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[str, ...]] = []
    fake_run = _hook_run(repo)

    def record_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record child argv and delegate to the fake hook run."""
        calls.append(tuple(argv))
        return fake_run(argv, **options)

    monkeypatch.setattr(shell_startup.stream, "run", record_run)

    assert shell_startup.hook("chpwd", repo, "session") == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert calls == [("/fake/git", "-C", str(repo), "rev-parse", "--show-toplevel")]
    events = _event_records(tmp_path, _GIT_HOOK_EVENT_IDENTITY, _GIT_HOOK_EVENT_LOG)
    assert events == [
        activity.GitHookSkip(
            timestamp=events[0].timestamp,
            repo=str(repo),
            reason=reason,
        )
    ]
    plain = _plain_records(tmp_path, _GIT_HOOK_PLAIN_IDENTITY, _GIT_HOOK_PLAIN_LOG)
    assert [(record.level, record.message) for record in plain] == [
        ("notice", message_template.format(repo=repo))
    ]


@pytest.mark.parametrize(("probe_returncode", "probe_stdout"), [(0, ""), (1, "")])
def test_git_hook_outside_repo_or_probe_failure_never_runs_prek(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    probe_returncode: int,
    probe_stdout: str,
) -> None:
    """A failed or empty git probe emits no record and never runs prek."""
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[str, ...]] = []
    fake_run = _hook_run(
        tmp_path, probe_returncode=probe_returncode, probe_stdout=probe_stdout
    )

    def record_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record child argv and delegate to the fake hook run."""
        calls.append(tuple(argv))
        return fake_run(argv, **options)

    monkeypatch.setattr(shell_startup.stream, "run", record_run)

    assert shell_startup.hook("chpwd", tmp_path, "session") == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert calls == [("/fake/git", "-C", str(tmp_path), "rev-parse", "--show-toplevel")]
    assert _event_records(tmp_path, _GIT_HOOK_EVENT_IDENTITY, _GIT_HOOK_EVENT_LOG) == []
    assert _plain_records(tmp_path, _GIT_HOOK_PLAIN_IDENTITY, _GIT_HOOK_PLAIN_LOG) == []


def test_git_hook_failure_logs_attempt_error_and_plain_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed install logs an error attempt and prints an error diagnostic."""
    repo = _repo_with_prek_config(tmp_path)
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    monkeypatch.setattr(shell_startup.stream, "run", _hook_run(repo, prek_returncode=3))

    assert shell_startup.hook("startup", repo, "session") == 0

    captured = capsys.readouterr()
    message = f"failed to install hooks in {repo}, exit 3"
    assert captured.out == ""
    assert captured.err == f"{_OWNER_TOKEN}git hook installation: error: {message}\n"
    events = _event_records(tmp_path, _GIT_HOOK_EVENT_IDENTITY, _GIT_HOOK_EVENT_LOG)
    assert events == [
        activity.GitHookAttempt(
            timestamp=events[0].timestamp,
            repo=str(repo),
            outcome="error",
            message=message,
        )
    ]
    plain = _plain_records(tmp_path, _GIT_HOOK_PLAIN_IDENTITY, _GIT_HOOK_PLAIN_LOG)
    assert [(record.level, record.message) for record in plain] == [("error", message)]


def test_hook_prek_installs_once_per_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """prek runs hidden once for a repo with prek.toml and is memoized per session."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "prek.toml").write_text("[repos]\n", encoding="utf-8")
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[tuple[str, ...], Path | None, dict[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record git and prek calls with their hidden stream options."""
        cwd_option = options.get("cwd")
        assert cwd_option is None or isinstance(cwd_option, Path)
        calls.append((tuple(argv), cwd_option, options))
        stdout = f"{repo}\n" if argv[0] == "/fake/git" else ""
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)

    assert shell_startup.hook("chpwd", repo, "session") == 0
    assert shell_startup.hook("chpwd", repo, "session") == 0

    prek_calls = [call for call in calls if call[0][0] == "/fake/prek"]
    assert prek_calls == [
        (("/fake/prek", "install", "--quiet"), repo, prek_calls[0][2])
    ]
    assert len([call for call in calls if call[0][0] == "/fake/git"]) == 2
    for _argv, cwd, options in calls:
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.BACKGROUND
        assert options["label"] == "git hook installation"
        assert cwd in (None, repo)
    assert capsys.readouterr().err == ""


def test_hook_prek_failure_reports_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed prek install prints the error once and memoizes failure."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "prek.toml").write_text("[repos]\n", encoding="utf-8")
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[str, ...]] = []
    options_seen: list[dict[str, object]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record calls and fail the prek install with status 3."""
        calls.append(tuple(argv))
        options_seen.append(options)
        return process.Completed(
            argv=tuple(argv),
            returncode=0 if argv[0] == "/fake/git" else 3,
            stdout=f"{repo}\n" if argv[0] == "/fake/git" else "",
            stderr="",
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)

    assert shell_startup.hook("startup", repo, "session") == 0
    assert shell_startup.hook("chpwd", repo, "session") == 0
    assert [call for call in calls if call[0] == "/fake/prek"] == [
        ("/fake/prek", "install", "--quiet")
    ]
    assert all(
        options.get("display") is stream.Display.HIDDEN for options in options_seen
    )
    assert capsys.readouterr().err == (
        f"{_OWNER_TOKEN}git hook installation: error: failed to install hooks in {repo}, exit 3\n"
    )


def test_shell_startup_probes_capture_hidden_without_child_lines(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """The git probe and prek install run hidden and emit no child lines."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "prek.toml").write_text("[repos]\n", encoding="utf-8")
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    real_run = shell_startup.stream.run
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
    probe_code = (
        "import sys; "
        f"sys.stdout.write({str(repo)!r}); sys.stdout.write('\\n'); "
        "sys.stderr.write('probe-marker\\n')"
    )
    prek_code = (
        "import sys; sys.stdout.write('prek-marker\\n'); "
        "sys.stderr.write('prek-err\\n')"
    )

    def run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        reason: stream.HiddenReason | None = None,
        check: bool = False,
        cwd: Path | None = None,
        **extra: object,
    ) -> process.Completed:
        """Run a portable stand-in with the hidden options the hook selected."""
        assert not extra
        options: dict[str, object] = {
            "display": display,
            "label": label,
            "reason": reason,
            "check": check,
            "cwd": cwd,
        }
        calls.append((tuple(argv), options))
        child = probe_code if argv[0] == "/fake/git" else prek_code
        return real_run(
            (sys.executable, "-c", child),
            display=display,
            label=label,
            reason=reason,
            check=check,
            cwd=cwd,
        )

    monkeypatch.setattr(shell_startup.stream, "run", run)

    assert shell_startup.hook("chpwd", repo, "session") == 0

    assert [call[0][0] for call in calls] == ["/fake/git", "/fake/prek"]
    probe_options = calls[0][1]
    assert probe_options["display"] is stream.Display.HIDDEN
    assert probe_options["reason"] is stream.HiddenReason.BACKGROUND
    assert probe_options["label"] == "git hook installation"
    assert probe_options["check"] is False
    prek_options = calls[1][1]
    assert prek_options["display"] is stream.Display.HIDDEN
    assert prek_options["reason"] is stream.HiddenReason.BACKGROUND
    assert prek_options["label"] == "git hook installation"
    assert prek_options["cwd"] == repo
    assert prek_options.get("stdio", stream.Stdio.PIPE) is stream.Stdio.PIPE
    captured = capfd.readouterr()
    assert (
        captured.out
        == f"{_OWNER_TOKEN}git hook installation: installed hooks in {repo}\n"
    )
    assert captured.err == ""


def test_hook_stays_active_under_strict_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Strict non-interactive mode never disables the prek startup hook."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "prek.toml").write_text("[repos]\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_NONINTERACTIVE", "1")
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record hook child calls and return success."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=f"{repo}\n", stderr=""
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)

    assert shell_startup.hook("startup", repo, "session") == 0
    assert [call[0] for call in calls] == ["/fake/git", "/fake/prek"]


def test_hook_prek_skips_repo_without_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A git repo without prek.toml never runs prek and logs a silent no-config skip."""
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record calls and return the repo path for git."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=f"{repo}\n", stderr=""
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)

    assert shell_startup.hook("chpwd", repo, "session") == 0
    assert len(calls) == 1
    assert calls[0][0] == "/fake/git"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    events = _event_records(tmp_path, _GIT_HOOK_EVENT_IDENTITY, _GIT_HOOK_EVENT_LOG)
    assert events == [
        activity.GitHookSkip(
            timestamp=events[0].timestamp, repo=str(repo), reason="no-config"
        )
    ]
    plain = _plain_records(tmp_path, _GIT_HOOK_PLAIN_IDENTITY, _GIT_HOOK_PLAIN_LOG)
    assert [(record.level, record.message) for record in plain] == [
        ("notice", f"no prek.toml in {repo}, skipped hook installation")
    ]


def test_git_hook_missing_git_logs_skip_without_probe_or_terminal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Absent git logs a terminal-silent missing-git skip for the probed directory."""
    workdir = tmp_path / "work"
    workdir.mkdir()
    _patch_which(monkeypatch, {"git": None, "prek": "/fake/prek"})
    calls: list[tuple[str, ...]] = []

    def record_run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record child argv, which missing git must never invoke."""
        calls.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(shell_startup.stream, "run", record_run)

    assert shell_startup.hook("chpwd", workdir, "session") == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert calls == []
    events = _event_records(tmp_path, _GIT_HOOK_EVENT_IDENTITY, _GIT_HOOK_EVENT_LOG)
    assert events == [
        activity.GitHookSkip(
            timestamp=events[0].timestamp, repo=str(workdir), reason="missing-git"
        )
    ]
    plain = _plain_records(tmp_path, _GIT_HOOK_PLAIN_IDENTITY, _GIT_HOOK_PLAIN_LOG)
    assert [(record.level, record.message) for record in plain] == [
        ("notice", f"git binary not found, skipped hook installation for {workdir}")
    ]


def test_hook_skips_without_git_or_prek(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Missing git never probes, and missing prek never runs prek."""
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    calls = _install_exec(monkeypatch)

    _patch_which(monkeypatch, {"git": None, "prek": "/fake/prek"})
    assert shell_startup.hook("chpwd", tmp_path, "session") == 0
    assert calls == []
    repo = _repo_with_prek_config(tmp_path)
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": None})
    recorded: list[tuple[str, ...]] = []
    fake_run = _hook_run(repo)

    def record_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record child argv and delegate to the fake hook run."""
        recorded.append(tuple(argv))
        return fake_run(argv, **options)

    monkeypatch.setattr(shell_startup.stream, "run", record_run)
    assert shell_startup.hook("chpwd", tmp_path, "session") == 0
    assert recorded == [
        ("/fake/git", "-C", str(tmp_path), "rev-parse", "--show-toplevel")
    ]
    assert capsys.readouterr().err.startswith(
        f"{_OWNER_TOKEN}git hook installation: warning: "
    )


def test_hook_skips_when_git_probe_fails_or_is_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A non-repository probe or empty output never reaches prek."""
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record git probes and alternate failure, empty success, and repo."""
        calls.append(tuple(argv))
        if len(calls) == 2:
            return process.Completed(
                argv=tuple(argv), returncode=0, stdout="\n", stderr=""
            )
        return process.Completed(
            argv=tuple(argv),
            returncode=1 if len(calls) == 1 else 3,
            stdout="",
            stderr="",
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)

    assert shell_startup.hook("chpwd", tmp_path, "session") == 0
    assert shell_startup.hook("chpwd", tmp_path, "session") == 0
    assert shell_startup.hook("chpwd", tmp_path, "session") == 0
    assert len(calls) == 3
    assert all(call[0] == "/fake/git" for call in calls)


def test_hook_precmd_does_not_run_prek(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The precmd event leaves the prek hook alone."""
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls = _install_exec(monkeypatch)

    assert invoke_utils(shell, ("hook", "precmd", str(tmp_path))) == 0
    assert calls == []


def test_hook_refuses_bad_event_and_arguments(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unknown events and missing arguments print the `shell` verb usage."""
    assert invoke_utils(shell, ("hook", "bogus", "/tmp")) == 2
    assert capsys.readouterr().err != ""
    assert invoke_utils(shell, ("hook", "chpwd")) == 2
    assert capsys.readouterr().err != ""


def test_shell_dispatch_routes_each_verb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """shell.run forwards each verb's arguments to its handler."""
    seen: list[tuple[str, tuple[object, ...]]] = []

    def record(name: str, code: int) -> object:
        """Record one dispatched verb and return a callable result."""

        def handler(*args: object) -> int:
            """Record the handler arguments and return the configured status."""
            seen.append((name, tuple(args)))
            return code

        return handler

    monkeypatch.setattr(
        shell_startup,
        "run_zsh_agent_session",
        record("agent", 2),
    )
    monkeypatch.setattr(shell_startup, "run_zsh_hook", record("hook", 3))
    monkeypatch.setattr(shell_startup, "run_zsh_mkdir_mark", record("mkdir", 6))
    monkeypatch.setattr(shell_startup, "run_zsh_run_command", record("run", 4))
    monkeypatch.setattr(shell_startup, "run_zsh_scrub_env", record("scrub", 5))

    assert invoke_utils(shell, ("zsh-agent-session", "a", "b")) == 2
    assert invoke_utils(shell, ("hook", "startup", "pwd")) == 3
    assert invoke_utils(shell, ("zsh-mkdir-mark", "/tmp", "dir")) == 6
    assert invoke_utils(shell, ("zsh-run-command", "name", "default", "arg")) == 4
    assert invoke_utils(shell, ("zsh-scrub-env",)) == 5
    assert seen == [
        ("agent", ("a", "b")),
        ("hook", ("startup", "pwd")),
        ("mkdir", ("/tmp", ("dir",))),
        ("run", ("name", "default", ("arg",))),
        ("scrub", ()),
    ]


def test_usage_lists_all_startup_verbs() -> None:
    """The `shell` usage text documents every wrapper and startup verb."""
    for verb in (
        "hook",
        "zsh-agent-session",
        "zsh-mkdir-mark",
        "zsh-run-command",
        "zsh-scrub-env",
    ):
        assert verb in render_help(COMMAND_SPEC, command=("shell",))


"""The startup and profile templates that emit `nucleus utils shell` calls."""
_SHELL_TEMPLATES = (
    Path("src/nucleus_utils/shell/init.zsh"),
    Path("src/nucleus_utils/shell/default.nix"),
    Path("src/nucleus_utils/shell/profile.ps1.in"),
    Path("src/nucleus_utils/hermes-agent.nix"),
)

"""One `nucleus utils shell <verb> [args...]` invocation inside a template."""
_SHELL_CALL = re.compile(r"utils shell ([a-z][a-z0-9-]*)([^\n\"']*)")


def _shell_subcommands() -> tuple[Subcommand, ...]:
    """Return the declared `utils shell` subcommands."""
    shell = next(
        (node for node in COMMAND_SPEC.subcommands if node.name == "shell"), None
    )
    if shell is None:
        pytest.fail(
            f"COMMAND_SPEC declares no `utils shell` command; "
            f"found {[node.name for node in COMMAND_SPEC.subcommands]}"
        )
    return shell.subcommands


def _without_comment_lines(text: str) -> str:
    """Return `text` with every `#` comment line dropped."""
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


def test_shell_templates_call_only_declared_verbs() -> None:
    """Every verb a shell template emits is declared by the command spec."""
    declared = {node.name: node for node in _shell_subcommands()}
    hook = declared.get("hook")
    if hook is None:
        pytest.fail(
            f"COMMAND_SPEC declares no `utils shell hook` command; "
            f"found {sorted(declared)}"
        )
    event_node = next((node for node in hook.positionals if node.name == "event"), None)
    if event_node is None:
        pytest.fail(
            f"COMMAND_SPEC declares no `utils shell hook` event positional; "
            f"found {[node.name for node in hook.positionals]}"
        )
    events = event_node.choices
    assert frozenset(events) == shell_startup._HOOK_EVENTS, (
        f"`shell_startup._HOOK_EVENTS` {sorted(shell_startup._HOOK_EVENTS)} "
        f"drifted from the spec's {sorted(events)}"
    )
    problems: list[str] = []
    vacant: list[str] = []
    for relative in _SHELL_TEMPLATES:
        text = (_REPO_ROOT / relative).read_text(encoding="utf-8")
        calls = 0
        for verb, remainder in _SHELL_CALL.findall(_without_comment_lines(text)):
            calls += 1
            node = declared.get(verb)
            if node is None:
                problems.append(f"{relative}: undeclared verb {verb!r}")
                continue
            if verb != "hook":
                continue
            event = remainder.split()[0] if remainder.split() else ""
            if event not in events:
                problems.append(f"{relative}: hook event {event!r} not in {events}")
        if not calls:
            vacant.append(str(relative))
    assert not vacant, f"no `utils shell` invocation found in {vacant}"
    assert not problems, "\n".join(problems)


def test_init_zsh_renders_tokens_and_keeps_minimal_trampolines() -> None:
    """The template renders cleanly and wrapper lines forward to Python."""
    raw = (_REPO_ROOT / "src/nucleus_utils/shell/init.zsh").read_text(encoding="utf-8")
    assert "__MACOS_ICLOUD_HOOKS__" in raw
    assert raw.index("__MACOS_ICLOUD_HOOKS__") < raw.index(
        'command nucleus utils shell hook startup "$PWD"'
    )
    assert "__AGENT_ENV_VAR_CHECKS__" not in raw
    assert "__AGENT_DEVIN_PATH__" not in raw
    assert "__AGENT_ENV_VAR_NAMES__" in raw
    assert "__AGENT_DEVIN_POSIX_PATH__" in raw
    assert "__DEFAULT_DEV_TOOLS_PATH__" in raw

    rendered = _render_init_zsh()
    assert not any(
        token in rendered
        for token in (
            "__AGENT_ENV_VAR_NAMES__",
            "__AGENT_DEVIN_POSIX_PATH__",
            "__DEFAULT_DEV_TOOLS_PATH__",
            "__MACOS_ICLOUD_HOOKS__",
        )
    )
    assert len(rendered.splitlines()) < 150
    assert "setopt HIST_IGNORE_SPACE" in rendered
    assert "setopt HIST_IGNORE_DUPS" in rendered
    assert "ZSH_COMPLETION_DIR=" in rendered
    assert 'mkdir -p "$ZSH_COMPLETION_DIR"' in rendered
    assert 'fpath+=("$ZSH_COMPLETION_DIR")' in rendered
    assert 'compinit -C -i -d "$HOME/.zcompdump"' in rendered
    assert "unsetopt ZLE" in rendered
    assert 'PS2=""' in rendered
    assert 'PS1="%% "' in rendered
    assert "command -v pay-respects" in rendered
    assert "command -v starship" in rendered
    assert "__nucleus_stale_nix_warned" in rendered
    assert "command nucleus utils shell zsh-scrub-env" in rendered
    assert "add-zsh-hook chpwd _nucleus_zsh_chpwd" in rendered
    assert "_nucleus_zsh_precmd" not in rendered
    assert "zsh-mkdir" not in rendered
    assert "zsh-mkdir-mark" not in rendered
    assert 'pi-unrestricted() { command pi "$@"; }' in rendered
    assert "command nucleus utils shell zsh-run-command pi-unrestricted" not in rendered
    assert 'command nucleus utils shell hook startup "$PWD"' in rendered
    assert "command nucleus utils shell zsh-agent-session" in rendered

    trampoline_lines = [
        line
        for line in rendered.splitlines()
        if "command nucleus utils shell zsh-run-command" in line
    ]
    assert len(trampoline_lines) == len(_EXPECTED_WRAPPERS)
    for name in _EXPECTED_WRAPPERS:
        expected = (
            f"{name}() {{ command nucleus utils shell zsh-run-command {name} "
            "'/nix/store/default-dev-tools' \"$@\"; }"
        )
        assert expected in trampoline_lines

    for removed in (
        "__nucleus_is_agent_session",
        "__nucleus_run_managed_dev_tool",
        "_prek_hook_install_if_needed",
        "__nucleus_python_scope_active",
    ):
        assert removed not in raw


def test_shell_module_exports_icloud_config_and_darwin_only_hooks() -> None:
    """`src/nucleus_utils/shell/default.nix` exports the iCloud config as JSON and gates its hooks to Darwin."""
    text = (_REPO_ROOT / "src/nucleus_utils/shell/default.nix").read_text(
        encoding="utf-8"
    )
    assert "macos-install-icloud-hooks.zsh" not in text
    assert "__ICLOUD_EXCLUDED_NAMES__" not in text
    assert "__ICLOUD_MANAGED_ROOTS__" not in text
    assert "builtins.toJSON iCloudExcludedDirNames" in text
    assert "builtins.toJSON iCloudManagedRoots" in text
    assert "export NUCLEUS_ICLOUD_EXCLUDED_NAMES=" in text
    assert "export NUCLEUS_ICLOUD_MANAGED_ROOTS=" in text
    assert "lib.optionalString pkgs.stdenv.hostPlatform.isDarwin" in text
    assert 'command nucleus utils shell hook precmd "$PWD"' in text
    assert "add-zsh-hook precmd _nucleus_zsh_precmd" in text
    direct_mkdir = 'command /bin/mkdir "$@"'
    mark_call = 'command nucleus utils shell zsh-mkdir-mark "$PWD" "$@"'
    assert direct_mkdir in text
    assert mark_call in text
    assert text.index(direct_mkdir) < text.index(mark_call)
    assert text.count("zsh-mkdir-mark") == 1
    assert '"zsh-mkdir"' not in text
    assert (
        'if [ "$_nucleus_mkdir_status" -ne 0 ]; then\n                return "$_nucleus_mkdir_status"'
        in text
    )
    assert (
        "[ -n \"''${NUCLEUS_ICLOUD_EXCLUDED_NAMES:-}\" ] && "
        "[ -n \"''${NUCLEUS_ICLOUD_MANAGED_ROOTS:-}\" ]"
    ) in text
    log_call = (
        "command nucleus utils shell log shell warning "
        "'env_litellm_master_key is empty; LITELLM_MASTER_KEY not exported'"
    )
    print_call = (
        "printf '%s\\n' 'nucleus: ${shellLabel.name}: warning: "
        "env_litellm_master_key is empty; LITELLM_MASTER_KEY not exported' >&2"
    )
    assert log_call in text
    assert print_call in text
    assert text.index(log_call) < text.index(print_call)


def test_session_directory_uses_runtime_dir_and_uid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The hook memo lives under the runtime dir in a uid-scoped directory."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    user = os.getuid() if hasattr(os, "getuid") else 0

    directory = shell_startup._session_directory("42")

    assert directory == tmp_path / f"nucleus-zsh-{user}-42"


def test_scrub_env_writes_surrogate_paths_as_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unencodable path bytes survive the action protocol and report."""
    monkeypatch.setattr(
        shell_startup.os,
        "environ",
        {
            "NUCLEUS_LOG_DIR": os.environ["NUCLEUS_LOG_DIR"],
            "PATH": f"{_DEAD_STORE}:\udcff",
        },
    )
    stdout = types.SimpleNamespace(buffer=io.BytesIO())
    stderr = types.SimpleNamespace(buffer=io.BytesIO())
    monkeypatch.setattr(shell_startup.sys, "stdout", stdout)
    monkeypatch.setattr(shell_startup.sys, "stderr", stderr)

    assert shell_startup.run_zsh_scrub_env() == 0
    assert stdout.buffer.getvalue() == b"export\x00PATH\x00\xff\x00"
    assert b"PATH, 1 of 2 entries" in stderr.buffer.getvalue()


def test_scrub_env_surrogate_scalar_logs_valid_utf8_and_reaches_stderr(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A dead scalar carrying a surrogate logs escaped UTF-8 and prints raw bytes."""
    monkeypatch.setattr(
        shell_startup.os,
        "environ",
        {
            "NUCLEUS_LOG_DIR": os.environ["NUCLEUS_LOG_DIR"],
            "CUSTOM_VALUE": f"{_DEAD_STORE}\udcff",
        },
    )
    stdout = types.SimpleNamespace(buffer=io.BytesIO())
    stderr = types.SimpleNamespace(buffer=io.BytesIO())
    monkeypatch.setattr(shell_startup.sys, "stdout", stdout)
    monkeypatch.setattr(shell_startup.sys, "stderr", stderr)

    assert shell_startup.run_zsh_scrub_env() == 0

    assert stdout.buffer.getvalue() == b"unset\x00CUSTOM_VALUE\x00"
    terminal_message = (
        "this shell inherited nix store paths that no longer exist, "
        f"dropped: CUSTOM_VALUE={_DEAD_STORE}\udcff"
    )
    assert stderr.buffer.getvalue() == (
        f"{_OWNER_TOKEN}shell integration: warning: {terminal_message}\n".encode(
            "utf-8", errors="surrogateescape"
        )
    )
    records = _plain_records(tmp_path, _SHELL_PLAIN_IDENTITY, _SHELL_PLAIN_LOG)
    log_message = (
        "this shell inherited nix store paths that no longer exist, "
        f"dropped: CUSTOM_VALUE={_DEAD_STORE}\\udcff"
    )
    assert [(record.level, record.message) for record in records] == [
        ("warning", log_message)
    ]


def test_init_zsh_scrub_apply_loop_stays_short() -> None:
    """The stale scrub apply loop handles only NUL records and shell builtins."""
    rendered = _render_init_zsh()
    start = rendered.index("while IFS= read -r -d $'\\0' _nucleus_action; do")
    end = rendered.index("done < <(command nucleus utils shell zsh-scrub-env)", start)
    loop = rendered[start:end].splitlines()
    assert len(loop) <= 24
    assert 'unset "$_nucleus_name"' in rendered[start:end]
    assert 'export "$_nucleus_name=$_nucleus_value"' in rendered[start:end]


"""The fake PATH executable used to observe wrapper TTY, status, and signal behavior."""
_FAKE_PTY_TOOL = """#!/bin/sh
case "${FAKE_PTY_MODE:-tty}" in
  status)
    exit "${FAKE_PTY_STATUS:-0}"
    ;;
  signal)
    kill -TERM $$
    sleep 5
    exit 0
    ;;
esac
if [ -t 0 ] && [ -t 1 ] && [ -t 2 ]; then
  printf 'tty=1 strict=%s args=%s\\n' "${NUCLEUS_NONINTERACTIVE:-unset}" "$*"
  printf 'prompt:' >/dev/tty
  IFS= read -r line < /dev/tty
  printf 'read=%s\\n' "$line"
  exit "${FAKE_PTY_EXIT:-0}"
fi
printf 'tty=0\\n'
exit 9
"""


def _write_fake_pty_tool(tmp_path: Path, name: str) -> None:
    """Install a fake wrapper executable on the test PATH."""
    stub = tmp_path / name
    stub.write_text(_FAKE_PTY_TOOL, encoding="utf-8")
    stub.chmod(0o755)


def _run_wrapper_pty(
    tmp_path: Path,
    name: str,
    arguments: tuple[str, ...],
    extra_env: Mapping[str, str],
) -> tuple[int, str]:
    """Run one shell wrapper through a real PTY and return status and terminal text."""
    pty_module = importlib.import_module("pty")
    openpty = pty_module.__dict__["openpty"]
    env = dict(os.environ)
    env.pop("NUCLEUS_NONINTERACTIVE", None)
    env["PATH"] = f"{tmp_path}:{env.get('PATH', '')}"
    env["PYTHONPATH"] = str(_REPO_ROOT / "src")
    env.update(extra_env)
    master, slave = openpty()
    bootstrap = (
        "import fcntl\n"
        "import os\n"
        "import termios\n"
        "os.setsid()\n"
        "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
        "from nucleus import Invocation\n"
        "from nucleus_utils.cli import main\n"
        f"raise SystemExit(main(Invocation('utils', ('shell', 'zsh-run-command', "
        f"{name!r}, '/default', *{arguments!r}), frozenset(), {{}})))\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", bootstrap],
        cwd=tmp_path,
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    output = bytearray()
    sent = False
    deadline = time.monotonic() + 10
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    chunk = b""
                if chunk:
                    output.extend(chunk)
                    if not sent and b"prompt:" in output:
                        os.write(master, b"typed\n")
                        sent = True
            if process.poll() is not None and not ready:
                break
        if process.poll() is None:
            process.kill()
            process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)
    status = process.returncode
    assert isinstance(status, int)
    return status, output.decode("utf-8", errors="replace")


def _write_fake_nested_uv(tmp_path: Path) -> None:
    """Install a fake uv that runs a nested Python strict-policy terminal probe."""
    script = tmp_path / "nested_uv_probe.py"
    probe = (
        "import os, sys\n"
        "from nucleus.core import sudo\n"
        "print(f'nested-interactive={sudo.is_interactive()}')\n"
        "print(f'nested-terminal={sudo.controlling_terminal_available()}')\n"
        "print(f'nested-strict={sudo.noninteractive_requested()}')\n"
        "sys.exit(int(os.environ['FAKE_NESTED_EXIT']))\n"
    )
    script.write_text(
        "import subprocess\n"
        "import sys\n"
        "print('fake-uv-args=' + ' '.join(sys.argv[1:]))\n"
        f"probe = {probe!r}\n"
        "completed = subprocess.run((sys.executable, '-c', probe), check=False)\n"
        "raise SystemExit(completed.returncode)\n",
        encoding="utf-8",
    )
    stub = tmp_path / "uv"
    stub.write_text(
        "#!/bin/sh\n"
        f'exec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY only")
def test_uv_wrapper_nested_python_policy_sees_controlling_terminal(
    tmp_path: Path,
) -> None:
    """A nested Python process under the uv wrapper sees the inherited controlling TTY."""
    _write_fake_nested_uv(tmp_path)

    code, terminal = _run_wrapper_pty(
        tmp_path,
        "uv",
        ("run", "x"),
        {"DIRENV_DIR": "/pty", "FAKE_NESTED_EXIT": "37"},
    )

    assert code == 37, terminal
    assert "fake-uv-args=run x" in terminal
    assert "nested-interactive=True" in terminal
    assert "nested-terminal=True" in terminal
    assert "nested-strict=False" in terminal


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY only")
def test_uv_wrapper_keeps_tty_exit_status_and_strict_env(tmp_path: Path) -> None:
    """The uv wrapper execs in place, preserving the TTY, status, and strict env."""
    _write_fake_pty_tool(tmp_path, "uv")

    code, terminal = _run_wrapper_pty(
        tmp_path,
        "uv",
        ("run", "x"),
        {
            "NUCLEUS_NONINTERACTIVE": "1",
            "DIRENV_DIR": "/pty",
            "FAKE_PTY_EXIT": "42",
        },
    )

    assert code == 42, terminal
    assert "tty=1 strict=1 args=run x" in terminal
    assert "read=typed" in terminal
    assert "shell: running" not in terminal


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY only")
def test_uv_wrapper_signal_status_passes_unchanged(tmp_path: Path) -> None:
    """A signal terminating the uv wrapper terminal reaches the caller unchanged."""
    _write_fake_pty_tool(tmp_path, "uv")

    code, _terminal = _run_wrapper_pty(
        tmp_path,
        "uv",
        ("run", "x"),
        {"DIRENV_DIR": "/pty", "FAKE_PTY_MODE": "signal"},
    )

    assert code == -int(signal.SIGTERM)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY only")
def test_pi_wrapper_keeps_tty_and_exit_status(tmp_path: Path) -> None:
    """The pi wrapper execs srt in place and preserves the TTY and exit status."""
    _write_fake_pty_tool(tmp_path, "srt")

    code, terminal = _run_wrapper_pty(
        tmp_path, "pi", ("--help",), {"FAKE_PTY_EXIT": "7"}
    )

    assert code == 7, terminal
    assert "tty=1 strict=unset args=command pi -- --help" in terminal
    assert "read=typed" in terminal
    assert "shell: running" not in terminal


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY only")
def test_pi_wrapper_signal_status_passes_unchanged(tmp_path: Path) -> None:
    """A signal terminating the pi wrapper terminal reaches the caller unchanged."""
    _write_fake_pty_tool(tmp_path, "srt")

    code, _terminal = _run_wrapper_pty(
        tmp_path, "pi", ("--help",), {"FAKE_PTY_MODE": "signal"}
    )

    assert code == -int(signal.SIGTERM)


def _default_nix_mkdir_function() -> str:
    """Return the rendered Darwin mkdir function from the shell module."""
    text = (_REPO_ROOT / "src/nucleus_utils/shell/default.nix").read_text(
        encoding="utf-8"
    )
    start = text.index("            mkdir() {")
    end = text.index("\n            }", start) + len("\n            }")
    rendered = "\n".join(
        line.removeprefix("            ") for line in text[start:end].splitlines()
    )
    return rendered.replace("''${", "${")


def _run_default_mkdir(
    tmp_path: Path,
    arguments: str,
    environment_variables: Mapping[str, str],
    *,
    mark_status: int = 0,
) -> tuple[int, list[str], Path]:
    """Run the rendered Darwin mkdir function in zsh against a fake nucleus."""
    zsh = require_tool("zsh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    log = tmp_path / "nucleus.log"
    fake_nucleus = fake_bin / "nucleus"
    fake_nucleus.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "$NUCLEUS_MARK_LOG"\nexit {mark_status}\n',
        encoding="utf-8",
    )
    fake_nucleus.chmod(0o755)
    cwd = tmp_path / "project"
    cwd.mkdir(exist_ok=True)
    env = dict(os.environ)
    env.pop("NUCLEUS_ICLOUD_EXCLUDED_NAMES", None)
    env.pop("NUCLEUS_ICLOUD_MANAGED_ROOTS", None)
    env["NUCLEUS_MARK_LOG"] = str(log)
    env["PATH"] = f"{fake_bin}{os.pathsep}{env.get('PATH', '')}"
    env.update(environment_variables)
    script = (
        f"{_default_nix_mkdir_function()}\n"
        f"mkdir {arguments}\n"
        'printf "status=%s\\n" "$?"\n'
    )
    completed = subprocess.run(
        (zsh, "-c", script),
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    status_line = [
        line for line in completed.stdout.splitlines() if line.startswith("status=")
    ]
    assert len(status_line) == 1, completed.stdout
    status = int(status_line[0].split("=", 1)[1])
    log_lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return status, log_lines, cwd


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin zsh mkdir hook only")
def test_default_mkdir_runs_bin_mkdir_and_marks_once(tmp_path: Path) -> None:
    """Darwin mkdir creates directly, then invokes zsh-mkdir-mark once."""
    status, log_lines, cwd = _run_default_mkdir(
        tmp_path,
        "-p target",
        {
            "NUCLEUS_ICLOUD_EXCLUDED_NAMES": '["target"]',
            "NUCLEUS_ICLOUD_MANAGED_ROOTS": '["project"]',
        },
    )
    assert status == 0
    assert (cwd / "target").is_dir()
    assert log_lines == [f"utils shell zsh-mkdir-mark {cwd} -p target"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin zsh mkdir hook only")
def test_default_mkdir_propagates_mark_failure(tmp_path: Path) -> None:
    """A failing mark helper status becomes the mkdir function's status."""
    status, log_lines, cwd = _run_default_mkdir(
        tmp_path,
        "-p target",
        {
            "NUCLEUS_ICLOUD_EXCLUDED_NAMES": '["target"]',
            "NUCLEUS_ICLOUD_MANAGED_ROOTS": '["project"]',
        },
        mark_status=3,
    )
    assert status == 3
    assert (cwd / "target").is_dir()
    assert log_lines == [f"utils shell zsh-mkdir-mark {cwd} -p target"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin zsh mkdir hook only")
def test_default_mkdir_failure_skips_mark_helper(tmp_path: Path) -> None:
    """A failed /bin/mkdir returns immediately without calling the mark helper."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "target").mkdir()
    status, log_lines, _cwd = _run_default_mkdir(
        tmp_path,
        "target",
        {
            "NUCLEUS_ICLOUD_EXCLUDED_NAMES": '["target"]',
            "NUCLEUS_ICLOUD_MANAGED_ROOTS": '["project"]',
        },
    )
    assert status != 0
    assert log_lines == []


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin zsh mkdir hook only")
@pytest.mark.parametrize(
    "environment_variables",
    [
        {},
        {"NUCLEUS_ICLOUD_EXCLUDED_NAMES": '["target"]'},
        {"NUCLEUS_ICLOUD_MANAGED_ROOTS": '["project"]'},
        {
            "NUCLEUS_ICLOUD_EXCLUDED_NAMES": '["target"]',
            "NUCLEUS_ICLOUD_MANAGED_ROOTS": "",
        },
    ],
)
def test_default_mkdir_unconfigured_icloud_skips_mark_helper(
    tmp_path: Path, environment_variables: Mapping[str, str]
) -> None:
    """A missing or empty iCloud marker skips the Python mark helper."""
    status, log_lines, cwd = _run_default_mkdir(
        tmp_path, "-p target", environment_variables
    )
    assert status == 0
    assert (cwd / "target").is_dir()
    assert log_lines == []
