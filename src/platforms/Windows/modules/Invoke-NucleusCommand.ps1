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

.PARAMETER EntryPoint
  Attribute to call: main takes an Invocation, anything else takes argv.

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

    [string]$EntryPoint = 'main',

    [string[]]$Arguments = @()
  )

  $ErrorActionPreference = 'Stop'

  # WHY -RepoRoot is validated but not used as the import root: the interpreter
  # must import the packages from the tree carrying this helper, and this check
  # catches a caller that passed a root with no src/ tree at all.
  if (-not (Test-Path -LiteralPath $RepoRoot -PathType Container)) {
    throw "Invoke-NucleusCommand: error: RepoRoot does not exist: $RepoRoot"
  }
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
    'target = getattr(module, sys.argv[3])'
    'if sys.argv[3] == "main":'
    '    invocation = nucleus.Invocation(command=sys.argv[4],'
    '        args=tuple(sys.argv[5:]), flags=frozenset(), values={})'
    '    raise SystemExit(target(invocation))'
    'raise SystemExit(target(tuple(sys.argv[5:])))'
  ) -join "`n"

  & $python -c $code $srcDir $Module $EntryPoint $Command @Arguments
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

<#
.SYNOPSIS
  Run one Windows service convergence step in process.

.PARAMETER RepoRoot
  Absolute path to the nucleus repository root.

.PARAMETER Service
  Service to converge: redis, postgres, or litellm.

.PARAMETER Arguments
  Remaining arguments passed after the service name.
#>
function Invoke-NucleusServiceCommand {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [Parameter(Mandatory)]
    [string]$Service,

    [string[]]$Arguments = @()
  )

  Invoke-NucleusCommand -RepoRoot $RepoRoot -Command 'system/services' -Module 'nucleus_windows.service_entries' -EntryPoint 'run' -Arguments (@($Service) + $Arguments)
}

<#
.SYNOPSIS
  Run one service and capture its standard output instead of streaming it.

.DESCRIPTION
  A service that prints a document rather than converging state needs its output
  as a value. Invoke-NucleusServiceCommand streams straight to the host, which is
  right for a converge and useless for a query, so this returns the text and
  leaves the caller to parse it.

.PARAMETER RepoRoot
  Absolute path to the nucleus repository root.

.PARAMETER Service
  Service whose output the caller wants.

.PARAMETER Arguments
  Remaining arguments passed after the service name.

.OUTPUTS
  The captured standard output, with no trailing newline.
#>
function Get-NucleusServiceOutput {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [Parameter(Mandatory)]
    [string]$Service,

    [string[]]$Arguments = @()
  )

  $captured = Invoke-NucleusCommand -RepoRoot $RepoRoot -Command 'system/services' -Module 'nucleus_windows.service_entries' -EntryPoint 'run' -Arguments (@($Service) + $Arguments)
  if ($LASTEXITCODE -ne 0) {
    throw "Get-NucleusServiceOutput: error: $Service failed (exit $LASTEXITCODE)"
  }
  return (@($captured) -join "`n").TrimEnd()
}
