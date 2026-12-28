"""The managed block in the PowerShell profile and the PSSA settings link."""

import re
from pathlib import Path

from nucleus_windows import shell_profile
from tests.scripts_support import capture, require_tool

"""Public API of this module."""
__all__: tuple[str, ...] = ()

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
