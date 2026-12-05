<#
.SYNOPSIS
  Reports the parse errors of the given PowerShell files as one JSON array.

.DESCRIPTION
  Parses each path with the PowerShell parser and prints every error it found,
  without running any of the code. The parent step owns the file selection and
  the report; this script is only the parser, because parsing PowerShell is
  PowerShell's job. One entry per error, each carrying the file, the line, the
  column, and the parser's message.

.PARAMETER Paths
  Absolute paths to parse. The step resolves and checks them before calling.

.EXAMPLE
  pwsh -File pwsh-syntax.ps1 /repo/scripts/one.ps1

.NOTES
  Output is the JSON protocol on stdout, so nothing else may write there.
  Exit codes: 0 when the parse ran, whether or not it found errors.
#>

[CmdletBinding()]
param(
  [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
  [string[]]$Paths = @()
)

# WHY the checkout first: this script ships beside the Python package, which
# itself ships inside the same src tree, so the relative path below holds for a
# checkout, an editable install, and the store snapshot. A wheel carries no
# scripts/lib beside the package, so the step's NUCLEUS_REPO_ROOT is what still
# finds the guard when the installed command runs against a checkout.
$guard = if ($env:NUCLEUS_REPO_ROOT) {
  Join-Path $env:NUCLEUS_REPO_ROOT 'src/scripts/lib/pwsh-guard.ps1'
}
else {
  Join-Path $PSScriptRoot '..\..\scripts\lib\pwsh-guard.ps1'
}
. $guard
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$diagnostics = @(
  foreach ($path in $Paths) {
    $tokens = $null
    $parseErrors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$parseErrors)  # check-suppress:suppression_doc: ParseFile returns the AST, discarded; only the token and error refs are read
    if ($parseErrors) {
      foreach ($parseError in $parseErrors) {
        # WHY the asked-for path when the extent carries none: Extent.File is null
        # when the parser could not read the file at all, and the step has to name
        # the file it asked about either way. The message still says it was unreadable.
        $file = $parseError.Extent.File
        if (-not $file) { $file = $path }
        [pscustomobject]@{
          file    = $file
          line    = $parseError.Extent.StartLineNumber
          column  = $parseError.Extent.StartColumnNumber
          message = $parseError.Message
        }
      }
    }
  }
)

Write-Output (ConvertTo-Json -InputObject @($diagnostics) -Compress -Depth 3)
exit 0
