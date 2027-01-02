"""The PowerShell profile completions, diagnostics, and hooks follow the command surface."""

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared profile template rendered for each host."""
_PROFILE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"


def _bootstrap_case(text: str) -> str:
    """Return the bootstrap completer case body."""
    marker = "    'bootstrap' {"
    start = text.index(marker)
    end = text.index("\n    'vm' {", start)
    return text[start:end]


def test_bootstrap_completion_offers_bootstrap_flags_before_apply() -> None:
    """Before ``apply`` the completer offers the subcommands and bootstrap flags."""
    case = _bootstrap_case(_PROFILE.read_text(encoding="utf-8"))
    assert "@('deps', 'apply') | Where-Object { $_ -like \"$wordToComplete*\" }" in case
    assert (
        '$nucleusBootstrapFlags | Where-Object { $_ -like "$wordToComplete*" }' in case
    )


def test_bootstrap_completion_offers_apply_flags_after_apply() -> None:
    """After ``apply`` the completer offers the apply command's flags."""
    case = _bootstrap_case(_PROFILE.read_text(encoding="utf-8"))
    assert "if ($sub -eq 'apply') {" in case
    assert '$nucleusApplyFlags | Where-Object { $_ -like "$wordToComplete*" }' in case


def test_gc_flag_inventory_is_only_the_gc_command_flags() -> None:
    """The gc inventory carries gc flags and leaves gc logs to the logs inventory."""
    text = _PROFILE.read_text(encoding="utf-8")
    start = text.index("$nucleusGcFlags = @(")
    end = text.index(")", start)
    block = text[start:end]
    for flag in (
        "--dry-run",
        "--list-logs",
        "--log-compress",
        "--log-gc",
        "--log-max-files",
        "--log-max-size",
        "--scope",
        "--tool-cache-gc",
        "--no-vm-data-gc",
        "--wallpaper-gc",
    ):
        assert f"'{flag}'" in block, f"missing gc flag {flag}"
    for flag in (
        "--compress",
        "--expiry",
        "--harness",
        "--json",
        "--kind",
        "--lines",
        "--log",
        "--max-files",
        "--max-size",
        "--note",
        "--since",
    ):
        assert f"'{flag}'" not in block, f"logs flag {flag} leaked into gc inventory"


def test_gc_logs_completion_uses_the_logs_inventory() -> None:
    """The gc completer delegates gc logs to the logs commands and flags."""
    text = _PROFILE.read_text(encoding="utf-8")
    start = text.index("    'gc' {")
    end = text.index("\n    'logs' {", start)
    case = text[start:end]
    assert "if ($sub -eq 'logs') {" in case
    assert '$nucleusLogsCommands | Where-Object { $_ -like "$wordToComplete*" }' in case
    assert '$nucleusLogsFlags | Where-Object { $_ -like "$wordToComplete*" }' in case
    assert '$nucleusGcFlags | Where-Object { $_ -like "$wordToComplete*" }' in case


def test_bootstrap_flag_inventory_is_only_shared_flags() -> None:
    """The generated bootstrap flag inventory keeps only the shared flags."""
    text = _PROFILE.read_text(encoding="utf-8")
    start = text.index("$nucleusBootstrapFlags = @(")
    end = text.index(")", start)
    block = text[start:end]
    assert "'--force-admin'" in block
    assert "'--help'" in block
    assert "'--with-check-deps'" in block
    assert "'--apply'" not in block
    assert "'--ai-sync'" not in block
    assert "'--target-user'" not in block


def test_apply_flag_inventory_matches_the_migrated_grammar() -> None:
    """The generated apply inventory carries the current Windows flags and drops old ones."""
    text = _PROFILE.read_text(encoding="utf-8")
    start = text.index("$nucleusApplyFlags = @(")
    end = text.index(")", start)
    block = text[start:end]
    for flag in (
        "--verbose",
        "--user",
        "--no-ai-sync",
        "--config-file",
        "--no-optional-parity",
        "--no-secrets-parity",
        "--no-user-state-parity",
        "--no-system-parity",
    ):
        assert f"'{flag}'" in block, f"missing Windows apply flag {flag}"
    for flag in (
        "--history",
        "--json",
        "--log-health",
        "--no-health-check",
        "--no-secret-health",
        "--no-store-audit",
        "--phase",
        "--result",
        "--secret-health",
        "--store-audit",
    ):
        assert f"'{flag}'" not in block, f"POSIX-only apply flag {flag} leaked"
    assert "'--target-user'" not in block
    assert "'--username'" not in block


def test_posix_apply_completion_keeps_its_own_flags() -> None:
    """The zsh apply completion offers POSIX-only flags and omits Windows-only ones."""
    text = (REPO_ROOT / "src/nucleus_check/completions/zsh/_nucleus").read_text(
        encoding="utf-8"
    )
    for flag in (
        "--history",
        "--json",
        "--log-health",
        "--no-health-check",
        "--no-secret-health",
        "--no-store-audit",
        "--phase",
        "--result",
        "--secret-health",
        "--store-audit",
    ):
        assert flag in text, f"missing POSIX apply flag {flag}"
    for flag in (
        "--config-file",
        "--no-optional-parity",
        "--no-secrets-parity",
        "--no-system-parity",
        "--no-user-state-parity",
    ):
        assert flag not in text, f"Windows-only apply flag {flag} leaked"


def test_powershell_profile_diagnostics_use_shell_namespace() -> None:
    """PowerShell profile warnings and errors carry the shell label token."""
    text = _PROFILE.read_text(encoding="utf-8")
    warning_lines = [
        line.strip()
        for line in text.splitlines()
        if line.lstrip().startswith("Write-Warning")
        and not line.lstrip().startswith('Write-Warning "         ')
    ]
    assert warning_lines == [
        'Write-Warning "nucleus: __NUCLEUS_SHELL_LABEL__: warning: $Message"'
    ]
    error_lines = [
        line.strip()
        for line in text.splitlines()
        if line.lstrip().startswith("Write-Error")
    ]
    assert error_lines == [
        'Write-Error "nucleus: __NUCLEUS_SHELL_LABEL__: error: $Message" -ErrorAction Stop'
    ]
    assert "function Write-NucleusShellLog" in text
    assert "nucleus utils shell log shell $Level $Message" in text
    assert "failed to install hooks in" not in text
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
    assert 'Write-NucleusShellError "srt, the sandbox runtime, is required' in text
    assert "Write-NucleusShellError \"pi is not installed. Run 'nucleus apply'" in text
    assert (
        "throw 'nucleus: __NUCLEUS_SHELL_LABEL__: error: nucleus command not found"
        in text
    )
    assert 'throw "nucleus: __NUCLEUS_SHELL_LABEL__: error: cannot determine' in text
    assert (
        'throw "nucleus: __NUCLEUS_SHELL_LABEL__: error: Ghostscript CLI not found'
        in text
    )
    assert 'Write-Warning "shell:' not in text
    assert 'Write-Warning "prek:' not in text


def test_powershell_pip_diagnostic_mentions_only_environment_allowance() -> None:
    """The pip warning allows VIRTUAL_ENV/CONDA_PREFIX and drops the nix develop claim."""
    text = _PROFILE.read_text(encoding="utf-8")
    start = text.index("function pip {")
    end = text.index("function pip3 {")
    block = text[start:end]
    assert "nix develop" not in block
    assert "VIRTUAL_ENV or CONDA_PREFIX" in block
    assert (
        'Write-NucleusShellWarning "system-wide pip is banned to prevent '
        'breaking system dependencies."' in block
    )


def test_powershell_profile_hooks_delegate_to_the_shared_shell_hook() -> None:
    """The profile prompt hook delegates to the generic verb without its own installer."""
    text = _PROFILE.read_text(encoding="utf-8")
    assert "$ConfirmPreference = 'None'" in text
    assert "nucleus utils shell hook chpwd $Directory" in text
    assert "Invoke-NucleusHookIfNeeded" in text
    assert "Invoke-PrekHookInstallIfNeeded" not in text
    assert "prek install" not in text
    assert "rev-parse --show-toplevel" not in text
