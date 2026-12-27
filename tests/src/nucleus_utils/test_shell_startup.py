"""Tests for the Python handlers behind the minimal zsh startup shim."""

import io
import os
import sys
import types
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO

import pytest

from nucleus.core import process, stream
from nucleus.core.cli import render_help
from nucleus_utils import shell, shell_startup
from nucleus_utils.shell_startup import Export, ScrubResult, Unset
from nucleus_utils.spec import COMMAND_SPEC
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""Repository root inferred from this test module's path."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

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
    "pi-unrestricted",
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

"""Messages managed dev tools warn when unavailable."""
_DEV_TOOL_WARNINGS: Mapping[str, str] = {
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

"""Exact Python ban message."""
_PYTHON_BAN = (
    "shell: error: system-wide Python is banned to prevent accidental modifications.\n"
    "         Use one of these approaches instead:\n"
    "         - nix develop     (activate project devShell with scoped Python)\n"
    "         - uv run <cmd>    (run Python via uv package manager)\n"
    "         - uv venv         (create per-project venv managed by uv)\n"
    "         - ./venv/bin/python (use pre-existing project venv)\n"
)

"""Exact pip ban message."""
_PIP_BAN = (
    "shell: error: system-wide pip is banned to prevent breaking system dependencies.\n"
    "         Use one of these approaches instead:\n"
    "         - nix develop     (activate project devShell with scoped Python+pip)\n"
    "         - uv pip install  (use uv to manage project dependencies)\n"
    "         - uv venv         (create per-project venv managed by uv)\n"
    "         - ./venv/bin/pip  (use pre-existing project venv)\n"
)

"""Exact error message when srt is absent."""
_SRT_REQUIRED = (
    "error: srt (sandbox-runtime) is required but not installed. "
    "Run 'nucleus apply' to install it.\n"
)

"""The NODE_OPTIONS flag scoped to the srt-wrapped pi child."""
_NODE_OPTIONS_FLAG = "--network-family-autoselection-attempt-timeout=10000"


def _install_spawn(
    monkeypatch: pytest.MonkeyPatch, *, returncode: int = 0
) -> list[tuple[tuple[str, ...], Path | None, Mapping[str, str] | None]]:
    """Patch ``stream.run`` to record spawns and return one status."""
    calls: list[tuple[tuple[str, ...], Path | None, Mapping[str, str] | None]] = []

    def fake_run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        unset_env: Sequence[str] = (),
        check: bool = False,
        stdio: stream.Stdio = stream.Stdio.PIPE,
        out: TextIO | None = None,
        err: TextIO | None = None,
    ) -> process.Completed:
        """Record one spawn and return the configured status."""
        calls.append((tuple(argv), cwd, env))
        return process.Completed(
            argv=tuple(argv), returncode=returncode, stdout="", stderr=""
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)
    return calls


def _patch_which(
    monkeypatch: pytest.MonkeyPatch, executables: Mapping[str, str | None]
) -> None:
    """Patch PATH lookups to return the configured executable for each name."""
    monkeypatch.setattr(
        shell_startup.shutil, "which", lambda name: executables.get(name)
    )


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
            "this shell inherited nix store paths that no longer exist; dropped: "
            f"NIX_CC={_DEAD_STORE}/bin/cc"
        ),
        (
            "those devShell tools are gone; re-enter the devShell "
            "(direnv reload, or exit and re-enter) to restore them."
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
            "this shell inherited nix store paths that no longer exist; dropped: "
            f"NIX_FLAGS={_DEAD_STORE}/bin/ld"
        ),
        (
            "those devShell tools are gone; re-enter the devShell "
            "(direnv reload, or exit and re-enter) to restore them."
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
            "this shell inherited nix store paths that no longer exist; dropped: "
            f"NIX_CFLAGS_COMPILE={_DEAD_STORE}/b"
        ),
        (
            "those devShell tools are gone; re-enter the devShell "
            "(direnv reload, or exit and re-enter) to restore them."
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
            "this shell inherited nix store paths that no longer exist; dropped: "
            "PATH (1 of 6 entries)"
        ),
    )


def test_scrub_preserves_empty_colon_entries_and_non_hash_store_components() -> None:
    """Empty entries and a non-hash store segment survive when another entry dies."""
    raw = f":/nix/store/not-a-hash/bin:{_DEAD_STORE}/bin:/usr/bin"
    result = shell_startup.scrub_environment({"PATH": raw}, lambda _path: False)

    assert result.actions == (Export("PATH", ":/nix/store/not-a-hash/bin:/usr/bin"),)
    assert result.messages == (
        (
            "this shell inherited nix store paths that no longer exist; dropped: "
            "PATH (1 of 4 entries)"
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
            "this shell inherited nix store paths that no longer exist; dropped: "
            "LIBRARY_PATH (1 of 2 entries)"
        ),
        "toolchain paths are stale; run nucleus apply to converge stable symlinks.",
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
            "this shell inherited nix store paths that no longer exist; dropped: "
            f"NIX_SSL_CERT_FILE={_DEAD_STORE}/certs/ca.pem"
        ),
        (
            "those devShell tools are gone; re-enter the devShell "
            "(direnv reload, or exit and re-enter) to restore them."
        ),
        "toolchain paths are stale; run nucleus apply to converge stable symlinks.",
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
        "this shell inherited nix store paths that no longer exist; dropped: "
        f"PATH (1 of 2 entries), ALPHA={_DEAD_OTHER}/bin/a, "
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
    assert captured.err == "report line\n"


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
    monkeypatch.setattr(shell_startup.os, "environ", {"NIX_CC": f"{_DEAD_STORE}/cc"})

    assert invoke_utils(shell, ("zsh-scrub-env",)) == 0
    captured = capsys.readouterr()
    assert captured.out == "unset\x00NIX_CC\x00"
    assert captured.err.startswith(
        "this shell inherited nix store paths that no longer exist; dropped: "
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


def test_python_with_virtualenv_runs_resolved_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VIRTUAL_ENV lets python run through its resolved PATH binary."""
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(monkeypatch, {"python": "/venv/bin/python"})
    calls = _install_spawn(monkeypatch, returncode=7)

    assert (
        invoke_utils(shell, ("zsh-run-command", "python", "/default", "-c", "print(1)"))
        == 7
    )
    assert calls == [(("/venv/bin/python", "-c", "print(1)"), None, None)]


def test_python3_with_conda_runs_resolved_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CONDA_PREFIX also activates the scoped Python allowance."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setenv("CONDA_PREFIX", "/conda")
    _patch_which(monkeypatch, {"python3": "/conda/bin/python3"})
    calls = _install_spawn(monkeypatch)

    assert (
        invoke_utils(shell, ("zsh-run-command", "python3", "/default", "--version"))
        == 0
    )
    assert calls == [(("/conda/bin/python3", "--version"), None, None)]


def test_python_nix_store_path_is_allowed_without_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A python resolving into /nix/store is allowed without a venv."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    store_python = f"{_LIVE_STORE}/bin/python"
    _patch_which(monkeypatch, {"python": store_python})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "python", "/default", "-V")) == 0
    assert calls == [((store_python, "-V"), None, None)]


def test_python3_falls_back_to_store_python(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-store python3 falls back to python's resolution."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(
        monkeypatch,
        {"python3": "/usr/bin/python3", "python": f"{_LIVE_STORE}/bin/python"},
    )
    calls = _install_spawn(monkeypatch)

    assert (
        invoke_utils(shell, ("zsh-run-command", "python3", "/default", "-c", "x")) == 0
    )
    assert calls == [((f"{_LIVE_STORE}/bin/python", "-c", "x"), None, None)]


def test_python_without_scope_or_store_prints_ban(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """System python is blocked with the expected guidance message."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    _patch_which(monkeypatch, {"python": "/usr/bin/python"})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "python", "/default", "-V")) == 1
    assert capsys.readouterr().err == _PYTHON_BAN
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
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "python3", "/default", "-V")) == 1
    assert capsys.readouterr().err == _PYTHON_BAN
    assert calls == []


def test_python_missing_in_scope_reports_127(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A scoped python command that is missing reports status 127."""
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    _patch_which(monkeypatch, {"python": None})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "python", "/default", "-V")) == 127
    assert capsys.readouterr().err == "python: command not found\n"
    assert calls == []


def test_pip3_scoped_runs_resolved_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pip3 under a scope runs its resolved binary."""
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    _patch_which(monkeypatch, {"pip3": "/venv/bin/pip3"})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "pip3", "/default", "list")) == 0
    assert calls == [(("/venv/bin/pip3", "list"), None, None)]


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
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "pip3", "/default", "list")) == 1
    assert capsys.readouterr().err == _PIP_BAN
    assert calls == []


def test_managed_dev_tool_uses_direnv_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """DIRENV_DIR passes a PATH dev tool through unchanged."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DIRENV_DIR", "/project/.direnv")
    _patch_which(monkeypatch, {"bun": "/devshell/bin/bun"})
    calls = _install_spawn(monkeypatch, returncode=4)

    assert invoke_utils(shell, ("zsh-run-command", "bun", "/default", "add", "x")) == 4
    assert calls == [(("/devshell/bin/bun", "add", "x"), None, None)]


def test_cargo_uses_rust_toolchain_file_in_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """cargo with rust-toolchain.toml in the cwd runs the PATH binary."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "rust-toolchain.toml").write_text(
        '[toolchain]\nchannel = "stable"\n', encoding="utf-8"
    )
    monkeypatch.delenv("DIRENV_DIR", raising=False)
    _patch_which(monkeypatch, {"cargo": "/rust/bin/cargo"})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "cargo", "/default", "check")) == 0
    assert calls == [(("/rust/bin/cargo", "check"), None, None)]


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
    calls = _install_spawn(monkeypatch, returncode=6)

    assert (
        invoke_utils(shell, ("zsh-run-command", "uv", str(default_root), "run", "x"))
        == 6
    )
    assert calls == [((str(fallback), "run", "x"), None, None)]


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
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", name, str(tmp_path), "arg")) == 1
    assert capsys.readouterr().err == expected
    assert calls == []


def test_managed_dev_tool_child_status_127_triggers_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A 127 child status is treated as unavailable and mapped to warning status."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DIRENV_DIR", raising=False)
    _patch_which(monkeypatch, {"bun": "/dev/bin/bun"})
    monkeypatch.setenv("DIRENV_DIR", "/dev")
    calls = _install_spawn(monkeypatch, returncode=127)

    assert invoke_utils(shell, ("zsh-run-command", "bun", str(tmp_path), "x")) == 1
    assert capsys.readouterr().err == _DEV_TOOL_WARNINGS["bun"]
    assert len(calls) == 1


@pytest.mark.parametrize(
    "extra_args",
    [(), ("--help",), ("-c", "echo hi"), ("--", "--raw")],
)
def test_pi_wraps_srt_and_forwards_exact_arguments(
    monkeypatch: pytest.MonkeyPatch,
    extra_args: tuple[str, ...],
) -> None:
    """pi runs srt with a -- separator and exact forwarded arguments."""
    monkeypatch.delenv("NODE_OPTIONS", raising=False)
    _patch_which(monkeypatch, {"srt": "/srt/bin/srt"})
    calls = _install_spawn(monkeypatch, returncode=7)

    assert invoke_utils(shell, ("zsh-run-command", "pi", "/default", *extra_args)) == 7
    assert len(calls) == 1
    argv, cwd, env = calls[0]
    assert argv == ("/srt/bin/srt", "command", "pi", "--", *extra_args)
    assert cwd is None
    assert env is not None
    assert env["NODE_OPTIONS"] == _NODE_OPTIONS_FLAG


def test_pi_appends_node_options_without_mutating_parent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An existing NODE_OPTIONS is appended in the child only."""
    monkeypatch.setenv("NODE_OPTIONS", "--trace-warnings")
    _patch_which(monkeypatch, {"srt": "/srt/bin/srt"})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "pi", "/default", "--help")) == 0
    assert os.environ["NODE_OPTIONS"] == "--trace-warnings"
    argv, _cwd, env = calls[0]
    assert argv == ("/srt/bin/srt", "command", "pi", "--", "--help")
    assert env is not None
    assert env["NODE_OPTIONS"] == f"--trace-warnings {_NODE_OPTIONS_FLAG}"


def test_pi_missing_srt_reports_error_and_returns_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing srt prints the expected message and runs nothing."""
    _patch_which(monkeypatch, {"srt": None})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-run-command", "pi", "/default", "--help")) == 1
    assert capsys.readouterr().err == _SRT_REQUIRED
    assert calls == []


def test_pi_unrestricted_resolves_real_pi_and_forwards_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pi-unrestricted runs the PATH-resolved pi application directly."""
    _patch_which(monkeypatch, {"pi": "/real/bin/pi"})
    calls = _install_spawn(monkeypatch, returncode=3)

    assert (
        invoke_utils(
            shell,
            (
                "zsh-run-command",
                "pi-unrestricted",
                "/default",
                "--help",
                "--raw",
            ),
        )
        == 3
    )
    assert calls == [(("/real/bin/pi", "--help", "--raw"), None, None)]


def test_pi_unrestricted_missing_pi_reports_127(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing pi reports command-not-found status 127."""
    _patch_which(monkeypatch, {"pi": None})
    calls = _install_spawn(monkeypatch)

    assert (
        invoke_utils(
            shell, ("zsh-run-command", "pi-unrestricted", "/default", "--help")
        )
        == 127
    )
    assert capsys.readouterr().err == "pi: command not found\n"
    assert calls == []


def test_spawn_file_not_found_reports_127(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A vanished resolved executable reports command-not-found status 127."""
    _patch_which(monkeypatch, {"pi": "/missing/bin/pi"})

    def missing(argv: Sequence[str], **_kwargs: object) -> None:
        """Raise the error a vanished executable produces."""
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(shell_startup.stream, "run", missing)

    assert (
        invoke_utils(
            shell, ("zsh-run-command", "pi-unrestricted", "/default", "--help")
        )
        == 127
    )
    assert capsys.readouterr().err == "/missing/bin/pi: command not found\n"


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
    calls = _install_spawn(monkeypatch)
    _patch_which(monkeypatch, {})

    assert invoke_utils(shell, ("zsh-run-command", name, "/default", "x")) == 1
    assert capsys.readouterr().err == expected
    assert calls == []


def test_unknown_wrapper_reports_error_and_returns_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unrecognized wrapper fails loudly rather than silently spawning."""
    calls = _install_spawn(monkeypatch)
    _patch_which(monkeypatch, {})

    assert invoke_utils(shell, ("zsh-run-command", "ifconfig", "/default")) == 1
    assert (
        capsys.readouterr().err == "shell: error: unknown wrapper command: ifconfig\n"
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


def test_zsh_hook_prek_installs_once_per_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """prek runs once for a repo with prek.toml and is memoized per session."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "prek.toml").write_text("[repos]\n", encoding="utf-8")
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls: list[tuple[tuple[str, ...], Path | None]] = []

    def fake_run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        unset_env: Sequence[str] = (),
        check: bool = False,
        stdio: stream.Stdio = stream.Stdio.PIPE,
        out: TextIO | None = None,
        err: TextIO | None = None,
    ) -> process.Completed:
        """Record git and prek calls and return success."""
        calls.append((tuple(argv), cwd))
        stdout = f"{repo}\n" if argv[0] == "/fake/git" else ""
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)

    assert shell_startup.zsh_hook("chpwd", repo, "session") == 0
    assert shell_startup.zsh_hook("chpwd", repo, "session") == 0

    prek_calls = [call for call in calls if call[0][0] == "/fake/prek"]
    assert prek_calls == [(("/fake/prek", "install", "--quiet"), repo)]
    assert len([call for call in calls if call[0][0] == "/fake/git"]) == 2
    assert capsys.readouterr().err == ""


def test_zsh_hook_prek_failure_reports_once(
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

    def fake_run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record calls and fail the prek install with status 3."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv),
            returncode=0 if argv[0] == "/fake/git" else 3,
            stdout=f"{repo}\n" if argv[0] == "/fake/git" else "",
            stderr="",
        )

    monkeypatch.setattr(shell_startup.stream, "run", fake_run)

    assert shell_startup.zsh_hook("startup", repo, "session") == 0
    assert shell_startup.zsh_hook("chpwd", repo, "session") == 0
    assert [call for call in calls if call[0] == "/fake/prek"] == [
        ("/fake/prek", "install", "--quiet")
    ]
    assert capsys.readouterr().err == (
        f"prek: error: failed to install hooks in {repo} (exit 3)\n"
    )


def test_shell_startup_probes_stream_live(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """The git probe and prek install announce and stream through live children."""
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
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        unset_env: Sequence[str] = (),
        check: bool = False,
        stdio: stream.Stdio = stream.Stdio.PIPE,
        out: TextIO | None = None,
        err: TextIO | None = None,
    ) -> process.Completed:
        """Run a portable stand-in with the live options the hook selected."""
        calls.append(
            (
                tuple(argv),
                {
                    "display": display,
                    "label": label,
                    "cwd": cwd,
                    "check": check,
                    "stdio": stdio,
                    "out": out,
                    "err": err,
                },
            )
        )
        child = probe_code if argv[0] == "/fake/git" else prek_code
        return real_run(
            (sys.executable, "-c", child),
            display=display,
            label=label,
            cwd=cwd,
            env=env,
            unset_env=unset_env,
            check=check,
            stdio=stdio,
            out=out,
            err=err,
        )

    monkeypatch.setattr(shell_startup.stream, "run", run)

    assert shell_startup.zsh_hook("chpwd", repo, "session") == 0

    assert [call[0][0] for call in calls] == ["/fake/git", "/fake/prek"]
    probe_options = calls[0][1]
    assert probe_options["display"] is shell_startup.stream.Display.LIVE
    assert probe_options["label"] == "shell"
    assert probe_options["check"] is False
    assert probe_options["out"] is sys.stderr
    assert probe_options["err"] is sys.stderr
    prek_options = calls[1][1]
    assert prek_options["display"] is shell_startup.stream.Display.LIVE
    assert prek_options["label"] == "shell"
    assert prek_options["cwd"] == repo
    assert prek_options["stdio"] is shell_startup.stream.Stdio.PIPE
    captured = capfd.readouterr()
    assert "shell: running " in captured.err
    assert "shell: probe-marker" in captured.err
    assert "shell: prek-marker" in captured.out
    assert "shell: prek-err" in captured.err


def test_spawn_streams_stderr_live_under_the_shell_label(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """A wrapper child's stderr reaches the console labelled and live."""
    status = shell_startup._spawn(
        (
            sys.executable,
            "-c",
            (
                "import sys; sys.stdout.write('spawn-out\\n'); "
                "sys.stderr.write('spawn-err\\n')"
            ),
        )
    )
    captured = capfd.readouterr()
    assert status == 0
    assert "shell: spawn-out\n" in captured.out
    assert "shell: spawn-err\n" in captured.err
    assert "shell: running " in captured.err


def test_zsh_hook_prek_skips_repo_without_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A git repo without prek.toml never runs prek."""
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

    assert shell_startup.zsh_hook("chpwd", repo, "session") == 0
    assert len(calls) == 1
    assert calls[0][0] == "/fake/git"


def test_zsh_hook_skips_without_git_or_prek(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Missing git or prek short-circuits before any child process starts."""
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    calls = _install_spawn(monkeypatch)

    _patch_which(monkeypatch, {"git": None, "prek": "/fake/prek"})
    assert shell_startup.zsh_hook("chpwd", tmp_path, "session") == 0
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": None})
    assert shell_startup.zsh_hook("chpwd", tmp_path, "session") == 0
    assert calls == []


def test_zsh_hook_skips_when_git_probe_fails_or_is_empty(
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

    assert shell_startup.zsh_hook("chpwd", tmp_path, "session") == 0
    assert shell_startup.zsh_hook("chpwd", tmp_path, "session") == 0
    assert shell_startup.zsh_hook("chpwd", tmp_path, "session") == 0
    assert len(calls) == 3
    assert all(call[0] == "/fake/git" for call in calls)


def test_zsh_hook_precmd_does_not_run_prek(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The precmd event leaves the prek hook alone."""
    monkeypatch.setattr(
        shell_startup, "_session_directory", lambda _session: tmp_path / "session"
    )
    _patch_which(monkeypatch, {"git": "/fake/git", "prek": "/fake/prek"})
    calls = _install_spawn(monkeypatch)

    assert invoke_utils(shell, ("zsh-hook", "precmd", str(tmp_path))) == 0
    assert calls == []


def test_zsh_hook_refuses_bad_event_and_arguments(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unknown events and missing arguments print the `shell` verb usage."""
    assert invoke_utils(shell, ("zsh-hook", "bogus", "/tmp")) == 2
    assert capsys.readouterr().err != ""
    assert invoke_utils(shell, ("zsh-hook", "chpwd")) == 2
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
    monkeypatch.setattr(shell_startup, "run_zsh_mkdir", record("mkdir", 6))
    monkeypatch.setattr(shell_startup, "run_zsh_run_command", record("run", 4))
    monkeypatch.setattr(shell_startup, "run_zsh_scrub_env", record("scrub", 5))

    assert invoke_utils(shell, ("zsh-agent-session", "a", "b")) == 2
    assert invoke_utils(shell, ("zsh-hook", "startup", "pwd")) == 3
    assert invoke_utils(shell, ("zsh-mkdir", "/tmp", "dir")) == 6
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
        "zsh-agent-session",
        "zsh-hook",
        "zsh-mkdir",
        "zsh-run-command",
        "zsh-scrub-env",
    ):
        assert verb in render_help(COMMAND_SPEC, command=("shell",))


def test_init_zsh_renders_tokens_and_keeps_minimal_trampolines() -> None:
    """The template renders cleanly and wrapper lines forward to Python."""
    raw = (_REPO_ROOT / "src/nucleus_utils/shell/init.zsh").read_text(encoding="utf-8")
    assert "__MACOS_ICLOUD_HOOKS__" in raw
    assert raw.index("__MACOS_ICLOUD_HOOKS__") < raw.index(
        'command nucleus utils shell zsh-hook startup "$PWD"'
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
    assert 'command nucleus utils shell zsh-hook startup "$PWD"' in rendered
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
    assert 'command nucleus utils shell zsh-hook precmd "$PWD"' in text
    assert "add-zsh-hook precmd _nucleus_zsh_precmd" in text
    assert 'mkdir() { command nucleus utils shell zsh-mkdir "$PWD" "$@"; }' in text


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
    monkeypatch.setattr(shell_startup.os, "environ", {"PATH": f"{_DEAD_STORE}:\udcff"})
    stdout = types.SimpleNamespace(buffer=io.BytesIO())
    stderr = types.SimpleNamespace(buffer=io.BytesIO())
    monkeypatch.setattr(shell_startup.sys, "stdout", stdout)
    monkeypatch.setattr(shell_startup.sys, "stderr", stderr)

    assert shell_startup.run_zsh_scrub_env() == 0
    assert stdout.buffer.getvalue() == b"export\x00PATH\x00\xff\x00"
    assert b"PATH (1 of 2 entries)" in stderr.buffer.getvalue()


def test_init_zsh_scrub_apply_loop_stays_short() -> None:
    """The stale scrub apply loop handles only NUL records and shell builtins."""
    rendered = _render_init_zsh()
    start = rendered.index("while IFS= read -r -d $'\\0' _nucleus_action; do")
    end = rendered.index("done < <(command nucleus utils shell zsh-scrub-env)", start)
    loop = rendered[start:end].splitlines()
    assert len(loop) <= 24
    assert 'unset "$_nucleus_name"' in rendered[start:end]
    assert 'export "$_nucleus_name=$_nucleus_value"' in rendered[start:end]
