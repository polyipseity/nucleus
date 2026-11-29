<#
.SYNOPSIS
    Pester coverage for Windows cmudict corpus provisioning.
.DESCRIPTION
    Drives Sync-NltkCorpus with a local curl stub and a fixture archive, so
    no network is used. Covers a clean run, a repeated apply that must not
    fetch again, and a hash mismatch that must fail before unpacking.
.NOTES
    Environment variables: %LOCALAPPDATA% is overridden at script scope so the
    suite never reads or writes the real machine's nucleus USER root.
    Exit codes: 0 on success; 1 on failure
#>

Describe 'Sync-NltkCorpus' {
  BeforeAll {
    $script:moduleRoot = Join-Path -Path $PSScriptRoot -ChildPath '../../../../../src/platforms/Windows/modules'
    Import-Module (Join-Path -Path $script:moduleRoot -ChildPath 'Format-NucleusOutput.psm1') -Force
    . (Join-Path -Path $script:moduleRoot -ChildPath 'ManagedPaths.ps1')
    . (Join-Path -Path $script:moduleRoot -ChildPath 'lib\PsGalleryPin.ps1')
    . (Join-Path -Path $script:moduleRoot -ChildPath 'user\Sync-NltkCorpus.ps1')

    $script:tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('nucleus-nltk-' + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $script:tempRoot -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
    $script:originalLocalAppData = $env:LOCALAPPDATA
    $env:LOCALAPPDATA = Join-Path $script:tempRoot 'localappdata'

    function Join-NltkPath {
      param([string]$Root, [string[]]$Parts)
      $path = $Root
      foreach ($part in $Parts) { $path = Join-Path -Path $path -ChildPath $part }
      return $path
    }

    $archiveRoot = Join-Path $script:tempRoot 'archive-root'
    $null = New-Item -ItemType Directory -Path (Join-NltkPath $archiveRoot @('cmudict')) -Force
    Set-Content -LiteralPath (Join-NltkPath $archiveRoot @('cmudict', 'cmudict')) -Value 'HELLO  HH AH LOW'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $script:fixtureZip = Join-Path $script:tempRoot 'cmudict.zip'
    [System.IO.Compression.ZipFile]::CreateFromDirectory($archiveRoot, $script:fixtureZip)
    $script:fixtureSri = Get-NucleusSriHash -Path $script:fixtureZip

    $script:curlStub = Join-Path $script:tempRoot 'curl-stub.ps1'
    @'
$countFile = $env:NLTK_CURL_COUNT
Add-Content -LiteralPath $countFile -Value 'curl'
$out = $null
for ($i = 0; $i -lt $args.Count; $i++) {
  if ($args[$i] -eq '--output') { $out = $args[$i + 1]; break }
}
if ([string]::IsNullOrWhiteSpace($out)) { throw 'stub curl: no --output argument' }
Copy-Item -LiteralPath $env:NLTK_FIXTURE_ZIP -Destination $out -Force
$global:LASTEXITCODE = 0
'@ | Set-Content -LiteralPath $script:curlStub
    $env:NLTK_FIXTURE_ZIP = $script:fixtureZip

    function Get-NltkFixtureRepo {
      param([string]$Sri)
      $repo = Join-Path $script:tempRoot ('repo-' + [guid]::NewGuid().ToString('N'))
      $pinDir = Join-Path $repo 'src/lockfiles'
      $null = New-Item -ItemType Directory -Path $pinDir -Force
      $lockSource = Join-Path $PSScriptRoot '../../../../../src/lockfiles/lockfile.json'
      $lockfile = Get-Content -LiteralPath $lockSource -Raw | ConvertFrom-Json -AsHashtable
      $lockfile.nltk.cmudict.hash = $Sri
      ($lockfile | ConvertTo-Json -Depth 8) | Set-Content -LiteralPath (Join-Path $pinDir 'lockfile.json')
      return $repo
    }

    function Invoke-NltkSync {
      param([string]$Repo, [string]$LocalAppData, [switch]$ExpectThrow)
      $env:LOCALAPPDATA = $LocalAppData
      $env:NLTK_CURL_COUNT = Join-Path $script:tempRoot ('curl-count-' + (Split-Path -Leaf $LocalAppData))
      $arguments = @{
        Enabled         = $true
        RepoRoot        = $Repo
        CurlExecutable  = $script:curlStub
      }
      if ($ExpectThrow) {
        { Sync-NltkCorpus @arguments 6>&1 } | Should -Throw
        return
      }
      Sync-NltkCorpus @arguments 6>&1
    }

    $script:goodRepo = Get-NltkFixtureRepo -Sri $script:fixtureSri
    $script:badRepo = Get-NltkFixtureRepo -Sri ('sha256-' + [System.Convert]::ToBase64String([byte[]](1..32)))
  }

  AfterAll {
    $env:LOCALAPPDATA = $script:originalLocalAppData
  }

  It 'provisions cmudict under the managed NLTK_DATA directory' {
    $localAppData = Join-Path $script:tempRoot 'localappdata-clean'
    Invoke-NltkSync -Repo $script:goodRepo -LocalAppData $localAppData
    $corpus = Join-NltkPath $localAppData @('nucleus', 'corpora', 'nltk', 'corpora', 'cmudict', 'cmudict')
    $corpus | Should -Exist
    (Get-Content -LiteralPath $corpus -Raw).Trim() | Should -Be 'HELLO  HH AH LOW'
  }

  It 'does not fetch or unpack on a repeated apply' {
    $localAppData = Join-Path $script:tempRoot 'localappdata-clean'
    Invoke-NltkSync -Repo $script:goodRepo -LocalAppData $localAppData
    (Get-Content -LiteralPath $env:NLTK_CURL_COUNT).Count | Should -Be 1
    $corpus = Join-NltkPath $localAppData @('nucleus', 'corpora', 'nltk', 'corpora', 'cmudict', 'cmudict')
    (Get-Content -LiteralPath $corpus -Raw).Trim() | Should -Be 'HELLO  HH AH LOW'
  }

  It 'fails on a hash mismatch without unpacking the corpus' {
    $localAppData = Join-Path $script:tempRoot 'localappdata-bad-hash'
    Invoke-NltkSync -Repo $script:badRepo -LocalAppData $localAppData -ExpectThrow
    Join-NltkPath $localAppData @('nucleus', 'corpora', 'nltk', 'corpora', 'cmudict', 'cmudict') | Should -Not -Exist
    Join-NltkPath $localAppData @('nucleus', 'corpora', 'nltk', 'corpora', 'cmudict', '.nucleus-sri') | Should -Not -Exist
  }

  It 'reads the cmudict pin from the lockfile' {
    $lockSource = Join-Path $PSScriptRoot '../../../../../src/lockfiles/lockfile.json'
    $lockfile = Get-Content -LiteralPath $lockSource -Raw | ConvertFrom-Json -AsHashtable
    $lockfile.nltk.cmudict.url | Should -Be 'https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora/cmudict.zip'
    $lockfile.nltk.cmudict.hash | Should -Be 'sha256-0HzKR/1yrTLqnYrRIZ+FMB7q9FaPi2tzdHUGpx+1r9Y='
  }
}
