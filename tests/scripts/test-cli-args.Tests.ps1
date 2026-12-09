# E4: the nucleus test command accepts POSIX-style flags.

BeforeAll {
  $Script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path

  function Invoke-NucleusTest {
    <#
    .SYNOPSIS
      Runs the nucleus test command from this checkout with the given arguments.
    .PARAMETER Arguments
      Arguments passed to the command.
    #>
    [CmdletBinding()]
    param(
      [Parameter(Mandatory)][string[]]$Arguments
    )

    & uv run --locked --project $Script:RepoRoot nucleus test @Arguments 2>&1
  }
}

Describe 'nucleus test argument parsing (E4)' {
  It 'accepts --list-steps' {
    $out = Invoke-NucleusTest -Arguments @('--list-steps')
    $LASTEXITCODE | Should -Be 0
    ($out -join "`n") | Should -Match '(^|\n)nix-tests(\r?\n|$)'
  }

  It 'accepts --verbose --list-steps without parameter-binding errors' {
    $out = Invoke-NucleusTest -Arguments @('--verbose', '--list-steps')
    $text = $out -join "`n"
    $text | Should -Not -Match 'parameter cannot be found'
    $text | Should -Match 'nix-tests'
  }

  It 'accepts flags and an action with --list-steps' {
    $out = Invoke-NucleusTest -Arguments @('--no-verbose', '--only-steps=nix-tests', '--list-steps')
    $text = $out -join "`n"
    $text | Should -Not -Match 'parameter cannot be found'
    $text | Should -Match 'nix-tests'
  }

  It 'accepts --verbose=<ids> spelling' {
    # --list-steps short-circuits; argument must parse cleanly.
    $out = Invoke-NucleusTest -Arguments @('--verbose=nix-tests', '--list-steps')
    $text = $out -join "`n"
    $text | Should -Not -Match 'unsupported argument'
    $text | Should -Match 'nix-tests'
  }
}
