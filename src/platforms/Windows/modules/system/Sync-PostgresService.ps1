<#
.SYNOPSIS
  Converge the nucleus-postgres Windows native SCM service.

.DESCRIPTION
  Creates and maintains the `nucleus-postgres` native Windows SCM service that
  starts a local PostgreSQL server at boot as SYSTEM, bound to loopback for
  cross-service persistence.

  PostgreSQL is installed via WinGet (PostgreSQL.PostgreSQL.18) when not
  already present. The data directory lives under the SYSTEM root. The
  `litellm` role and database are created idempotently after startup. The
  password comes from the secrets catalogue (env_postgres_password); when the
  secret is absent, convergence hard-fails with a clear error.

  On disable the function removes the SCM service.

.NOTES
  Environment variables:
    (none)    No environment variables used.

  Exit codes:
    0 on success; 1 on error.
#>

function Sync-PostgresService {
  <#
  .SYNOPSIS
    Converges the postgres native SCM service.

  .PARAMETER RepoRoot
    Absolute path to the repository root.  Required so the function can locate
    services.json for the postgres network endpoint.

  .PARAMETER Enabled
    Whether the postgres service should exist.  When false, the managed service
    is removed if present.

  .EXAMPLE
    Sync-PostgresService -RepoRoot 'C:\Users\admin\nucleus' -Enabled:$true

  .EXAMPLE
    Sync-PostgresService -RepoRoot 'C:\Users\admin\nucleus' -Enabled:$false
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [Parameter(Mandatory)]
    [bool]$Enabled
  )

  if (-not (Test-Path -LiteralPath $RepoRoot -PathType Container)) {
    throw "RepoRoot does not exist: $RepoRoot"
  }

  . (Join-Path -Path $PSScriptRoot -ChildPath "..\Set-NucleusService.ps1")

  $ErrorActionPreference = "Stop"
  $serviceName = 'nucleus-postgres'

  if (-not $Enabled) {
    # check-suppress:suppression_doc: probe whether service exists; Get-Service throws when absent.
    $existingService = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
    if ($null -ne $existingService) {
      Remove-NucleusService -Name $serviceName
      Write-NucleusInfo -CommandName 'postgres' "removed SCM service '$serviceName' (disabled)"
    }
    return
  }

  # Data-driven: read the postgres network endpoint from services.json.
  $postgresConfig = & {
    # check-suppress:suppression_doc: probe -- services.json may not exist yet; $null check handles absence.
    $svc = Get-Content -Raw (Join-Path $RepoRoot 'src/modules/services.json') -ErrorAction SilentlyContinue | ConvertFrom-Json
    if ($svc.postgres.network.default) { $svc.postgres.network.default } else { @{ host = '127.0.0.1'; port = 5432 } }
  }
  $postgresHost = $postgresConfig.host
  $postgresPort = [string]$postgresConfig.port

  $postgresBin = Get-PostgresBinary -Name 'postgres.exe'
  $initdbBin = Get-PostgresBinary -Name 'initdb.exe'
  $psqlBin = Get-PostgresBinary -Name 'psql.exe'
  $pgIsReadyBin = Get-PostgresBinary -Name 'pg_isready.exe'

  if ($null -eq $postgresBin -or $null -eq $initdbBin -or $null -eq $psqlBin -or $null -eq $pgIsReadyBin) {
    Write-NucleusInfo -CommandName 'postgres' "postgres binaries not found; installing via WinGet (PostgreSQL.PostgreSQL.18)"
    # check-suppress:suppression_doc: probe whether winget is available; throws when absent.
    $wingetCmd = Get-Command -Name "winget" -ErrorAction SilentlyContinue
    if ($null -eq $wingetCmd) {
      throw "winget not found; cannot install PostgreSQL. Install PostgreSQL.PostgreSQL.18 manually or run the package DSC step first."
    }
    & winget.exe install --exact --id PostgreSQL.PostgreSQL.18 --source winget --accept-package-agreements --accept-source-agreements > $null
    $postgresBin = Get-PostgresBinary -Name 'postgres.exe'
    $initdbBin = Get-PostgresBinary -Name 'initdb.exe'
    $psqlBin = Get-PostgresBinary -Name 'psql.exe'
    $pgIsReadyBin = Get-PostgresBinary -Name 'pg_isready.exe'
    if ($null -eq $postgresBin -or $null -eq $initdbBin -or $null -eq $psqlBin -or $null -eq $pgIsReadyBin) {
      throw "PostgreSQL binaries still not found after WinGet install; check the install log."
    }
  }

  $programDataDir = Join-Path -Path $env:ProgramData -ChildPath "nucleus\postgres"
  $dataDir = Join-Path -Path $programDataDir -ChildPath "data"
  $logDir = Get-NucleusSystemLogDir
  $serviceLogDir = Join-Path -Path $logDir -ChildPath "postgres"
  $secretsDir = Join-Path -Path $env:ProgramData -ChildPath "nucleus\secrets"
  $null = New-Item -Path $programDataDir -ItemType Directory -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
  $null = New-Item -Path $dataDir -ItemType Directory -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
  $null = New-Item -Path $serviceLogDir -ItemType Directory -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded

  # Password from the secrets catalogue. env_postgres_password is not materialised
  # by Task 9 yet; fail clearly rather than inventing a default.
  $passwordFile = Join-Path -Path $secretsDir -ChildPath "env_postgres_password"
  $postgresPassword = $null
  if (Test-Path -Path $passwordFile -PathType Leaf) {
    $postgresPassword = (Get-Content -Path $passwordFile -Raw -Encoding UTF8).Trim()
  }
  if ([string]::IsNullOrWhiteSpace($postgresPassword)) {
    throw "PostgreSQL password secret not found at $passwordFile; Task 9 must add env_postgres_password to src/modules/env/env-secrets.json and src/secrets/system.yml, and apply must materialise it before this service can converge."
  }

  $pgVersionFile = Join-Path -Path $dataDir -ChildPath "PG_VERSION"
  if (-not (Test-Path -Path $pgVersionFile -PathType Leaf)) {
    $pwFile = Join-Path -Path $programDataDir -ChildPath "initdb.pwfile"
    try {
      [System.IO.File]::WriteAllText($pwFile, $postgresPassword, [System.Text.UTF8Encoding]::new($false))
      & $initdbBin `
        -D $dataDir `
        --username=postgres `
        --auth-local=trust `
        --auth-host=scram-sha-256 `
        --encoding=UTF8 `
        --locale=C `
        --pwfile=$pwFile `
        --no-instructions > $null
      if ($LASTEXITCODE -ne 0) {
        throw "initdb failed with exit code $LASTEXITCODE"
      }
    }
    finally {
      if (Test-Path -Path $pwFile -PathType Leaf) {
        Remove-Item -Path $pwFile -Force
      }
    }
  }

  $postgresConf = Join-Path -Path $dataDir -ChildPath "postgresql.conf"
  $confLines = @(
    "# Managed by nucleus Sync-PostgresService. Do not edit by hand."
    "listen_addresses = '$postgresHost'"
    "port = $postgresPort"
    "password_encryption = 'scram-sha-256'"
    "logging_collector = on"
    "log_directory = '$($serviceLogDir -replace '\\', '/')'"
    "log_filename = 'postgresql.log'"
  )
  [System.IO.File]::WriteAllText($postgresConf, ($confLines -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))

  $pgHbaConf = Join-Path -Path $dataDir -ChildPath "pg_hba.conf"
  $hbaLines = @(
    "# Managed by nucleus Sync-PostgresService. Do not edit by hand."
    "local   all             all                                     trust"
    "host    all             all             127.0.0.1/32            scram-sha-256"
    "host    all             all             ::1/128                 scram-sha-256"
  )
  [System.IO.File]::WriteAllText($pgHbaConf, ($hbaLines -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))

  $serviceCommand = "`"$postgresBin`" -D `"$dataDir`""
  # check-suppress:suppression_doc: probe whether service already exists; Get-Service throws when absent.
  $existingService = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
  if ($null -eq $existingService) {
    Set-NucleusService -Name $serviceName -BinaryPath $serviceCommand -DisplayName "nucleus PostgreSQL database" -Description "Managed PostgreSQL for cross-service persistence ($postgresHost`:$postgresPort)"
    Write-NucleusInfo -CommandName 'postgres' "created SCM service '$serviceName'"
  }
  else {
    Set-NucleusService -Name $serviceName -BinaryPath $serviceCommand -DisplayName "nucleus PostgreSQL database" -Description "Managed PostgreSQL for cross-service persistence ($postgresHost`:$postgresPort)"
    Write-NucleusInfo -CommandName 'postgres' "updated SCM service '$serviceName'"
  }

  # Bootstrap the litellm role/database idempotently after the service is running.
  $ready = $false
  for ($i = 0; $i -lt 60; $i++) {
    & $pgIsReadyBin -h $postgresHost -p $postgresPort -q > $null 2>&1  # check-suppress:suppression_doc: readiness probe; non-zero means not ready yet
    if ($LASTEXITCODE -eq 0) {
      $ready = $true
      break
    }
    Start-Sleep -Seconds 1
  }
  if (-not $ready) {
    throw "PostgreSQL service did not become ready on $postgresHost`:$postgresPort within 60 seconds"
  }

  $escapedPassword = $postgresPassword.Replace("'", "''")
  $bootstrapSql = @(
    "SELECT 'CREATE ROLE litellm LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'litellm')\gexec"
    "ALTER ROLE litellm WITH PASSWORD '$escapedPassword';"
    "SELECT 'CREATE DATABASE litellm OWNER litellm' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'litellm')\gexec"
    "ALTER DATABASE litellm OWNER TO litellm;"
  ) -join "`n"
  $sqlFile = Join-Path -Path $programDataDir -ChildPath "bootstrap.sql"
  try {
    [System.IO.File]::WriteAllText($sqlFile, $bootstrapSql + "`n", [System.Text.UTF8Encoding]::new($false))
    & $psqlBin -h $postgresHost -p $postgresPort -U postgres -d postgres -v ON_ERROR_STOP=1 -f $sqlFile > $null
    if ($LASTEXITCODE -ne 0) {
      throw "PostgreSQL bootstrap SQL failed with exit code $LASTEXITCODE"
    }
  }
  finally {
    if (Test-Path -Path $sqlFile -PathType Leaf) {
      Remove-Item -Path $sqlFile -Force
    }
  }

  Write-NucleusInfo -CommandName 'postgres' "ensured SCM service on $postgresHost`:$postgresPort"
}

function Get-PostgresBinary {
  <#
  .SYNOPSIS
    Locates a PostgreSQL binary by name.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$Name
  )

  # check-suppress:suppression_doc: probe whether binary is on PATH; Get-Command throws when absent.
  $command = Get-Command -Name $Name -ErrorAction SilentlyContinue
  if ($null -ne $command) {
    return $command.Source
  }

  $programFiles = @($env:ProgramFiles, ${env:ProgramFiles(x86)}) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Select-Object -Unique
  foreach ($root in $programFiles) {
    $postgresRoot = Join-Path -Path $root -ChildPath "PostgreSQL"
    if (-not (Test-Path -Path $postgresRoot -PathType Container)) {
      continue
    }
    # check-suppress:suppression_doc: probe PostgreSQL install directories; absent root is handled by the null return.
  $candidate = Get-ChildItem -Path $postgresRoot -Directory -ErrorAction SilentlyContinue |
      Sort-Object -Property Name -Descending |
      ForEach-Object { Join-Path -Path $_.FullName -ChildPath "bin\$Name" } |
      Where-Object { Test-Path -Path $_ -PathType Leaf } |
      Select-Object -First 1
    if (-not [string]::IsNullOrWhiteSpace($candidate)) {
      return $candidate
    }
  }

  return $null
}
