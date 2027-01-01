"""The managed block in the PowerShell profile and the PSSA settings link."""

import json
import re
import sys
from pathlib import Path

from nucleus_logs import activity
from nucleus_windows import shell_profile
from tests.scripts_support import capture, environment, require_tool

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""Repository root inferred from this test module's path."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The shared profile the block is spliced from."""
_SHARED = (
    "# profile\n__NUCLEUS_PREPEND_PATH__\n__NUCLEUS_APPEND_PATH__\n"
    "__NUCLEUS_LLVM_BIN_DIR__\n"
)

"""The real shared profile template in the repository."""
_REAL_SHARED_PROFILE = (
    Path(__file__).resolve().parents[3] / "src/nucleus_utils/shell/profile.ps1.in"
)

"""The line that registers the nucleus command completer."""
_COMPLETER_MARKER = "Register-ArgumentCompleter -CommandName nucleus -ScriptBlock {"

"""The Python source the profile's nucleus shim runs in behavior tests."""
_LAUNCHER_SOURCE = (
    "import sys\n"
    "from nucleus import Invocation\n"
    "from nucleus_utils.cli import main\n"
    "args = tuple(sys.argv[1:])\n"
    "raise SystemExit(main(Invocation(args[0], args[1:], frozenset(), {})))\n"
)

"""The stub completion environment the PowerShell behavior tests inject."""
_COMPLETER_PREAMBLE = """
$nucleusCommands = @('ai', 'apply', 'gc', 'logs')
$nucleusRootFlags = @('--non-interactive')
$nucleusGcCommands = @('list', 'clean')
$nucleusGcFlags = @('--help', '--json')
"""

"""The POSIX-only tokens the shared template carries."""
_POSIX_TOKENS = (
    "__MANAGED_PREPEND_PATH__",
    "__MANAGED_APPEND_PATH__",
    "__ENV_CC__",
    "__ENV_CXX__",
    "__ENV_LD__",
    "__ENV_SSH_AUTH_SOCK__",
    "__DEFAULT_DEV_TOOLS_PATH__",
    "__SSH_AGENT_TTY_BIN__",
    "__GPG_CONNECT_AGENT_BIN__",
    "__AGENT_ENV_VAR_NAMES__",
    "__AGENT_DEVIN_POSIX_PATH__",
)


class _Fakes:
    """Every effect the convergence needs, over a real temporary tree."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.links: list[tuple[str, Path]] = []
        self.removed: list[Path] = []
        self.written: list[tuple[Path, list[str]]] = []

    def effects(self) -> shell_profile._Effects:
        """Return the effects bound to these fakes."""
        return shell_profile._Effects(
            deploy_link=self.deploy_link,
            exists=lambda path: path.exists() or path.is_symlink(),
            read=lambda path: path.read_text() if path.exists() else "shared body\n",
            remove=self.remove,
            write=self.write,
        )

    def deploy_link(
        self, label, user, config_name, relative, repo_root, target
    ) -> None:
        """Record the settings link."""
        self.links.append((label, target))

    def remove(self, path: Path) -> None:
        """Record the removal and perform it."""
        self.removed.append(path)
        path.unlink()

    def write(self, path: Path, lines) -> None:
        """Record the write and perform it."""
        self.written.append((path, list(lines)))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")


def test_the_block_is_fenced_by_exact_sentinels():
    """The block opens and closes on the exact sentinel text."""
    lines = shell_profile.block(_SHARED, (), (), r"C:\LLVM\bin")
    assert lines[0] == shell_profile._START
    assert lines[-1] == shell_profile._END


def test_each_append_component_becomes_a_guarded_assignment():
    """One component yields a definition, a guard, and an append."""
    lines = shell_profile.block(_SHARED, (), (".cargo\\bin",), r"C:\LLVM\bin")
    body = "\n".join(lines)
    assert '$cargoBinDir = Join-Path $env:USERPROFILE ".cargo\\bin"' in body
    assert 'if ($env:PATH -notlike "*$cargoBinDir*") {' in body
    assert '$env:PATH = "$env:PATH;$cargoBinDir"' in body


def test_a_prepend_component_goes_before_the_default_path():
    """The prepend side puts the directory first."""
    lines = shell_profile.block(_SHARED, (".bun\\bin",), (), r"C:\LLVM\bin")
    assert '$env:PATH = "$bunBinDir;$env:PATH"' in "\n".join(lines)


def _complete(tmp_path: Path, tokens: tuple[str, ...], word: str) -> list[str]:
    """Run the profile's nucleus completer in pwsh and return its candidates."""
    profile = _REAL_SHARED_PROFILE.read_text(encoding="utf-8")
    start = profile.index(_COMPLETER_MARKER)
    body = profile[start:].replace(_COMPLETER_MARKER, "$nucleusCompleter = {", 1)
    invocation = f"""
$tokens = @({", ".join(repr(token) for token in tokens)})
$ast = [pscustomobject]@{{
  CommandElements = @($tokens | ForEach-Object {{
    [pscustomobject]@{{ Extent = [pscustomobject]@{{ Text = $_ }} }}
  }})
}}
$result = & $nucleusCompleter 'nucleus' '' {word!r} $ast $null
@($result | ForEach-Object {{ [string]$_ }}) -join [Environment]::NewLine
"""
    script = _COMPLETER_PREAMBLE + body + invocation
    path = tmp_path / "completer.ps1"
    path.write_text(script, encoding="utf-8")
    completed = capture(
        (
            require_tool("pwsh"),
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(path),
        ),
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stderr
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def test_completer_offers_root_flags_before_the_command(tmp_path: Path) -> None:
    """Typing a root flag prefix before any command offers the root flag."""
    lines = _complete(tmp_path, ("nucleus", "--non"), "--non")
    assert "--non-interactive" in lines
    assert "apply" not in lines


def test_completer_skips_a_leading_root_flag_and_lists_commands(
    tmp_path: Path,
) -> None:
    """A leading root flag is skipped and the command list is offered."""
    lines = _complete(tmp_path, ("nucleus", "--non-interactive"), "")
    assert "apply" in lines
    assert "gc" in lines


def test_completer_resolves_the_command_after_a_leading_root_flag(
    tmp_path: Path,
) -> None:
    """The command word after a root flag selects that command's completions."""
    lines = _complete(tmp_path, ("nucleus", "--non-interactive", "gc"), "")
    assert "list" in lines
    assert "clean" in lines


def test_the_real_shared_template_clears_posix_tokens_and_substitutes_windows_tokens():
    """The shared template renders with no placeholder and the Windows values in place."""
    shared = _REAL_SHARED_PROFILE.read_text(encoding="utf-8")
    lines = shell_profile.block(
        shared, (".bun\\bin",), (".cargo\\bin",), r"C:\LLVM\bin"
    )
    body = "\n".join(lines)
    assert set(shell_profile._POSIX_TOKENS) == set(_POSIX_TOKENS)
    for token in _POSIX_TOKENS:
        assert token in shared
        assert token not in body
    assert re.search(r"__[A-Z0-9_]+__", body) is None
    assert '$bunBinDir = Join-Path $env:USERPROFILE ".bun\\bin"' in body
    assert '$cargoBinDir = Join-Path $env:USERPROFILE ".cargo\\bin"' in body
    assert r'$llvmBinDir = "C:\LLVM\bin"' in body


def test_shared_profile_delegates_git_hooks_to_the_generic_verb() -> None:
    """The profile calls the shared hook verb and owns no prek installer."""
    text = _REAL_SHARED_PROFILE.read_text(encoding="utf-8")
    assert "nucleus utils shell hook chpwd $Directory" in text
    assert "Invoke-NucleusHookIfNeeded" in text
    assert "Invoke-PrekHookInstallIfNeeded" not in text
    assert "__nucleusPrek" not in text
    assert "prek install" not in text
    assert "rev-parse --show-toplevel" not in text
    assert "Get-Command prek" not in text


def test_shared_profile_warnings_route_through_shell_log() -> None:
    """Profile diagnostics log through ``nucleus utils shell log``."""
    text = _REAL_SHARED_PROFILE.read_text(encoding="utf-8")
    assert "function Write-NucleusShellLog" in text
    assert "nucleus utils shell log shell $Level $Message" in text
    prefixed_warnings = [
        line.strip()
        for line in text.splitlines()
        if line.lstrip().startswith('Write-Warning "nucleus: __NUCLEUS_SHELL_LABEL__:')
    ]
    assert prefixed_warnings == [
        'Write-Warning "nucleus: __NUCLEUS_SHELL_LABEL__: warning: $Message"'
    ]
    prefixed_errors = [
        line.strip()
        for line in text.splitlines()
        if line.lstrip().startswith('Write-Error "nucleus: __NUCLEUS_SHELL_LABEL__:')
    ]
    assert prefixed_errors == [
        'Write-Error "nucleus: __NUCLEUS_SHELL_LABEL__: error: $Message" -ErrorAction Stop'
    ]
    assert "Write-NucleusShellLog -Level 'warning' -Message $Message" in text
    assert "Write-NucleusShellLog -Level 'error' -Message $Message" in text
    for prefix in (
        'Write-NucleusShellWarning "system-wide Python is banned',
        'Write-NucleusShellWarning "system-wide pip is banned',
        'Write-NucleusShellWarning "system-wide npm is not used',
        'Write-NucleusShellWarning "system-wide npx is not used',
        'Write-NucleusShellWarning "system-wide Node.js is not used',
        'Write-NucleusShellWarning "corepack is not used',
        'Write-NucleusShellWarning "managed bun is unavailable',
        'Write-NucleusShellWarning "managed cargo is unavailable',
        'Write-NucleusShellWarning "managed rustc is unavailable',
        'Write-NucleusShellWarning "managed uv is unavailable',
        'Write-NucleusShellError "srt, the sandbox runtime, is required',
        'Write-NucleusShellError "pi is not installed',
    ):
        assert prefix in text, prefix
    env_log = (
        "Write-NucleusShellLog -Level 'warning' -Message "
        "'env_litellm_master_key is empty, LITELLM_MASTER_KEY not exported'"
    )
    env_print = (
        "[Console]::Error.WriteLine('nucleus: __NUCLEUS_SHELL_LABEL__: warning: "
        "env_litellm_master_key is empty, LITELLM_MASTER_KEY not exported')"
    )
    assert env_log in text
    assert text.index(env_log) < text.index(env_print)
    ghostscript_log = (
        "Write-NucleusShellLog -Level 'error' -Message \"Ghostscript CLI not found. "
        'Expected one of: gs, gswin64c, gswin32c"'
    )
    ghostscript_throw = (
        'throw "nucleus: __NUCLEUS_SHELL_LABEL__: error: Ghostscript CLI not found. '
        'Expected one of: gs, gswin64c, gswin32c"'
    )
    assert ghostscript_log in text
    assert text.index(ghostscript_log) < text.index(ghostscript_throw)


def _ps_quote(value: str) -> str:
    """Return ``value`` as a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _profile_function_header(profile: Path) -> str:
    """Return the PowerShell preamble that parses the profile AST."""
    return (
        "Set-StrictMode -Version Latest\n"
        "$ErrorActionPreference = 'Stop'\n"
        f"$profilePath = {_ps_quote(str(profile))}\n"
        "$tokens = $null; $errors = $null\n"
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile("
        "$profilePath, [ref]$tokens, [ref]$errors)\n"
        "if ($errors.Count -gt 0) { throw ("
        "$errors | ForEach-Object Message | Join-String -Separator '; ') }\n"
    )


def _rendered_profile(tmp_path: Path) -> Path:
    """Render the real shared template with its tokens substituted into a profile file."""
    shared = _REAL_SHARED_PROFILE.read_text(encoding="utf-8")
    profile = tmp_path / "profile.ps1"
    profile.write_text(
        "\n".join(shell_profile.block(shared, (), (), "")) + "\n", encoding="utf-8"
    )
    return profile


def test_profile_hook_verb_memoizes_directories_and_calls_generic_hook(
    tmp_path: Path,
) -> None:
    """The profile hook calls the generic verb once per new directory."""
    pwsh = require_tool("pwsh")
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    script = (
        _profile_function_header(_rendered_profile(tmp_path))
        + "$fn = $ast.FindAll({ param($n) "
        "$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
        "-and $n.Name -eq 'Invoke-NucleusHookIfNeeded' }, $true) "
        "| Select-Object -First 1\n"
        "if (-not $fn) { throw 'Invoke-NucleusHookIfNeeded not found in profile.ps1.in' }\n"
        ". ([scriptblock]::Create($fn.Extent.Text))\n"
        "$script:__nucleusHookCheckedDirs = @{}\n"
        "$script:calls = @()\n"
        "function global:nucleus { param("
        "[Parameter(ValueFromRemainingArguments = $true)][string[]]$CommandArgs) "
        "$script:calls += ($CommandArgs -join '|') }\n"
        f"$first = {_ps_quote(str(first))}\n"
        f"$second = {_ps_quote(str(second))}\n"
        "Set-Location $first\n"
        "Invoke-NucleusHookIfNeeded\n"
        "Invoke-NucleusHookIfNeeded\n"
        "Set-Location $second\n"
        "Invoke-NucleusHookIfNeeded\n"
        "Invoke-NucleusHookIfNeeded\n"
        "$script:calls | ConvertTo-Json -Compress\n"
    )
    script_path = tmp_path / "hook-case.ps1"
    script_path.write_text(script, encoding="utf-8")
    completed = capture(
        (pwsh, "-NoProfile", "-NonInteractive", "-File", str(script_path)),
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert json.loads(completed.stdout) == [
        f"utils|shell|hook|chpwd|{first}",
        f"utils|shell|hook|chpwd|{second}",
    ]


def test_profile_warning_and_error_helpers_log_plain_shell_lines(
    tmp_path: Path,
) -> None:
    """Profile warning and error helpers write plain shell log lines."""
    pwsh = require_tool("pwsh")
    launcher = tmp_path / "launcher.py"
    launcher.write_text(_LAUNCHER_SOURCE, encoding="utf-8")
    script = (
        _profile_function_header(_rendered_profile(tmp_path))
        + "$names = @('Write-NucleusShellLog', 'Write-NucleusShellWarning', "
        "'Write-NucleusShellError')\n"
        "$defs = $ast.FindAll({ param($n) "
        "$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
        "-and $names -contains $n.Name }, $true)\n"
        "if ($defs.Count -ne 3) { throw 'shell log helpers not found in profile.ps1.in' }\n"
        "foreach ($fn in $defs) { . ([scriptblock]::Create($fn.Extent.Text)) }\n"
        f"$python = {_ps_quote(sys.executable)}\n"
        f"$launcher = {_ps_quote(str(launcher))}\n"
        "function global:nucleus { param("
        "[Parameter(ValueFromRemainingArguments = $true)][string[]]$CommandArgs) "
        "& $python $launcher @CommandArgs }\n"
        "Write-NucleusShellWarning 'system-wide Python is banned.'\n"
        "$caught = $false\n"
        "try { Write-NucleusShellError 'nucleus command failed' } catch { $caught = $true }\n"
        'Write-Output "error-caught=$caught"\n'
    )
    script_path = tmp_path / "log-case.ps1"
    script_path.write_text(script, encoding="utf-8")
    log_dir = tmp_path / "logs"
    completed = capture(
        (pwsh, "-NoProfile", "-NonInteractive", "-File", str(script_path)),
        cwd=tmp_path,
        env=environment(
            NUCLEUS_LOG_DIR=str(log_dir),
            NUCLEUS_REPO_ROOT=None,
            PYTHONPATH=str(_REPO_ROOT / "src"),
            VIRTUAL_ENV=None,
            CONDA_PREFIX=None,
        ),
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    output = completed.stdout + completed.stderr
    assert "error-caught=True" in output
    assert (
        "nucleus: shell integration: warning: system-wide Python is banned." in output
    )
    path = log_dir / "shell-shell.log"
    records = [
        activity.decode_plain("shell-shell", line, path=str(path), line_number=index)
        for index, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
    ]
    assert [(record.level, record.message) for record in records] == [
        ("warning", "system-wide Python is banned."),
        ("error", "nucleus command failed"),
    ]


def test_enabled_writes_the_block_and_deploys_the_link(tmp_path):
    """The enable path writes the block and links the analyser settings."""
    fakes = _Fakes()
    profile = tmp_path / "Microsoft.PowerShell_profile.ps1"
    shell_profile.converge(
        tmp_path / "repo",
        "someuser",
        enabled=True,
        profiles=(profile,),
        append=(".cargo\\bin",),
        llvm_bin=r"C:\LLVM\bin",
        effects=fakes.effects(),
    )
    assert shell_profile._START in profile.read_text()
    assert [label for label, _ in fakes.links] == ["pwsh-pssa"]


def test_an_existing_block_is_replaced_not_duplicated(tmp_path):
    """A re-run leaves exactly one block."""
    fakes = _Fakes()
    profile = tmp_path / "Microsoft.PowerShell_profile.ps1"
    profile.write_text(
        f"user line\n{shell_profile._START}\nstale\n{shell_profile._END}\n"
    )
    shell_profile.converge(
        tmp_path / "repo",
        "someuser",
        enabled=True,
        profiles=(profile,),
        llvm_bin=r"C:\LLVM\bin",
        effects=fakes.effects(),
    )
    text = profile.read_text()
    assert text.count(shell_profile._START) == 1
    assert "stale" not in text
    assert "user line" in text


def test_an_unrecognised_sentinel_is_left_alone(tmp_path):
    """A block with older wording belongs to the user and is not stripped."""
    fakes = _Fakes()
    profile = tmp_path / "Microsoft.PowerShell_profile.ps1"
    older = "# >>> begin nucleus-managed: old wording >>>"
    profile.write_text(f"{older}\nmine\n")
    shell_profile.converge(
        tmp_path / "repo",
        "someuser",
        enabled=True,
        profiles=(profile,),
        llvm_bin=r"C:\LLVM\bin",
        effects=fakes.effects(),
    )
    assert older in profile.read_text()


def test_disable_strips_the_block_and_removes_the_link(tmp_path):
    """The disable path leaves only the user's own lines."""
    fakes = _Fakes()
    profile = tmp_path / "Microsoft.PowerShell_profile.ps1"
    profile.write_text(f"mine\n{shell_profile._START}\nmanaged\n{shell_profile._END}\n")
    settings = profile.parent / shell_profile._SETTINGS
    settings.write_text("x")
    shell_profile.converge(
        tmp_path / "repo",
        "someuser",
        enabled=False,
        profiles=(profile,),
        llvm_bin=r"C:\LLVM\bin",
        effects=fakes.effects(),
    )
    assert profile.read_text().strip() == "mine"
    assert settings in fakes.removed
    assert fakes.links == []


def test_a_profile_holding_only_the_block_is_removed(tmp_path):
    """A profile this step hollowed out is removed rather than left empty."""
    fakes = _Fakes()
    profile = tmp_path / "Microsoft.PowerShell_profile.ps1"
    profile.write_text(f"{shell_profile._START}\nmanaged\n{shell_profile._END}\n")
    shell_profile.converge(
        tmp_path / "repo",
        "someuser",
        enabled=False,
        profiles=(profile,),
        llvm_bin=r"C:\LLVM\bin",
        effects=fakes.effects(),
    )
    assert profile in fakes.removed


def test_the_two_profiles_are_deduplicated(tmp_path):
    """Both profile paths are converged once each."""
    fakes = _Fakes()
    one = tmp_path / "a.ps1"
    two = tmp_path / "b.ps1"
    shell_profile.converge(
        tmp_path / "repo",
        "someuser",
        enabled=True,
        profiles=(one, two, one),
        llvm_bin=r"C:\LLVM\bin",
        effects=fakes.effects(),
    )
    assert [path for path, _ in fakes.written] == [one, two]
