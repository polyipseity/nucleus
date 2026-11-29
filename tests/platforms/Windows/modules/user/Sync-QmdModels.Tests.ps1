<#
.SYNOPSIS
    Pester coverage for the Windows qmd model sync module.
.DESCRIPTION
    Drives Sync-QmdModel against fixture lockfiles and small GGUF stand-ins.
    Invoke-WebRequest is mocked to copy fixture bytes, so no download happens.
    Covers model deployment, the config/state roots behind QMD_CONFIG_DIR and
    INDEX_PATH, idempotence, drift, empty and hash-mismatched downloads, the
    disable path, and the revision-pinned shape of the real lockfile section.
.NOTES
    Environment variables: %LOCALAPPDATA% is overridden for the suite so no
    real machine state is read or written.
    Exit codes: 0 on success; 1 on failure.
#>

Describe 'Sync-QmdModel' {
  BeforeAll {
    $script:moduleRoot = Join-Path -Path $PSScriptRoot -ChildPath '../../../../../src/platforms/Windows/modules'
    $script:repoRoot = Join-Path -Path $PSScriptRoot -ChildPath '../../../../..'
    Import-Module (Join-Path -Path $script:moduleRoot -ChildPath 'Format-NucleusOutput.psm1') -Force
    . (Join-Path -Path $script:moduleRoot -ChildPath 'ManagedPaths.ps1')
    . (Join-Path -Path $script:moduleRoot -ChildPath 'lib\PsGalleryPin.ps1')
    . (Join-Path -Path $script:moduleRoot -ChildPath 'user\Sync-QmdModels.ps1')

    $script:tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('nucleus-qmd-' + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $script:tempRoot -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
    $script:originalLocalAppData = $env:LOCALAPPDATA
    $env:LOCALAPPDATA = Join-Path -Path $script:tempRoot -ChildPath 'localappdata'
    $script:userRoot = Get-NucleusUserRoot
    $script:modelDir = Join-Path -Path $script:userRoot -ChildPath 'models\qmd'
    $script:configDir = Join-Path -Path $script:userRoot -ChildPath 'config\qmd'
    $script:stateDir = Join-Path -Path $script:userRoot -ChildPath 'state\qmd'

    $script:goodBytes = Join-Path -Path $script:tempRoot -ChildPath 'good.gguf'
    $script:badBytes = Join-Path -Path $script:tempRoot -ChildPath 'bad.gguf'
    $script:emptyBytes = Join-Path -Path $script:tempRoot -ChildPath 'empty.gguf'
    Set-Content -LiteralPath $script:goodBytes -Value 'abc' -NoNewline
    Set-Content -LiteralPath $script:badBytes -Value 'tampered' -NoNewline
    Set-Content -LiteralPath $script:emptyBytes -Value '' -NoNewline
    $script:sriGood = Get-NucleusSriHash -Path $script:goodBytes
    $script:sriEmpty = Get-NucleusSriHash -Path $script:emptyBytes
    $script:revision = '5359861c739e955e79d9a303bcbc70fb988958b1'
    $script:urlA = "https://example.invalid/resolve/$script:revision/fixture-a.gguf"
    $script:urlB = "https://example.invalid/resolve/$script:revision/fixture-b.gguf"

    function Add-QmdFixtureRepo {
      param([hashtable]$Pins)

      $repo = Join-Path -Path $script:tempRoot -ChildPath ('repo-' + [guid]::NewGuid().ToString('N'))
      $lockDir = Join-Path -Path $repo -ChildPath 'src\lockfiles'
      $null = New-Item -ItemType Directory -Path $lockDir -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
      @{ qmd = $Pins } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path -Path $lockDir -ChildPath 'lockfile.json')
      return $repo
    }

    function Get-QmdPin {
      param([string]$Hash)

      return @{ hash = $Hash; revision = $script:revision; url = $script:urlA }
    }

    function Copy-QmdFixture {
      param([string]$Source, [string]$OutFile)

      Copy-Item -LiteralPath $Source -Destination $OutFile -Force
    }

    function Assert-QmdMockUri {
      param([string]$Uri)

      if ($Uri -notmatch '^https://example\.invalid/resolve/') {
        throw "unexpected download uri: $Uri"
      }
    }

    function Write-QmdDeployedModel {
      param([string]$Name, [string]$Source)

      if (-not (Test-Path -LiteralPath $script:modelDir -PathType Container)) {
        New-Item -ItemType Directory -Path $script:modelDir -Force > $null
      }
      Copy-QmdFixture -Source $Source -OutFile (Join-Path -Path $script:modelDir -ChildPath $Name)
    }
  }

  AfterAll {
    $env:LOCALAPPDATA = $script:originalLocalAppData
    if ($script:tempRoot -and (Test-Path -LiteralPath $script:tempRoot)) {
      # check-suppress:suppression_doc: cleanup in test teardown -- failure is acceptable
      Remove-Item -LiteralPath $script:tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
  }

  BeforeEach {
    if (Test-Path -LiteralPath $script:userRoot) {
      # check-suppress:suppression_doc: fixture cleanup -- the root may not exist yet
      Remove-Item -LiteralPath $script:userRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
  }

  It 'deploys every pinned model and creates the config and state roots' {
    Mock -CommandName Invoke-WebRequest -MockWith {
      param($Uri, $OutFile)
      Assert-QmdMockUri -Uri $Uri
      if ($Uri -in @($script:urlA, $script:urlB)) {
        Copy-QmdFixture -Source $script:goodBytes -OutFile $OutFile
      }
      else {
        Copy-QmdFixture -Source $script:badBytes -OutFile $OutFile
      }
    }
    $repo = Add-QmdFixtureRepo -Pins @{
      'fixture-a.gguf' = Get-QmdPin -Hash $script:sriGood
      'fixture-b.gguf' = @{ hash = $script:sriGood; revision = $script:revision; url = $script:urlB }
    }

    $messages = @(Sync-QmdModel -RepoRoot $repo -Enabled:$true)
    ($messages -join "`n") | Should -Match 'fixture-a.gguf deployed'
    $script:modelDir | Should -Exist
    $script:configDir | Should -Exist
    $script:stateDir | Should -Exist
    foreach ($name in @('fixture-a.gguf', 'fixture-b.gguf')) {
      $path = Join-Path -Path $script:modelDir -ChildPath $name
      $path | Should -Exist
      (Get-Item -LiteralPath $path).Length | Should -BeGreaterThan 0
      (Get-NucleusSriHash -Path $path) | Should -Be $script:sriGood
    }
  }

  It 'does not re-download a model that already matches its pin' {
    Mock -CommandName Invoke-WebRequest -MockWith { throw 'an already-correct model must not be fetched' }
    $repo = Add-QmdFixtureRepo -Pins @{ 'fixture-a.gguf' = Get-QmdPin -Hash $script:sriGood }
    Write-QmdDeployedModel -Name 'fixture-a.gguf' -Source $script:goodBytes

    $messages = @(Sync-QmdModel -RepoRoot $repo -Enabled:$true)
    ($messages -join "`n") | Should -Match 'already matches the pin'
    Should -Invoke -CommandName Invoke-WebRequest -Times 0
  }

  It 're-fetches a drifted model and verifies the replacement' {
    Mock -CommandName Invoke-WebRequest -MockWith {
      param($Uri, $OutFile)
      Assert-QmdMockUri -Uri $Uri
      Copy-QmdFixture -Source $script:goodBytes -OutFile $OutFile
    }
    $repo = Add-QmdFixtureRepo -Pins @{ 'fixture-a.gguf' = Get-QmdPin -Hash $script:sriGood }
    Write-QmdDeployedModel -Name 'fixture-a.gguf' -Source $script:badBytes

    $messages = @(Sync-QmdModel -RepoRoot $repo -Enabled:$true)
    ($messages -join "`n") | Should -Match 'does not match the pin'
    (Get-NucleusSriHash -Path (Join-Path -Path $script:modelDir -ChildPath 'fixture-a.gguf')) |
      Should -Be $script:sriGood
    Should -Invoke -CommandName Invoke-WebRequest -Times 1
  }

  It 'fails on an empty download without leaving a deployed model' {
    Mock -CommandName Invoke-WebRequest -MockWith {
      param($Uri, $OutFile)
      Assert-QmdMockUri -Uri $Uri
      Copy-QmdFixture -Source $script:emptyBytes -OutFile $OutFile
    }
    $repo = Add-QmdFixtureRepo -Pins @{ 'fixture-a.gguf' = Get-QmdPin -Hash $script:sriEmpty }

    { Sync-QmdModel -RepoRoot $repo -Enabled:$true } | Should -Throw
    Join-Path -Path $script:modelDir -ChildPath 'fixture-a.gguf' | Should -Not -Exist
  }

  It 'fails on a hash mismatch without leaving a deployed model' {
    Mock -CommandName Invoke-WebRequest -MockWith {
      param($Uri, $OutFile)
      Assert-QmdMockUri -Uri $Uri
      Copy-QmdFixture -Source $script:badBytes -OutFile $OutFile
    }
    $repo = Add-QmdFixtureRepo -Pins @{ 'fixture-a.gguf' = Get-QmdPin -Hash $script:sriGood }

    { Sync-QmdModel -RepoRoot $repo -Enabled:$true } | Should -Throw
    Join-Path -Path $script:modelDir -ChildPath 'fixture-a.gguf' | Should -Not -Exist
  }

  It 'refuses an empty deployed model even when the pin hashes empty bytes' {
    Mock -CommandName Invoke-WebRequest -MockWith {
      param($Uri, $OutFile)
      Assert-QmdMockUri -Uri $Uri
      Copy-QmdFixture -Source $script:goodBytes -OutFile $OutFile
    }
    $repo = Add-QmdFixtureRepo -Pins @{ 'fixture-a.gguf' = Get-QmdPin -Hash $script:sriEmpty }
    Write-QmdDeployedModel -Name 'fixture-a.gguf' -Source $script:emptyBytes

    { Sync-QmdModel -RepoRoot $repo -Enabled:$true } | Should -Throw
  }

  It 'disabled removes managed models but keeps the config and state roots' {
    Mock -CommandName Invoke-WebRequest -MockWith {
      param($Uri, $OutFile)
      Assert-QmdMockUri -Uri $Uri
      Copy-QmdFixture -Source $script:goodBytes -OutFile $OutFile
    }
    $repo = Add-QmdFixtureRepo -Pins @{ 'fixture-a.gguf' = Get-QmdPin -Hash $script:sriGood }
    Sync-QmdModel -RepoRoot $repo -Enabled:$true > $null

    $messages = @(Sync-QmdModel -RepoRoot $repo -Enabled:$false)
    ($messages -join "`n") | Should -Match 'removed fixture-a.gguf'
    Join-Path -Path $script:modelDir -ChildPath 'fixture-a.gguf' | Should -Not -Exist
    $script:configDir | Should -Exist
    $script:stateDir | Should -Exist
  }

  It 'fails hard when the lockfile declares no qmd pins' {
    $repo = Add-QmdFixtureRepo -Pins @{}
    { Sync-QmdModel -RepoRoot $repo -Enabled:$true } | Should -Throw
  }

  It 'reads revision-pinned entries from the real lockfile without fetching' {
    $lockfilePath = Join-Path -Path $script:repoRoot -ChildPath 'src\lockfiles\lockfile.json'
    $pins = (Get-Content -LiteralPath $lockfilePath -Raw | ConvertFrom-Json -AsHashtable).qmd
    @($pins.Keys).Count | Should -Be 3
    foreach ($name in @($pins.Keys)) {
      $pin = $pins[$name]
      $pin['url'] | Should -Match ('^https://.+/resolve/' + $pin['revision'] + '/')
      $pin['hash'] | Should -Match '^sha256-[A-Za-z0-9+/]{43}=$'
    }
  }
}
