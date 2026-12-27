"""Installing a PowerShell module at its lockfile-pinned version."""

import sys
from collections.abc import Sequence
from typing import Protocol

from nucleus.core import cli as core_cli
from nucleus.core import process, stream
from nucleus.core.cli import Parsed
from nucleus_packages import tools
from nucleus_packages.spec import optional_value, usage_error

"""Public API of this module."""
__all__ = ("InstallRunner", "run")


class InstallRunner(Protocol):
    """A child runner binding the caller's report and stage to ``stream.run``."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        check: bool = False,
    ) -> process.Completed:
        """Run one module-install child and return its completion."""
        ...


"""The label every line of this step carries."""
_LABEL = "install-pwsh-module"

"""The token the module name takes."""
_MODULE_TOKEN = "__MODULE_NAME__"

"""The token the required version takes."""
_VERSION_TOKEN = "__REQUIRED_VERSION__"

"""The token the pwsh binary path takes."""
_PWSH_TOKEN = "__PWSH_BINARY__"

"""The token the resolved privilege command takes, empty when there is none."""
_PRIVILEGE_TOKEN = "__PRIVILEGE_COMMAND__"

"""The program that converges one module.

WHY one program for the install and the verification: they have to share one
PowerShell session to see each other's result, and the versions the elevated
child removes travel with it as arguments rather than through a file.

WHY the removal program travels inside this one: it is handed the version and
path pairs the listing produced, and it runs in its own process because a copy
this process cannot remove is the normal case. Its ``-ErrorAction Stop`` makes a
refused removal abort rather than leave a shadow behind.

WHY the binary is passed down rather than left to the elevated child's PATH:
``sudo`` runs a root environment, where a Nix-packaged pwsh is not resolvable.
"""
_PROGRAM = r"""
  $moduleName = '__MODULE_NAME__'
  $requiredVersion = [Version]'__REQUIRED_VERSION__'
  # WHY the binary is passed down rather than left to the elevated child's PATH:
  #   sudo runs a root environment, where a Nix-packaged pwsh is not resolvable.
  $pwshBinary = '__PWSH_BINARY__'
  $privilegeCommand = '__PRIVILEGE_COMMAND__'
  # WHY the removal program travels inside this one: it is handed the version
  #   and path pairs the listing below produced. It runs in its own process
  #   because a copy this process cannot remove is the normal case, and
  #   -ErrorAction Stop makes a refused removal abort rather than leave a shadow
  #   behind.
  $removalProgram = @'
$ErrorActionPreference = 'Stop'
# WHY the unload: a loaded copy holds its files open, which is what made
#   PowerShellGet refuse the removal and report the module as in use. The guard
#   keeps the unload off the path where nothing is loaded, so there is no error
#   to suppress.
$moduleName = $args[0]
if (Get-Module -Name $moduleName) {
  Remove-Module -Name $moduleName -Force
}
# WHY -RequiredVersion per copy and never -AllVersions: the converged pin lives
  #   at the same name, and only the version narrows the removal. A sweep would
  #   take the pin with them.
$args | Select-Object -Skip 1 | ForEach-Object {
  $target = @($_ -split '\|', 2)
  $version = $target[0]
  $base = $target[1]
  Write-Host ('install-pwsh-module: elevated removal of ' + $moduleName + ' ' + $version + ' at ' + $base) -ForegroundColor Yellow
  # WHY the fallback: Uninstall-Module resolves through PowerShellGet's package
  #   records, so a copy that PowerShellGet never installed, or one whose record
  #   did not survive a restore, is reported as no match at any privilege level
  #   and in any module path. The directory is the thing the parent listed, so
  #   removing it clears the copy either way.
  # WHY the capitalised keywords: the activation tool check reads this file line
  #   by line and only reads a command it can spell in lower case, so a
  #   line-leading try is read as a bare external command. PowerShell keywords
  #   are case-insensitive. The same reason keeps the guard below on one line.
  Try { Uninstall-Module -Name $moduleName -RequiredVersion $version -Force -ErrorAction Stop } Catch { Get-ChildItem -LiteralPath $base -Recurse -Force | ForEach-Object { $_.IsReadOnly = $false }; Remove-Item -LiteralPath $base -Recurse -Force -ErrorAction Stop }
  # WHY the guard: the copy shadows the pin until its directory is gone, so a
  #   removal that reported success without deleting anything has to fail here
  #   rather than let the install proceed over the shadow.
  if (Test-Path -LiteralPath $base) { throw ('install-pwsh-module: ' + $base + ' survived the removal of ' + $moduleName + ' ' + $version) }
}
'@
  # WHY the first entry of PSModulePath: the CurrentUser install directory on
  #   non-Windows is $HOME/.local/share/powershell/Modules, and pwsh puts the PS7
  #   user path first on the hosts this script runs on. The Windows implementation
  #   resolves the same value from the Documents folder rather than from this
  #   variable.
  $currentUserModulePath = @($env:PSModulePath -split [IO.Path]::PathSeparator | Where-Object { $_ })[0]
  $available = @(Get-Module -ListAvailable -Name $moduleName)
  # WHY the converged copy is the pin under that path: Get-Module -ListAvailable
  #   returns one entry per version and per scope, and PowerShell breaks a tie
  #   between two copies of the same version by path order.
  $converged = @($available | Where-Object { $_.Version -eq $requiredVersion -and $_.ModuleBase -like ($currentUserModulePath + '*') })
  # WHY the owned set: the per-user tree is where this script installs, so every
  #   copy in it is nucleus state, whether it is the pin or a leftover.
  $owned = @($available | Where-Object { $_.ModuleBase -like ($currentUserModulePath + '*') })
  # WHY the sweep reaches below the pin inside the owned tree and nowhere else:
  #   a stale copy there sits beside the pin and can shadow it, and every copy in
  #   the owned tree is nucleus state. Outside it PowerShell never loads a version
  #   below the pin, so a system copy stays untouched.
  $shadowing = @($available | Where-Object { $converged -notcontains $_ -and ($_.Version -ge $requiredVersion -or $owned -contains $_) })
  # WHY the early exit needs the two facts separately: nothing shadowing the pin
  #   is also true on a host holding only a lower copy and no pin, and reading
  #   that as converged skips the install the host is missing.
  if ($converged.Count -gt 0 -and $shadowing.Count -eq 0) {
    Write-Host ('install-pwsh-module: ' + $moduleName + ' ' + $requiredVersion + ' is already converged; no copy can shadow it') -ForegroundColor Green
    return
  }
  if ($shadowing.Count -gt 0) {
    # WHY the guard and its throw share a line: the activation tool check reads
    #   these files line by line, and a line-leading throw reads to it as a bare
    #   external command. No other guarded script carries one.
    if (-not $privilegeCommand) { $failure = 'install-pwsh-module: ' + $moduleName + ' ' + $requiredVersion + ' cannot be converged: ' + ((@($shadowing | ForEach-Object { '' + $_.Version + ' at ' + $_.ModuleBase })) -join '; ') + ' is stale or can shadow the pin and no privilege command was supplied to remove it'; throw $failure }
    Write-Host ('install-pwsh-module: removing ' + $shadowing.Count + ' stale or shadowing ' + $moduleName + ' version(s) as ' + $privilegeCommand + '...') -ForegroundColor Yellow
    $shadowTargets = @($shadowing | ForEach-Object { '' + $_.Version + '|' + $_.ModuleBase } | Select-Object -Unique)
    # WHY the call operator rather than a pipeline: the targets are arguments to
    #   the child, and a native command takes them the way it takes any argv.
    & $privilegeCommand $pwshBinary -NoProfile -CommandWithArgs $removalProgram $moduleName @($shadowTargets)
    if ($LASTEXITCODE -ne 0) {
      # WHY the owner is read here: PowerShellGet reports "in use or you don't
      #   have the required permissions" for a copy this user cannot remove, and
      #   only the ownership of the copy says which half of that applies. The
      #   listing is in this session, so the paths are already known and no second
      #   elevated program is needed to read them.
      $copies = @($shadowing | ForEach-Object {
        $base = $_.ModuleBase
        $owner = 'unknown owner'
        if (Test-Path -LiteralPath $base) {
          $fields = @((& ls -ld $base) -split '\s+' | Where-Object { $_ -ne '' })
          if ($fields.Count -gt 2) { $owner = $fields[2] }
        }
        $_.Version.ToString() + ' at ' + $base + ' (owner: ' + $owner + ')'
      }) -join '; '
      $failure = 'install-pwsh-module: could not remove ' + $copies + ', which is stale or can shadow ' + $moduleName + ' ' + $requiredVersion + '; remove it with privilege the current user lacks, then re-run'; throw $failure
    }
  }
  Write-Host ('install-pwsh-module: installing ' + $moduleName + ' ' + $requiredVersion + '...') -ForegroundColor Cyan
  Install-Module -Name $moduleName -RequiredVersion $requiredVersion -Force -Scope CurrentUser -AllowClobber -ErrorAction Stop
  # WHY the fresh listing: Uninstall-Module -RequiredVersion works from the
  #   PSGallery package store, so a copy never installed from it (image-baked, or
  #   owned by another admin) survives the removal and keeps shadowing the pin.
  $remaining = @(Get-Module -ListAvailable -Name $moduleName)
  # WHY the pin is re-derived here: the listing after the install holds different
  #   objects, so the set membership has to come from it.
  $remainingPin = @($remaining | Where-Object { $_.Version -eq $requiredVersion -and $_.ModuleBase -like ($currentUserModulePath + '*') })
  # WHY this check exists: Install-Module can return without leaving the pin in
  #   place, and a check that only asks what could shadow the pin reads an
  #   empty listing as success.
  if ($remainingPin.Count -eq 0) { $failure = 'install-pwsh-module: ' + $moduleName + ' ' + $requiredVersion + ' is not installed under ' + $currentUserModulePath + ' after the install reported success'; throw $failure }
  $ownedRemaining = @($remaining | Where-Object { $_.ModuleBase -like ($currentUserModulePath + '*') })
  # WHY the leftover set takes the same shape as the sweep: a stale copy the
  #   sweep could not remove is the same defect as one that shadows the pin, and
  #   a copy outside the owned tree stays none of this script's business.
  $leftover = @($remaining | Where-Object { $remainingPin -notcontains $_ -and ($_.Version -ge $requiredVersion -or $ownedRemaining -contains $_) })
  if ($leftover.Count -gt 0) { $failure = 'install-pwsh-module: ' + $moduleName + ' ' + $requiredVersion + ' is installed, but other copies remain: ' + (($leftover | ForEach-Object { '' + $_.Version + ' at ' + $_.ModuleBase }) -join '; '); throw $failure }
  Write-Host ('install-pwsh-module: ' + $moduleName + ' ' + $requiredVersion + ' is installed and no copy can shadow it') -ForegroundColor Green
"""


def run(parsed: Parsed, *, run: InstallRunner) -> int:
    """Install ``<module>`` at ``<version>`` for the current user.

    Positional contract: ``<pwsh> <module> <version> [<privilege-command>]``,
    where the fourth is a resolved ``sudo`` path or empty and is needed only when
    a copy has to be removed.

    WHY the two skips are not failures: a host with no pwsh yet, or a lockfile
    with no pin for this module, has nothing to converge to. Each skip names
    itself, because a silent exit leaves no way to tell a skip from an entry that
    never ran.

    WHY the child's status becomes the step's status: the ``pwsh`` exit status is
    the step's status, and every caller treats a non-zero status as a failed
    step.
    """
    pwsh = core_cli.value(parsed, "pwsh")
    module = core_cli.value(parsed, "module")
    version = core_cli.value(parsed, "version")
    privilege = optional_value(parsed, "privilege-command")
    if not pwsh or not module:
        raise usage_error(parsed, "pwsh and module must not be empty")
    if not tools.executable(pwsh):
        sys.stdout.write(
            f"install-pwsh-module: pwsh is not at {pwsh}, nothing to converge for "
            f"{module}\n"
        )
        return 0
    if not version:
        sys.stdout.write(
            f"install-pwsh-module: lockfile pins no version for {module}, nothing "
            "to converge\n"
        )
        return 0
    program = _fill(module, version, pwsh, privilege)
    completed = run(
        (pwsh, "-NoProfile", "-Command", program),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    return completed.returncode


def _fill(module: str, version: str, pwsh: str, privilege: str) -> str:
    """Return the convergence program with its four tokens replaced."""
    return (
        _PROGRAM.replace(_MODULE_TOKEN, module)
        .replace(_VERSION_TOKEN, version)
        .replace(_PWSH_TOKEN, pwsh)
        .replace(_PRIVILEGE_TOKEN, privilege)
    )
