<#
.SYNOPSIS
    Converge the pinned NLTK cmudict corpus under the nucleus USER root.
.DESCRIPTION
    Reads the URL and SHA-256 pin from src/modules/configs/nltk-corpus.json,
    fetches the archive with curl, verifies its digest, and unpacks it into
    <USER root>\corpora\nltk\corpora. NLTK_DATA points at that directory.

    WHY curl: NLTK's proxied fetch times out on this host even though curl
    succeeds, and the default ~/nltk_data path is not srt-writable. A valid
    marker makes repeated applies network-free; a missing or mismatched marker
    re-provisions in place.
.PARAMETER Enabled
    Converge the corpus when true; make no changes when false.
.PARAMETER RepoRoot
    Repository root, used to locate the shared pin.
.PARAMETER CurlExecutable
    curl executable to call. apply.ps1 uses the Windows default; tests pass a
    local stub so no network is involved.
.OUTPUTS
    None.
.NOTES
    Exit codes: 0 on success; non-zero on failure.
#>
function Sync-NltkCorpus {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [bool]$Enabled,

    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [string]$CurlExecutable = 'curl.exe'
  )

  . (Join-Path -Path $PSScriptRoot -ChildPath '..\ManagedPaths.ps1')

  if (-not $Enabled) {
    Write-NucleusInfo -CommandName 'nltk' 'corpus provisioning disabled; no changes'
    return
  }

  # check-suppress:config-method: method 4 (runtime direct read) -- the pin is provisioning input read from the live checkout
  # to fetch and verify the corpus; no application config file is deployed
  $pinPath = Join-Path -Path $RepoRoot -ChildPath 'src/modules/configs/nltk-corpus.json'
  if (-not (Test-Path -LiteralPath $pinPath -PathType Leaf)) {
    Write-NucleusError -CommandName 'nltk' "Sync-NltkCorpus: pin not found at $pinPath"
    throw
  }
  $pin = Get-Content -LiteralPath $pinPath -Raw | ConvertFrom-Json -AsHashtable
  $url = $pin.cmudict.url
  $sha256 = $pin.cmudict.sha256
  if ([string]::IsNullOrWhiteSpace($url) -or $sha256 -notmatch '^[0-9a-f]{64}$') {
    Write-NucleusError -CommandName 'nltk' 'Sync-NltkCorpus: the pin must declare a URL and a 64-hex SHA-256'
    throw
  }

  $dataDir = Join-Path -Path (Join-Path -Path (Get-NucleusUserRoot) -ChildPath 'corpora') -ChildPath 'nltk'
  $corporaDir = Join-Path -Path $dataDir -ChildPath 'corpora'
  $corpus = Join-Path -Path (Join-Path -Path $corporaDir -ChildPath 'cmudict') -ChildPath 'cmudict'
  $marker = Join-Path -Path (Join-Path -Path $corporaDir -ChildPath 'cmudict') -ChildPath '.nucleus-sha256'

  if ((Test-Path -LiteralPath $corpus -PathType Leaf) -and
      (Test-Path -LiteralPath $marker -PathType Leaf) -and
      ((Get-Content -LiteralPath $marker -Raw).Trim() -eq $sha256)) {
    Write-NucleusInfo -CommandName 'nltk' "cmudict already provisioned at $corporaDir"
    return
  }

  if (-not (Test-Path -LiteralPath $dataDir -PathType Container)) {
    New-Item -ItemType Directory -Path $dataDir -Force > $null
  }

  $archive = Join-Path -Path $dataDir -ChildPath 'cmudict.zip'
  Write-NucleusInfo -CommandName 'nltk' 'fetching pinned cmudict.zip'
  & $CurlExecutable --fail --silent --show-error --location --max-time 120 --output $archive $url
  if ($LASTEXITCODE -ne 0) {
    Write-NucleusError -CommandName 'nltk' "Sync-NltkCorpus: curl exited with $LASTEXITCODE"
    throw
  }

  $actual = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($actual -ne $sha256) {
    Write-NucleusError -CommandName 'nltk' "Sync-NltkCorpus: cmudict.zip sha256 mismatch: expected $sha256, got $actual"
    throw
  }

  Expand-Archive -LiteralPath $archive -DestinationPath $corporaDir -Force
  if (-not (Test-Path -LiteralPath $corpus -PathType Leaf)) {
    Write-NucleusError -CommandName 'nltk' "Sync-NltkCorpus: cmudict.zip did not produce corpora/cmudict/cmudict under $dataDir"
    throw
  }
  Set-Content -LiteralPath $marker -Value $sha256 -NoNewline
  Write-NucleusInfo -CommandName 'nltk' "unpacked cmudict under $corporaDir"
}
