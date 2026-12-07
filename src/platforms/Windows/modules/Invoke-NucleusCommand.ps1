<#
.SYNOPSIS
  Run a ported nucleus command in process and report its exit code.

.DESCRIPTION
  Post-apply steps that used to dot-source a PowerShell twin now call the Python
  command. This helper runs it the same way Load-UserRegistry.ps1 does: resolve
  the interpreter once, import the module, and let it report on stderr so the
  caller adds no second copy of the message.

.PARAMETER RepoRoot
  Absolute path to the nucleus repository root.

.PARAMETER Command
  Nucleus subcommand name, used for the error line and the invocation.

.PARAMETER Module
  Importable module that owns that command, for example nucleus_ai.

.PARAMETER Arguments
  Arguments to pass after the module path.

.EXAMPLE
  Invoke-NucleusCommand -RepoRoot $repoRoot -Command 'ai' -Module 'nucleus_ai' -Arguments @('sync')
#>
function Invoke-NucleusCommand {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [Parameter(Mandatory)]
    [string]$Command,

    [Parameter(Mandatory)]
    [string]$Module,

    [string[]]$Arguments = @()
  )

  $ErrorActionPreference = 'Stop'

  # WHY this module's own checkout, not -RepoRoot: only the tree carrying this
  # helper also carries the Python packages it imports.
  $srcDir = (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath '..\..\..')).Path
  $handoverPath = Join-Path -Path (Join-Path -Path $srcDir -ChildPath 'scripts\lib') -ChildPath 'python-handover.ps1'
  if (-not (Test-Path -LiteralPath $handoverPath -PathType Leaf)) {
    throw "Invoke-NucleusCommand: error: interpreter helper not found at $handoverPath"
  }
  . $handoverPath

  # WHY not Invoke-NucleusPythonHandover: it exits the process, and this runs
  # inside an apply that still has later steps.
  $python = Find-NucleusPythonInterpreter
  if ($null -eq $python) {
    throw 'Invoke-NucleusCommand: error: needs Python 3.14 or newer on PATH'
  }

  # WHY the module and not nucleus.main: entry-point dispatch needs the
  # installed distribution, and this runs from a checkout against srcDir.
  $code = @(
    'import sys'
    'sys.path.insert(0, sys.argv[1])'
    'import nucleus, importlib'
    'module = importlib.import_module(sys.argv[2])'
    'invocation = nucleus.Invocation(command=sys.argv[3], args=tuple(sys.argv[4:]),'
    '    flags=frozenset(), values={})'
    'raise SystemExit(module.main(invocation))'
  ) -join "`n"

  & $python -c $code $srcDir $Module $Command @Arguments
  if ($LASTEXITCODE -ne 0) {
    throw "Invoke-NucleusCommand: error: nucleus $Command failed (exit $LASTEXITCODE)"
  }
}

<#
.SYNOPSIS
  Run a nucleus AI subcommand in process.

.PARAMETER RepoRoot
  Absolute path to the nucleus repository root.

.PARAMETER Arguments
  Arguments passed to nucleus ai.
#>
function Invoke-NucleusAiCommand {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [string[]]$Arguments = @()
  )

  Invoke-NucleusCommand -RepoRoot $RepoRoot -Command 'ai' -Module 'nucleus_ai' -Arguments $Arguments
}

<#
.SYNOPSIS
  Run a nucleus cloud subcommand in process.

.PARAMETER RepoRoot
  Absolute path to the nucleus repository root.

.PARAMETER Arguments
  Arguments passed to nucleus cloud.
#>
function Invoke-NucleusCloudCommand {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [string[]]$Arguments = @()
  )

  Invoke-NucleusCommand -RepoRoot $RepoRoot -Command 'cloud' -Module 'nucleus_cloud' -Arguments $Arguments
}

<#
.SYNOPSIS
  Run a nucleus vm subcommand in process.

.PARAMETER RepoRoot
  Absolute path to the nucleus repository root.

.PARAMETER Arguments
  Arguments passed to nucleus vm.
#>
function Invoke-NucleusVmCommand {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [string[]]$Arguments = @()
  )

  Invoke-NucleusCommand -RepoRoot $RepoRoot -Command 'vm' -Module 'nucleus_vm' -Arguments $Arguments
}
