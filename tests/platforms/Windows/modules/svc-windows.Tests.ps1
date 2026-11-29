<#
.SYNOPSIS
  Pester tests for svc.ps1 internal functions.

.DESCRIPTION
  Tests the Format-StatusTable, Resolve-ServiceName, Get-ServiceStatus,
  and Invoke-ServiceAction functions by sourcing the function definitions
  from svc.ps1 with a mock $Registry.

  Run with: pwsh -NoProfile -Command "Invoke-Pester tests/platforms/Windows/modules/svc-windows.Tests.ps1 -Passthru"
#>

BeforeAll {
  # Read svc.ps1 and extract function definitions using the PowerShell AST parser.
  # This handles nested braces correctly, unlike simple regex approaches.
  $svcPs1Path = Join-Path $PSScriptRoot '../../../../scripts/svc.ps1'
  $svcPs1Content = Get-Content -Path $svcPs1Path -Raw
  $tokens = $null
  $errors = $null
  $ast = [System.Management.Automation.Language.Parser]::ParseInput($svcPs1Content, [ref]$tokens, [ref]$errors)

  # Extract all function definitions from the AST.
  $functionAsts = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)
  $functionCode = ($functionAsts | ForEach-Object { $_.Extent.Text }) -join "`n"

  # Script-scoped mock Registry (models the filtered structure from svc.ps1 main logic).
  $Script:Registry = @{
    'ollama' = @{
      displayName = 'Ollama'
      description = 'LLM inference server'
      network     = @{ default = @{ host = '127.0.0.1'; port = 11434; protocol = 'http' } }
      hostEntry   = @{ type = 'windows-native'; service = 'ollama' }
    }
    'sshd' = @{
      displayName = 'SSH Server'
      description = 'Remote shell access via SSH'
      network     = @{ default = @{ host = '0.0.0.0'; port = 22; protocol = 'tcp' } }
      hostEntry   = @{ type = 'windows-native'; service = 'sshd' }
    }
    'cloud-drive' = @{
      displayName = 'Cloud Drive Mounts'
      description = 'rclone FUSE cloud drive mounts'
      hostEntry   = @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount'; prefixMatch = $true; service = 'NucleusCloudMount-' }
    }
    'camilladsp' = @{
      displayName = 'CamillaDSP'
      description = 'Audio processor'
      network     = @{ websocket = @{ host = '127.0.0.1'; port = 1234; protocol = 'tcp' } }
      hostEntry   = @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
    }
  }

  # Script-scoped mock RegistryRaw (raw JSON structure before main processing).
  $Script:RegistryRaw = @{
    'ollama' = @{
      displayName = 'Ollama'
      description = 'LLM inference server'
      network     = @{ default = @{ host = '127.0.0.1'; port = 11434; protocol = 'http' } }
      hosts       = @{ Windows = @{ platform = 'Windows'; type = 'windows-native'; service = 'ollama'; logging = @{ capture = 'all' } } }
      logging     = @{ maxSize = 10000000 }
    }
    'sshd' = @{
      displayName = 'SSH Server'
      description = 'Remote shell access via SSH'
      network     = @{ default = @{ host = '0.0.0.0'; port = 22; protocol = 'tcp' } }
      hosts       = @{ Windows = @{ platform = 'Windows'; type = 'windows-native'; service = 'sshd' } }
    }
    'cloud-drive' = @{
      displayName = 'Cloud Drive Mounts'
      description = 'rclone FUSE cloud drive mounts'
      hosts       = @{ Windows = @{ platform = 'Windows'; type = 'windows-schtask'; taskPath = '\NucleusCloudMount'; prefixMatch = $true; service = 'NucleusCloudMount-'; logging = @{ capture = 'stderr'; instanceDirs = @{ user = @('cloud-drive-mount-<instance>') } } } }
    }
    'camilladsp' = @{
      displayName = 'CamillaDSP'
      description = 'Audio processor'
      network     = @{ websocket = @{ host = '127.0.0.1'; port = 1234; protocol = 'tcp' } }
      hosts       = @{ Windows = @{ platform = 'Windows'; type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' } }
    }
  }

  # Pester v5 cannot Mock commands that do not exist in the session (verified
  # empirically), so every mocked command absent from non-Windows CI hosts needs
  # a stub definition first, log-management helpers sourced by svc.ps1 and
  # Windows-only cmdlets. Each Mock below overrides its stub.
  function Get-NucleusLogDir { throw 'stub: Get-NucleusLogDir' }
  function Get-NucleusSystemLogDir { throw 'stub: Get-NucleusSystemLogDir' }
  function Get-UserAutostartCommand { throw 'stub: Get-UserAutostartCommand' }
  # PSSA: these stubs intentionally shadow built-in cmdlets (Pester v5 cannot
  # Mock nonexistent commands) and are immediately replaced by Mock definitions;
  # the inline suppressions are scoped to each stub only.
  function Get-WinEvent {
    # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- test stub shadows built-in cmdlet for Pester Mock
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
    param()
    throw 'stub: Get-WinEvent'
  }
  function ConvertTo-SanitizedText { process { $_ } }
  function Get-ScheduledTask { throw 'stub: Get-ScheduledTask' }
  function Get-CimInstance {
    # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- test stub shadows built-in cmdlet for Pester Mock
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
    param()
    throw 'stub: Get-CimInstance'
  }
  function Get-Service {
    # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- test stub shadows built-in cmdlet for Pester Mock
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
    param()
    throw 'stub: Get-Service'
  }
  function Start-Service {
    # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- test stub shadows built-in cmdlet for Pester Mock
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
    # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test stub throws; Mock supplies behavior
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
    param()
    throw 'stub: Start-Service'
  }
  function Stop-Service {
    # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- test stub shadows built-in cmdlet for Pester Mock
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
    # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test stub throws; Mock supplies behavior
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
    param()
    throw 'stub: Stop-Service'
  }
  function Restart-Service {
    # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- test stub shadows built-in cmdlet for Pester Mock
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
    # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test stub throws; Mock supplies behavior
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
    param()
    throw 'stub: Restart-Service'
  }
  # Params declared so Pester binds them for -ParameterFilter assertions.
  function Set-Service {
    # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- test stub shadows built-in cmdlet for Pester Mock
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
    # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test stub throws; Mock supplies behavior
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
    # check-suppress:SuppressMessageAttribute: PSReviewUnusedParameter -- params bind Pester -ParameterFilter assertions
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSReviewUnusedParameter', '')]
    param([string]$Name, [string]$StartupType, [string]$ErrorAction)
    throw 'stub: Set-Service'
  }
  # Write-Nucleus* helpers come from Format-NucleusOutput.psm1 (not dot-sourced
  # here); stub them to mirror production so Write-Error interception works.
  function Write-NucleusError { param([string]$Message) Write-Error "svc: error: $Message" }
  function Write-NucleusWarning { param([string]$Message) Write-Warning "svc: warning: $Message" }
  function Write-NucleusInfo { param([string]$CommandName, [string]$Message) Write-Information "svc: [$CommandName] $Message" }
  function Start-ScheduledTask {
    # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test stub throws; Mock supplies behavior
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
    param()
    throw 'stub: Start-ScheduledTask'
  }
  function Stop-ScheduledTask {
    # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test stub throws; Mock supplies behavior
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
    param()
    throw 'stub: Stop-ScheduledTask'
  }
  function Enable-ScheduledTask { throw 'stub: Enable-ScheduledTask' }
  function Disable-ScheduledTask { throw 'stub: Disable-ScheduledTask' }
  function Invoke-ServiceLivenessProbe {
    param([object]$Endpoint)
    throw "stub: Invoke-ServiceLivenessProbe($Endpoint)"
  }

  # Mock external dependencies for log functions.
  Mock Get-NucleusLogDir { return 'TestDrive:\nucleus\logs' }
  Mock Get-NucleusSystemLogDir { return 'TestDrive:\nucleus\system-logs' }
  Mock Get-WinEvent { return @() }
  Mock ConvertTo-SanitizedText { process { $_ } }
  # Resolution enumerates scheduled tasks; an empty default keeps unrelated
  # tests order-independent (per-context Mocks replace it).
  Mock Get-ScheduledTask { return @() }

  # Script-scoped host (constant for Windows).
  $Script:NucleusHost = 'Windows'
  $NucleusHost = $Script:NucleusHost

  # Prefix-match instance resolution lives in its own module, mirroring
  # src/scripts/lib/svc-instances.sh on POSIX.
  . (Join-Path $PSScriptRoot '../../../../src/platforms/Windows/modules/Get-NucleusServiceInstance.ps1')

  # The module must be loaded before it can be mocked. An empty default keeps
  # unrelated tests order-independent (per-context Mocks replace it).
  Mock Get-NucleusConfiguredInstanceList { return @() }

  # Clear-HealthRecord is defined in ServiceHealth.ps1 (dot-sourced by svc.ps1 at
  # runtime). Stub it here so action-dispatch tests can mock and assert calls.
  function Clear-HealthRecord {
    # check-suppress:SuppressMessageAttribute: PSReviewUnusedParameter -- param binds Pester -ParameterFilter assertions
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSReviewUnusedParameter', '')]
    param([Parameter(Mandatory)][string]$Instance)
  }

  # Dot-source the function definitions.
  . ([scriptblock]::Create($functionCode))
}

# ---------------------------------------------------------------------------
# Format-StatusTable
# ---------------------------------------------------------------------------

Describe 'Format-StatusTable' {
  It 'outputs table with headers and separator when Json is false' {
    $Script:Json = $false
    $rows = @(
      @{ class = 'live'; id = 'ollama'; displayName = 'Ollama'; status = 'active'; running = $true; pid = 12345 }
      @{ class = 'live'; id = 'sshd'; displayName = 'SSH Server'; status = 'inactive'; running = $false; pid = $null }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Not -BeNullOrEmpty
    $output | Should -Match 'ID\s+Name\s+Status\s+Running\s+PID'
    $output | Should -Match 'ollama'
    $output | Should -Match '12345'
    $output | Should -Match 'inactive'
  }

  It 'outputs compressed JSON when Json is true' {
    $Script:Json = $true
    $rows = @(
      @{ class = 'live'; id = 'ollama'; displayName = 'Ollama'; status = 'active'; running = $true; pid = 12345 }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Not -BeNullOrEmpty
    $output | Should -Match '"version":1'
    $output | Should -Match '"services"'
    $output | Should -Match '"ollama"'
  }

  It 'omits error rows in JSON mode' {
    $Script:Json = $true
    $rows = @(
      @{ class = 'live'; id = 'ollama'; displayName = 'Ollama'; status = 'active'; running = $true; pid = 12345 }
      @{ class = 'error'; id = 'cloud-driv'; displayName = 'cloud-driv'; status = 'n/a'; running = '-'; pid = '-' }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Match '"ollama"'
    $output | Should -Not -Match 'cloud-driv'
  }

  It 'reports error rows as n/a under the requested name' {
    $Script:Json = $false
    $rows = @(
      @{ class = 'error'; id = 'cloud-driv'; displayName = 'cloud-driv'; status = 'n/a'; running = '-'; pid = '-' }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Match 'cloud-driv'
    $output | Should -Match 'n/a'
    $output | Should -Not -Match 'unknown'
  }

  It 'reports pseudo rows as n/a instead of inactive' {
    $Script:Json = $false
    $rows = @(
      @{ class = 'pseudo'; id = 'cloud-drive'; displayName = 'Cloud Drive Mounts'; status = 'n/a'; running = '-'; pid = '-' }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Match 'cloud-drive'
    $output | Should -Match 'n/a'
    $output | Should -Not -Match 'inactive'
  }

  It 'prints the instance id with its display name for instance rows' {
    $Script:Json = $false
    $rows = @(
      @{ class = 'live'; id = '\NucleusCloudMount\NucleusCloudMount-work'; displayName = 'Cloud Drive Mounts (work)'; status = 'active'; running = $true; pid = 4321 }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Match 'Cloud Drive Mounts \(work\)'
    $output | Should -Match '4321'
  }

  It 'formats PID as "-" when pid is null' {
    $Script:Json = $false
    $rows = @(
      @{ class = 'live'; id = 'sshd'; displayName = 'SSH Server'; status = 'inactive'; running = $false; pid = $null }
    )
    $output = Format-StatusTable -Rows $rows
    $lines = $output -split "`n"
    $dataLines = $lines | Where-Object { $_ -match 'sshd' }
    $dataLines | ForEach-Object { $_ | Should -Match '\s-\s+n/a\s*$' }
  }

  It 'formats PID as number when pid is present' {
    $Script:Json = $false
    $rows = @(
      @{ class = 'live'; id = 'ollama'; displayName = 'Ollama'; status = 'active'; running = $true; pid = 9876 }
    )
    $output = Format-StatusTable -Rows $rows
    $lines = $output -split "`n"
    $dataLines = $lines | Where-Object { $_ -match 'ollama' }
    $dataLines | ForEach-Object { $_ | Should -Match '9876' }
  }

  It 'includes Liveness column in text output' {
    $Script:Json = $false
    $rows = @(
      @{ class = 'live'; id = 'ollama'; displayName = 'Ollama'; status = 'active'; running = $true; pid = 123; liveness = 'live' }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Match 'Liveness'
    $output | Should -Match 'live'
  }

  It 'includes liveness in JSON output' {
    $Script:Json = $true
    $rows = @(
      @{ class = 'live'; id = 'ollama'; displayName = 'Ollama'; status = 'active'; running = $true; pid = 123; liveness = 'dead' }
    )
    $output = Format-StatusTable -Rows $rows
    $output | Should -Match '"liveness":"dead"'
  }
}

# ---------------------------------------------------------------------------
# Resolve-ServiceName
# ---------------------------------------------------------------------------

Describe 'Resolve-ServiceName' {
  It 'resolves every registry entry when no names are given' {
    $resolved = @(Resolve-ServiceName -Names @())
    $resolved.instanceId | Should -Contain 'ollama'
    $resolved.instanceId | Should -Contain 'sshd'
    $resolved.instanceId | Should -Contain 'camilladsp'
  }

  It 'includes a prefix-match entry with no live instance as a pseudo row' {
    Mock Get-ScheduledTask { return @() }

    $resolved = @(Resolve-ServiceName -Names @('cloud-drive'))
    $resolved.instanceId | Should -Contain 'cloud-drive'
    $resolved.Count | Should -Be 1
    $resolved[0].class | Should -Be 'pseudo'
    $resolved[0].registryKey | Should -Be 'cloud-drive'
  }

  It 'returns a live row for a known service' {
    $resolved = @(Resolve-ServiceName -Names @('ollama'))
    $resolved.Count | Should -Be 1
    $resolved[0].class | Should -Be 'live'
    $resolved[0].instanceId | Should -Be 'ollama'
    $resolved[0].hostEntry.service | Should -Be 'ollama'
  }

  It 'returns an error row that carries the requested name' {
    $resolved = @(Resolve-ServiceName -Names @('nonexistent'))
    $resolved.Count | Should -Be 1
    $resolved[0].class | Should -Be 'error'
    $resolved[0].instanceId | Should -Be 'nonexistent'
    $resolved[0].displayName | Should -Be 'nonexistent'
    $resolved[0].hostEntry.error | Should -Be 'service not found in registry'
  }

  It 'resolves multiple services' {
    $resolved = @(Resolve-ServiceName -Names @('ollama', 'sshd'))
    $resolved.instanceId | Should -Contain 'ollama'
    $resolved.instanceId | Should -Contain 'sshd'
  }

  Context 'prefix expansion (schtask)' {
    It 'expands prefix-match with matching scheduled tasks' {
      Mock Get-ScheduledTask {
        return @(
          [PSCustomObject]@{ TaskName = 'NucleusCloudMount-work'; TaskPath = '\NucleusCloudMount\'; State = 'Ready' }
        )
      }

      $resolved = @(Resolve-ServiceName -Names @('cloud-drive'))
      $resolved.Count | Should -Be 1
      $resolved[0].class | Should -Be 'live'
      $resolved[0].registryKey | Should -Be 'cloud-drive'
      $resolved[0].instanceId | Should -Be '\NucleusCloudMount\NucleusCloudMount-work'
      $resolved[0].displayName | Should -Be 'Cloud Drive Mounts (work)'
      $resolved[0].hostEntry.type | Should -Be 'windows-schtask'
      $resolved[0].hostEntry.taskPath | Should -Be '\NucleusCloudMount\NucleusCloudMount-work'
    }

    It 'ignores tasks that do not match the prefix' {
      Mock Get-ScheduledTask {
        return @(
          [PSCustomObject]@{ TaskName = 'NucleusCloudMount-work'; TaskPath = '\NucleusCloudMount\'; State = 'Ready' }
          [PSCustomObject]@{ TaskName = 'OtherTask'; TaskPath = '\NucleusCloudMount\'; State = 'Ready' }
          [PSCustomObject]@{ TaskName = 'NucleusCamillaDSP'; TaskPath = '\'; State = 'Ready' }
        )
      }

      $resolved = @(Resolve-ServiceName -Names @('cloud-drive'))
      $resolved.Count | Should -Be 1
      $resolved[0].instanceId | Should -Be '\NucleusCloudMount\NucleusCloudMount-work'
    }

    It 'accepts a printed instance id as a service name' {
      Mock Get-ScheduledTask {
        return @(
          [PSCustomObject]@{ TaskName = 'NucleusCloudMount-work'; TaskPath = '\NucleusCloudMount\'; State = 'Ready' }
        )
      }

      $resolved = @(Resolve-ServiceName -Names @('\NucleusCloudMount\NucleusCloudMount-work'))
      $resolved.Count | Should -Be 1
      $resolved[0].class | Should -Be 'live'
      $resolved[0].registryKey | Should -Be 'cloud-drive'
      $resolved[0].displayName | Should -Be 'Cloud Drive Mounts (work)'
    }

    It 'reports a mistyped instance id as an error naming the prefix' {
      Mock Get-ScheduledTask {
        return @(
          [PSCustomObject]@{ TaskName = 'NucleusCloudMount-work'; TaskPath = '\NucleusCloudMount\'; State = 'Ready' }
        )
      }

      $resolved = @(Resolve-ServiceName -Names @('\NucleusCloudMount\NucleusCloudMount-nope'))
      $resolved.Count | Should -Be 1
      $resolved[0].class | Should -Be 'error'
      $resolved[0].instanceId | Should -Be '\NucleusCloudMount\NucleusCloudMount-nope'
      $resolved[0].hostEntry.error | Should -Match 'no such instance'
    }
  }
}

Describe 'New-StatusRow' {
  It 'reports non-live rows as n/a without probing' {
    Mock Get-ServiceStatus { throw 'Get-ServiceStatus must not be called' }

    $row = New-StatusRow -ResolvedRow @{ registryKey = 'cloud-drive'; displayName = 'Cloud Drive Mounts'; hostEntry = @{ prefixMatch = $true }; instanceId = 'cloud-drive'; class = 'pseudo' }
    $row.status | Should -Be 'n/a'
    $row.running | Should -Be '-'
    $row.pid | Should -Be '-'
    $row.liveness | Should -Be 'n/a'
    Should -Invoke Get-ServiceStatus -Exactly 0
  }

  It 'reports configured rows as not-loaded without probing' {
    Mock Get-ServiceStatus { throw 'Get-ServiceStatus must not be called' }

    $row = New-StatusRow -ResolvedRow @{ registryKey = 'cloud-drive'; displayName = 'Cloud Drive Mounts (work)'; hostEntry = @{ prefixMatch = $true; taskPath = '\NucleusCloudMount\NucleusCloudMount-work'; configured = $true }; instanceId = '\NucleusCloudMount\NucleusCloudMount-work'; class = 'configured' }
    $row.status | Should -Be 'not-loaded'
    $row.running | Should -Be '-'
    $row.pid | Should -Be '-'
    $row.liveness | Should -Be 'n/a'
    $row.configured | Should -Be $true
    Should -Invoke Get-ServiceStatus -Exactly 0
  }

  It 'probes live rows and labels them with the instance id' {
    Mock Get-ServiceStatus { return @{ status = 'active'; running = $true; pid = 42 } }

    $row = New-StatusRow -ResolvedRow @{ registryKey = 'cloud-drive'; displayName = 'Cloud Drive Mounts (work)'; hostEntry = @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work' }; instanceId = '\NucleusCloudMount\NucleusCloudMount-work'; class = 'live' }
    $row.id | Should -Be '\NucleusCloudMount\NucleusCloudMount-work'
    $row.displayName | Should -Be 'Cloud Drive Mounts (work)'
    $row.status | Should -Be 'active'
    $row.class | Should -Be 'live'
    $row.liveness | Should -Be '-'
  }
}

Describe 'Get-ServiceLiveness' {
  It 'returns live when probe reports live' {
    Mock Invoke-ServiceLivenessProbe { return [pscustomobject]@{ Status = 'live'; Reason = 'live' } }
    $row = @{ registryKey = 'ollama'; class = 'live'; hostEntry = $Script:Registry['ollama'].hostEntry }
    Get-ServiceLiveness -ResolvedRow $row | Should -Be 'live'
  }

  It 'returns dead when probe reports dead' {
    Mock Invoke-ServiceLivenessProbe { return [pscustomobject]@{ Status = 'dead'; Reason = 'dead:connect-failed' } }
    $row = @{ registryKey = 'ollama'; class = 'live'; hostEntry = $Script:Registry['ollama'].hostEntry }
    Get-ServiceLiveness -ResolvedRow $row | Should -Be 'dead'
  }

  It 'returns unknown when probe reports unknown' {
    Mock Invoke-ServiceLivenessProbe { return [pscustomobject]@{ Status = 'unknown'; Reason = 'unknown:timeout' } }
    $row = @{ registryKey = 'ollama'; class = 'live'; hostEntry = $Script:Registry['ollama'].hostEntry }
    Get-ServiceLiveness -ResolvedRow $row | Should -Be 'unknown'
  }

  It 'returns - when live row has no default endpoint' {
    $row = @{ registryKey = 'cloud-drive'; class = 'live'; hostEntry = $Script:Registry['cloud-drive'].hostEntry }
    Get-ServiceLiveness -ResolvedRow $row | Should -Be '-'
  }

  It 'returns n/a for non-live rows' {
    $row = @{ registryKey = 'cloud-drive'; class = 'configured'; hostEntry = $Script:Registry['cloud-drive'].hostEntry }
    Get-ServiceLiveness -ResolvedRow $row | Should -Be 'n/a'
  }
}

# ---------------------------------------------------------------------------
# Get-ServiceStatus
# ---------------------------------------------------------------------------

Describe 'Get-ServiceStatus' {
  Context 'native type' {
    It 'returns active status for running service' {
      Mock Get-Service {
        return [PSCustomObject]@{ Status = 'Running'; StartType = 'Automatic' }
      }
      Mock Get-CimInstance {
        return [PSCustomObject]@{ ProcessId = 12345 }
      }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-native'; service = 'ollama' }
      $status.status | Should -Be 'active'
      $status.running | Should -Be $true
      $status.enabled | Should -Be $true
    }

    It 'returns inactive status for stopped service' {
      Mock Get-Service {
        return [PSCustomObject]@{ Status = 'Stopped'; StartType = 'Manual' }
      }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-native'; service = 'sshd' }
      $status.status | Should -Be 'inactive'
      $status.running | Should -Be $false
      $status.enabled | Should -Be $false
    }

    It 'returns not-found when Get-Service throws' {
      Mock Get-Service { throw 'not found' }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-native'; service = 'nonexistent' }
      $status.status | Should -Be 'not-found'
      $status.running | Should -Be $false
    }
  }

  Context 'schtask type' {
    It 'returns active for running task' {
      Mock Get-ScheduledTask {
        return [PSCustomObject]@{ State = 'Running' }
      }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $status.status | Should -Be 'active'
      $status.running | Should -Be $true
    }

    It 'returns inactive for ready task' {
      Mock Get-ScheduledTask {
        return [PSCustomObject]@{ State = 'Ready' }
      }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $status.status | Should -Be 'inactive'
      $status.running | Should -Be $false
      $status.enabled | Should -Be $true
    }

    It 'returns disabled for disabled task' {
      Mock Get-ScheduledTask {
        return [PSCustomObject]@{ State = 'Disabled' }
      }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $status.status | Should -Be 'disabled'
      $status.enabled | Should -Be $false
    }

    It 'returns not-found when Get-ScheduledTask throws' {
      Mock Get-ScheduledTask { throw 'not found' }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-schtask'; taskPath = '\Unknown' }
      $status.status | Should -Be 'not-found'
    }
  }

  Context 'user-autostart type' {
    It 'reports the per-user logon carrier instead of an unknown service' {
      Mock Get-UserAutostartCommand { return 'hermes --profile gateway gateway run --replace' }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-user-autostart'; service = 'nucleus-hermes-gateway' }
      $status.status | Should -Be 'user-autostart'
      $status.enabled | Should -Be $true
      $status.running | Should -Be $false
      $status.error | Should -BeNullOrEmpty
    }

    It 'reports not-found when the logon carrier is absent' {
      Mock Get-UserAutostartCommand { return '' }

      $status = Get-ServiceStatus -HostEntry @{ type = 'windows-user-autostart'; service = 'nucleus-hermes-gateway' }
      $status.status | Should -Be 'not-found'
      $status.enabled | Should -Be $false
    }
  }

  Context 'unknown type' {
    It 'returns unknown status' {
      $status = Get-ServiceStatus -HostEntry @{ type = 'unsupported' }
      $status.status | Should -Be 'unknown'
      $status.error | Should -Match 'unsupported type'
    }
  }
}
# ---------------------------------------------------------------------------
# Get-ServiceActionWarning
# ---------------------------------------------------------------------------

Describe 'Get-ServiceActionWarning' {
  Context 'stop' {
    It 'warns that a stopped scheduled task runs again at its next trigger' {
      (Get-ServiceActionWarning -Action 'stop' -HostEntry @{ type = 'windows-schtask' }) |
        Should -Match 'next trigger'
    }

    It 'names -Disable as the remedy' {
      (Get-ServiceActionWarning -Action 'stop' -HostEntry @{ type = 'windows-schtask' }) |
        Should -Match '-Disable'
    }

    It 'stays silent for a manually stopped service' {
      Get-ServiceActionWarning -Action 'stop' -HostEntry @{ type = 'windows-native' } | Should -BeNullOrEmpty
    }

    It 'stays silent for an unsupported type' {
      Get-ServiceActionWarning -Action 'stop' -HostEntry @{ type = 'unsupported' } | Should -BeNullOrEmpty
    }
  }

  Context 'start' {
    It 'warns and names -Enable when the service does not start automatically' {
      Mock Get-Service {
        return [PSCustomObject]@{ Status = 'Stopped'; StartType = 'Manual' }
      }

      $warning = Get-ServiceActionWarning -Action 'start' -HostEntry @{ type = 'windows-native'; service = 'sshd' }
      $warning | Should -Match 'not enabled'
      $warning | Should -Match '-Enable'
    }

    It 'stays silent when the service starts automatically' {
      Mock Get-Service {
        return [PSCustomObject]@{ Status = 'Running'; StartType = 'Automatic' }
      }

      Get-ServiceActionWarning -Action 'start' -HostEntry @{ type = 'windows-native'; service = 'ollama' } | Should -BeNullOrEmpty
    }

    It 'warns and names -Enable for a disabled scheduled task' {
      Mock Get-ScheduledTask {
        return [PSCustomObject]@{ State = 'Disabled' }
      }

      $warning = Get-ServiceActionWarning -Action 'start' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $warning | Should -Match '-Enable'
    }

    It 'stays silent for an enabled scheduled task' {
      Mock Get-ScheduledTask {
        return [PSCustomObject]@{ State = 'Ready' }
      }

      Get-ServiceActionWarning -Action 'start' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' } | Should -BeNullOrEmpty
    }

    It 'stays silent for a service that is not installed, because the start reports it' {
      Mock Get-Service { throw 'not found' }

      Get-ServiceActionWarning -Action 'start' -HostEntry @{ type = 'windows-native'; service = 'gone' } | Should -BeNullOrEmpty
    }
  }
}

# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

Describe 'Dispatch' {
  BeforeAll {
    # Extract the switch ($Action) dispatch statement from the svc.ps1 AST.
    $switchAsts = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.SwitchStatementAst] }, $true)
    # Filter to the outermost switch ($Action) that contains 'list' (only the
    # top-level dispatch switch has it; the inner one in Invoke-ServiceAction
    # only has start/stop/restart/enable/disable/status).
    $dispatchSwitchAst = $switchAsts | Where-Object { $_.Condition.Extent.Text -eq '$Action' -and $_.Extent.Text -match "'list'" } | Select-Object -First 1
    $dispatchSwitchText = $dispatchSwitchAst.Extent.Text -replace '\bexit\b', 'throw'

    # Row builders for the Resolve-ServiceName Mocks (resolution returns rows).
    function New-TestRow {
      # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test helper builds an in-memory row
      [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
      param(
        [string]$RegistryKey,
        [string]$DisplayName,
        [string]$InstanceId,
        [string]$Class,
        [hashtable]$HostEntry
      )
      return @{ registryKey = $RegistryKey; displayName = $DisplayName; hostEntry = $HostEntry; instanceId = $InstanceId; class = $Class }
    }

    function New-LiveRow {
      # check-suppress:SuppressMessageAttribute: PSUseShouldProcessForStateChangingFunctions -- test helper builds an in-memory row
      [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '')]
      param([string]$Key = 'ollama')
      return New-TestRow -RegistryKey $Key -DisplayName $Key -InstanceId $Key -Class 'live' -HostEntry $Script:Registry[$Key].hostEntry
    }

    # Test helper that wraps the switch dispatch for testing.
    function Invoke-Dispatch {
      # Disable and Enable are read by the dot-sourced dispatch text, which PSSA cannot see.
      # check-suppress:SuppressMessageAttribute: PSReviewUnusedParameter -- the dispatch text reads them
      [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSReviewUnusedParameter', '')]
      param(
        [string]$Action,
        [string[]]$ServiceName,
        [switch]$Disable,
        [switch]$Enable
      )
      # Parameters consumed by the dynamic switch dispatch below.
      Write-Debug "Invoke-Dispatch: Action=$Action ServiceName=$($ServiceName -join ',')"
      $Registry = $Script:Registry
      $RegistryRaw = $Script:RegistryRaw
      $NucleusHost = $Script:NucleusHost
      $Json = $Script:Json
      . ([scriptblock]::Create($dispatchSwitchText))
    }
  }

  BeforeEach {
    $Script:Json = $false
  }

  Context 'action routing' {
    It 'routes list to Resolve-ServiceName and Format-StatusTable' {
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Get-ServiceStatus { return @{ status = 'active'; running = $true; pid = 12345 } }
      Mock Format-StatusTable { return 'formatted' }

      Invoke-Dispatch -Action list

      Should -Invoke Resolve-ServiceName -Exactly 1
      Should -Invoke Format-StatusTable -Exactly 1
    }

    It 'routes status to Resolve-ServiceName and Format-StatusTable' {
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Get-ServiceStatus { return @{ status = 'active'; running = $true; pid = 12345 } }
      Mock Format-StatusTable { return 'formatted' }

      Invoke-Dispatch -Action status

      Should -Invoke Resolve-ServiceName -Exactly 1
      Should -Invoke Format-StatusTable -Exactly 1
    }

    It 'routes start to Invoke-ServiceAction' {
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Invoke-ServiceAction { return $true }

      Invoke-Dispatch -Action start -ServiceName @('ollama')

      Should -Invoke Invoke-ServiceAction -Exactly 1 -ParameterFilter { $Action -eq 'start' }
    }

    It 'routes stop to Invoke-ServiceAction' {
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Invoke-ServiceAction { return $true }

      Invoke-Dispatch -Action stop -ServiceName @('ollama')

      Should -Invoke Invoke-ServiceAction -Exactly 1 -ParameterFilter { $Action -eq 'stop' }
    }

    It 'routes restart to Invoke-ServiceAction' {
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Invoke-ServiceAction { return $true }

      Invoke-Dispatch -Action restart -ServiceName @('ollama')

      Should -Invoke Invoke-ServiceAction -Exactly 1 -ParameterFilter { $Action -eq 'restart' }
    }

    It 'routes enable to Invoke-ServiceAction' {
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Invoke-ServiceAction { return $true }

      Invoke-Dispatch -Action enable -ServiceName @('ollama')

      Should -Invoke Invoke-ServiceAction -Exactly 1 -ParameterFilter { $Action -eq 'enable' }
    }

    It 'routes disable to Invoke-ServiceAction' {
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Invoke-ServiceAction { return $true }

      Invoke-Dispatch -Action disable -ServiceName @('ollama')

      Should -Invoke Invoke-ServiceAction -Exactly 1 -ParameterFilter { $Action -eq 'disable' }
    }

    It 'routes endpoint and outputs endpoint URL' {
      Mock Get-Content { return '{"ollama":{"network":{"default":{"host":"127.0.0.1","port":11434,"protocol":"http"}}}}' }
      Mock ConvertFrom-Json {
        return [PSCustomObject]@{
          ollama = [PSCustomObject]@{
            network = [PSCustomObject]@{
              default = [PSCustomObject]@{ host = '127.0.0.1'; port = 11434; protocol = 'http' }
            }
          }
        }
      }

      $output = Invoke-Dispatch -Action endpoint -ServiceName @('ollama', 'default')
      $output | Should -Be 'http://127.0.0.1:11434'
    }

    It 'routes logs with service name to Show-ServiceLog' {
      Mock Show-ServiceLog { }

      Invoke-Dispatch -Action logs -ServiceName @('ollama')

      Should -Invoke Show-ServiceLog -Exactly 1 -ParameterFilter { $ServiceKey -eq 'ollama' }
    }

    It 'routes logs without service name to Show-ServiceList' {
      Mock Get-HostService { return @('ollama') }
      Mock Get-CaptureMode { return 'all' }
      Mock Test-ServiceHasLog { return $true }
      Mock Show-ServiceList { }

      Invoke-Dispatch -Action logs

      Should -Invoke Show-ServiceList -Exactly 1
    }

    It 'routes log-paths to Get-ServiceLogFile' {
      Mock Get-ServiceLogFile { return @() }

      Invoke-Dispatch -Action log-paths -ServiceName @('ollama')

      Should -Invoke Get-ServiceLogFile -Exactly 1 -ParameterFilter { $ServiceKey -eq 'ollama' }
    }

    It 'routes log-config to Show-LogConfig' {
      Mock Show-LogConfig { }

      Invoke-Dispatch -Action log-config -ServiceName @('ollama')

      Should -Invoke Show-LogConfig -Exactly 1 -ParameterFilter { $ServiceKey -eq 'ollama' -and -not $JsonOut }
    }
  }

  Context 'error handling' {
    It 'endpoint with no ServiceName throws' {
      { Invoke-Dispatch -Action endpoint } | Should -Throw 'missing service name for endpoint'
    }

    It "start with no ServiceName throws" {
      { Invoke-Dispatch -Action start } | Should -Throw "missing service name for 'start'"
    }

    It "stop with no ServiceName throws" {
      { Invoke-Dispatch -Action stop } | Should -Throw "missing service name for 'stop'"
    }

    It "restart with no ServiceName throws" {
      { Invoke-Dispatch -Action restart } | Should -Throw "missing service name for 'restart'"
    }

    It "enable with no ServiceName throws" {
      { Invoke-Dispatch -Action enable } | Should -Throw "missing service name for 'enable'"
    }

    It "disable with no ServiceName throws" {
      { Invoke-Dispatch -Action disable } | Should -Throw "missing service name for 'disable'"
    }

    It 'logs with unknown service writes error' {
      Mock Write-Error { throw "Write-Error: $Message" }

      { Invoke-Dispatch -Action logs -ServiceName @('nonexistent') } | Should -Throw 'Write-Error: svc: error: logs: nonexistent — service not found in registry*'
    }

    It 'log-paths with unknown service writes error' {
      Mock Write-Error { throw "Write-Error: $Message" }

      { Invoke-Dispatch -Action log-paths -ServiceName @('nonexistent') } | Should -Throw 'Write-Error: svc: error: log-paths: nonexistent — service not found in registry*'
    }

    It 'log-config with unknown service writes error' {
      Mock Write-Error { throw "Write-Error: $Message" }

      { Invoke-Dispatch -Action log-config -ServiceName @('nonexistent') } | Should -Throw 'Write-Error: svc: error: log-config: nonexistent — service not found in registry*'
    }
  }

  Context 'JSON routing' {
    It 'list with Json outputs JSON through Format-StatusTable' {
      $Script:Json = $true
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Get-ServiceStatus { return @{ status = 'active'; running = $true; pid = 12345; displayName = 'Ollama' } }

      $output = Invoke-Dispatch -Action list

      $output | Should -Match '"version":1'
    }

    It 'log-config with Json passes -JsonOut to Show-LogConfig' {
      $Script:Json = $true
      Mock Show-LogConfig { }

      Invoke-Dispatch -Action log-config -ServiceName @('ollama')

      Should -Invoke Show-LogConfig -Exactly 1 -ParameterFilter { $ServiceKey -eq 'ollama' -and $JsonOut }
    }
  }

  Context 'instance resolution' {
    It 'acts on one instance when given its printed id' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (work)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work' -Class 'live' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work' })
      }
      Mock Invoke-ServiceAction { return $true }

      Invoke-Dispatch -Action restart -ServiceName @('\NucleusCloudMount\NucleusCloudMount-work')

      Should -Invoke Invoke-ServiceAction -Exactly 1 -ParameterFilter { $Action -eq 'restart' -and $HostEntry.taskPath -eq '\NucleusCloudMount\NucleusCloudMount-work' }
    }

    It 'acts once per live instance when given the registry key' {
      Mock Resolve-ServiceName {
        return @(
          New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (a)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-a' -Class 'live' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-a' }
          New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (b)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-b' -Class 'live' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-b' }
        )
      }
      Mock Invoke-ServiceAction { return $true }

      Invoke-Dispatch -Action stop -ServiceName @('cloud-drive')

      Should -Invoke Invoke-ServiceAction -Exactly 2 -ParameterFilter { $Action -eq 'stop' }
    }

    It 'fails an action on a prefix-match key with no live instances' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts' -InstanceId 'cloud-drive' -Class 'pseudo' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount'; prefixMatch = $true; service = 'NucleusCloudMount-' })
      }
      Mock Invoke-ServiceAction { return $true }
      Mock Write-Error { throw "Write-Error: $Message" }

      { Invoke-Dispatch -Action restart -ServiceName @('cloud-drive') } | Should -Throw 'Write-Error: svc: error: cloud-drive — no instances found*'
      Should -Invoke Invoke-ServiceAction -Exactly 0
    }

    It 'warns and keeps going when the name is unknown' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'ERROR:cloud-driv' -DisplayName 'cloud-driv' -InstanceId 'cloud-driv' -Class 'error' -HostEntry @{ error = 'service not found in registry' })
      }
      Mock Write-NucleusWarning { }
      Mock Write-Error { throw "Write-Error: $Message" }

      { Invoke-Dispatch -Action start -ServiceName @('cloud-driv') } | Should -Throw 'Write-Error: svc: error: cloud-driv*'
      Should -Invoke Write-NucleusWarning -Exactly 0
    }

    It 'omits unknown targets from list JSON' {
      $Script:Json = $true
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'ERROR:cloud-driv' -DisplayName 'cloud-driv' -InstanceId 'cloud-driv' -Class 'error' -HostEntry @{ error = 'service not found in registry' })
      }

      $output = Invoke-Dispatch -Action list -ServiceName @('cloud-driv')

      $output | Should -Not -Match 'cloud-driv'
      $output | Should -Not -Match 'unknown'
    }

    It 'fails verify on an unknown service' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'ERROR:cloud-driv' -DisplayName 'cloud-driv' -InstanceId 'cloud-driv' -Class 'error' -HostEntry @{ error = 'service not found in registry' })
      }

      { Invoke-Dispatch -Action verify -ServiceName @('cloud-driv') } | Should -Throw
    }

    It 'does not fail verify when a prefix-match key has no instances' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts' -InstanceId 'cloud-drive' -Class 'pseudo' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount'; prefixMatch = $true; service = 'NucleusCloudMount-' })
      }
      Mock Write-NucleusWarning { }

      Invoke-Dispatch -Action verify -ServiceName @('cloud-drive')

      Should -Invoke Write-NucleusWarning -Exactly 1 -ParameterFilter { $Message -match 'no instances found' }
    }
  }

  Context 'user-autostart verify' {
    It 'passes verify for an enabled HKCU Run carrier without claiming a running daemon' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'hermes-agent' -DisplayName 'Hermes Agent' -InstanceId 'hermes-agent' -Class 'live' -HostEntry @{ type = 'windows-user-autostart'; service = 'nucleus-hermes-gateway' })
      }
      Mock Get-UserAutostartCommand { return 'hermes --profile gateway gateway run --replace' }
      Mock Write-NucleusInfo { }
      Mock Write-NucleusWarning { }

      { Invoke-Dispatch -Action verify -ServiceName @('hermes-agent') } | Should -Not -Throw

      Should -Invoke Write-NucleusInfo -Exactly 1 -ParameterFilter { $Message -match 'verify hermes-agent — user-autostart' }
      Should -Invoke Write-NucleusInfo -Exactly 0 -ParameterFilter { $Message -match 'verify hermes-agent — active' }
      Should -Invoke Write-NucleusWarning -Exactly 0
      Should -Invoke Write-NucleusInfo -Exactly 1 -ParameterFilter { $Message -match '^verify summary: 0 changed, 1 unchanged$' }
    }

    It 'counts a skipped system row as changed in the verify summary' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'ollama' -DisplayName 'Ollama' -InstanceId 'ollama' -Class 'live' -HostEntry @{ type = 'windows-native'; service = 'ollama'; scope = 'system' })
      }
      Mock Write-NucleusInfo { }
      Mock Write-NucleusWarning { }

      try {
        $Script:SkipSystemScope = $true
        { Invoke-Dispatch -Action verify -ServiceName @('ollama') } | Should -Throw
      } finally {
        $Script:SkipSystemScope = $false
      }

      Should -Invoke Write-NucleusWarning -Exactly 1 -ParameterFilter { $Message -match 'system-scope operation skipped' }
      Should -Invoke Write-NucleusInfo -Exactly 1 -ParameterFilter { $Message -match '^verify summary: 1 changed, 0 unchanged$' }
      Should -Invoke Write-NucleusInfo -Exactly 0 -ParameterFilter { $Message -match '^all services active$' }
    }
  }

  Context 'configured rows' {
    It 'fails when the name is an id that is declared but not loaded' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (work)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work' -Class 'configured' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work'; configured = $true })
      }
      Mock Invoke-ServiceAction { return $true }
      Mock Write-Error { throw "Write-Error: $Message" }

      { Invoke-Dispatch -Action restart -ServiceName @('\NucleusCloudMount\NucleusCloudMount-work') } |
        Should -Throw 'Write-Error: svc: error: \NucleusCloudMount\NucleusCloudMount-work — configured but not loaded*'
      Should -Invoke Invoke-ServiceAction -Exactly 0
    }

    It 'warns instead of failing when the registry key covers a declared but unloaded instance' {
      Mock Resolve-ServiceName {
        return @(
          New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (a)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-a' -Class 'live' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-a' }
          New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (work)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work' -Class 'configured' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work'; configured = $true }
        )
      }
      Mock Invoke-ServiceAction { return $true }
      Mock Write-NucleusWarning { }

      Invoke-Dispatch -Action restart -ServiceName @('cloud-drive')

      Should -Invoke Invoke-ServiceAction -Exactly 1 -ParameterFilter { $HostEntry.taskPath -eq '\NucleusCloudMount\NucleusCloudMount-a' }
      Should -Invoke Write-NucleusWarning -Exactly 1 -ParameterFilter { $Message -match 'configured but not loaded' }
    }

    It 'fails verify while a declared instance is not loaded' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (work)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work' -Class 'configured' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work'; configured = $true })
      }
      Mock Write-NucleusWarning { }

      { Invoke-Dispatch -Action verify -ServiceName @('cloud-drive') } | Should -Throw
      Should -Invoke Write-NucleusWarning -Exactly 1 -ParameterFilter { $Message -match 'configured but not loaded' }
    }

    It 'hints that no logs exist because the instance is not loaded' {
      Mock Resolve-ServiceName {
        return @(New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (work)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work' -Class 'configured' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work'; configured = $true })
      }
      Mock Show-ServiceLog { }

      Invoke-Dispatch -Action logs -ServiceName @('\NucleusCloudMount\NucleusCloudMount-work')

      Should -Invoke Show-ServiceLog -Exactly 1 -ParameterFilter { $Configured -eq $true }
    }
  }

  Context 'log dispatch with instance ids' {
    It 'passes the instance id to the log reader' {
      Mock Resolve-ServiceName {
        return @(
          New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (work)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work' -Class 'live' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work' }
        )
      }
      Mock Show-ServiceLog { }

      Invoke-Dispatch -Action logs -ServiceName @('\NucleusCloudMount\NucleusCloudMount-work')

      Should -Invoke Show-ServiceLog -Exactly 1 -ParameterFilter {
        $ServiceKey -eq 'cloud-drive' -and $InstanceId -eq '\NucleusCloudMount\NucleusCloudMount-work'
      }
    }

    It 'reads the per-instance directories for log-paths' {
      Mock Get-ServiceLogFile { return @() }
      Mock Resolve-ServiceName {
        return @(
          New-TestRow -RegistryKey 'cloud-drive' -DisplayName 'Cloud Drive Mounts (work)' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work' -Class 'live' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work' }
        )
      }

      $output = Invoke-Dispatch -Action log-paths -ServiceName @('\NucleusCloudMount\NucleusCloudMount-work')

      ($output -join "`n") | Should -BeNullOrEmpty
      Should -Invoke Get-ServiceLogFile -Exactly 1 -ParameterFilter {
        $ServiceKey -eq 'cloud-drive' -and $InstanceId -eq '\NucleusCloudMount\NucleusCloudMount-work'
      }
    }

    It 'lists each instance in the no-argument listing' {
      Mock Get-NucleusPrefixInstanceList { return @('\NucleusCloudMount\NucleusCloudMount-work') }

      $output = @(Invoke-Dispatch -Action logs)

      ($output -join "`n") | Should -Match 'NucleusCloudMount-work'
    }
  }

  Context 'remedy switches' {
    BeforeEach {
      $Script:ActionCalls = @()
      Mock Resolve-ServiceName { return @(New-LiveRow -Key 'ollama') }
      Mock Invoke-ServiceAction { $Script:ActionCalls += $Action; return $true }
    }

    It 'runs the enable before the start when -Enable is given' {
      Mock Get-ServiceActionWarning { return $null }

      Invoke-Dispatch -Action start -ServiceName @('ollama') -Enable

      ($Script:ActionCalls -join ',') | Should -Be 'enable,start'
    }

    It 'runs the disable after the stop when -Disable is given' {
      Mock Get-ServiceActionWarning { return $null }

      Invoke-Dispatch -Action stop -ServiceName @('ollama') -Disable

      ($Script:ActionCalls -join ',') | Should -Be 'stop,disable'
    }

    It 'skips the warning for the stop it disables' {
      Mock Get-ServiceActionWarning { return 'a message' }

      Invoke-Dispatch -Action stop -ServiceName @('ollama') -Disable

      Should -Invoke Get-ServiceActionWarning -Exactly 0
    }

    It 'warns through the dispatch for a stop without -Disable' {
      Mock Get-ServiceActionWarning { return 'a message' }
      Mock Write-NucleusWarning { }

      Invoke-Dispatch -Action stop -ServiceName @('ollama')

      Should -Invoke Write-NucleusWarning -Exactly 1 -ParameterFilter { $Message -match 'a message' }
    }

    It 'warns through the dispatch for a start' {
      Mock Get-ServiceActionWarning { return $null }

      Invoke-Dispatch -Action start -ServiceName @('ollama')

      Should -Invoke Get-ServiceActionWarning -Exactly 1 -ParameterFilter { $Action -eq 'start' }
    }

    It 'skips the start when the enable it asked for fails' {
      Mock Invoke-ServiceAction { $Script:ActionCalls += $Action; return ($Action -ne 'enable') }
      Mock Get-ServiceActionWarning { return $null }
      Mock Write-NucleusError { }
      Mock Write-NucleusWarning { }

      { Invoke-Dispatch -Action start -ServiceName @('ollama') -Enable } | Should -Throw

      ($Script:ActionCalls -join ',') | Should -Be 'enable'
    }
  }
}
# ---------------------------------------------------------------------------
# Invoke-ServiceAction
# ---------------------------------------------------------------------------

Describe 'Invoke-ServiceAction' {
  Context 'native type' {
    It 'starts a service and returns $true' {
      Mock Start-Service { }

      $result = Invoke-ServiceAction -Action 'start' -HostEntry @{ type = 'windows-native'; service = 'ollama' }
      $result | Should -Be $true
      Should -Invoke Start-Service -Exactly 1
    }

    It 'stops a service and returns $true' {
      Mock Stop-Service { }

      $result = Invoke-ServiceAction -Action 'stop' -HostEntry @{ type = 'windows-native'; service = 'ollama' }
      $result | Should -Be $true
      Should -Invoke Stop-Service -Exactly 1
    }

    It 'restarts a service and returns $true' {
      Mock Restart-Service { }

      $result = Invoke-ServiceAction -Action 'restart' -HostEntry @{ type = 'windows-native'; service = 'ollama' }
      $result | Should -Be $true
      Should -Invoke Restart-Service -Exactly 1
    }

    It 'enables a service and returns $true' {
      Mock Set-Service { }

      $result = Invoke-ServiceAction -Action 'enable' -HostEntry @{ type = 'windows-native'; service = 'ollama' }
      $result | Should -Be $true
      Should -Invoke Set-Service -Exactly 1 -ParameterFilter { $StartupType -eq 'Automatic' }
    }

    It 'disables a service and returns $true' {
      Mock Set-Service { }

      $result = Invoke-ServiceAction -Action 'disable' -HostEntry @{ type = 'windows-native'; service = 'ollama' }
      $result | Should -Be $true
      Should -Invoke Set-Service -Exactly 1 -ParameterFilter { $StartupType -eq 'Disabled' }
    }

    It 'returns status via Get-ServiceStatus' {
      Mock Get-Service {
        return [PSCustomObject]@{ Status = 'Running'; StartType = 'Automatic' }
      }
      Mock Get-CimInstance {
        return [PSCustomObject]@{ ProcessId = 12345 }
      }

      $result = Invoke-ServiceAction -Action 'status' -HostEntry @{ type = 'windows-native'; service = 'ollama' }
      $result.status | Should -Be 'active'
    }
  }

  Context 'schtask type' {
    It 'starts a scheduled task and returns $true' {
      Mock Start-ScheduledTask { }

      $result = Invoke-ServiceAction -Action 'start' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $result | Should -Be $true
      Should -Invoke Start-ScheduledTask -Exactly 1
    }

    It 'stops a scheduled task and returns $true' {
      Mock Stop-ScheduledTask { }

      $result = Invoke-ServiceAction -Action 'stop' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $result | Should -Be $true
      Should -Invoke Stop-ScheduledTask -Exactly 1
    }

    It 'restarts a scheduled task (stop then start) and returns $true' {
      Mock Stop-ScheduledTask { }
      Mock Start-ScheduledTask { }

      $result = Invoke-ServiceAction -Action 'restart' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $result | Should -Be $true
      Should -Invoke Stop-ScheduledTask -Exactly 1
      Should -Invoke Start-ScheduledTask -Exactly 1
    }

    It 'enables a scheduled task and returns $true' {
      Mock Enable-ScheduledTask { }

      $result = Invoke-ServiceAction -Action 'enable' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $result | Should -Be $true
      Should -Invoke Enable-ScheduledTask -Exactly 1
    }

    It 'disables a scheduled task and returns $true' {
      Mock Disable-ScheduledTask { }

      $result = Invoke-ServiceAction -Action 'disable' -HostEntry @{ type = 'windows-schtask'; taskPath = '\NucleusCamillaDSP' }
      $result | Should -Be $true
      Should -Invoke Disable-ScheduledTask -Exactly 1
    }
  }

  Context 'unsupported type' {
    It 'throws for unsupported type' {
      { Invoke-ServiceAction -Action 'start' -HostEntry @{ type = 'unknown' } } | Should -Throw
    }
  }
}

# ---------------------------------------------------------------------------
# Log helper functions
# ---------------------------------------------------------------------------

Describe 'Get-HostService' {
  It 'returns sorted service names' {
    $result = Get-HostService
    $result.Count | Should -Be 4
    $result[0] | Should -Be 'camilladsp'
    $result[-1] | Should -Be 'sshd'
  }
}

Describe 'Get-CaptureMode' {
  It 'falls back to platform-specific when top-level not set' {
    $result = Get-CaptureMode -ServiceKey 'cloud-drive'
    $result | Should -Be 'stderr'
  }

  It 'returns all for service with no logging config' {
    $result = Get-CaptureMode -ServiceKey 'sshd'
    $result | Should -Be 'all'
  }
}

Describe 'Get-EventLogConfig' {
  It 'returns null for services without eventLog config' {
    $result = Get-EventLogConfig -ServiceKey 'ollama'
    $result | Should -BeNullOrEmpty
  }
}

Describe 'Test-ServiceHasLog' {
  BeforeEach {
    # Ensure Get-WinEvent returns nothing by default
    Mock Get-WinEvent { return @() }
  }

  It 'returns false for service with capture none' {
    Mock Get-CaptureMode { return 'none' } -ParameterFilter { $ServiceKey -eq 'sshd' }
    $result = Test-ServiceHasLog -ServiceKey 'sshd'
    $result | Should -Be $false
  }

  It 'returns false when no log files and no event log' {
    $result = Test-ServiceHasLog -ServiceKey 'ollama'
    $result | Should -Be $false
  }
}

Describe 'Show-ServiceList' {
  It 'outputs formatted lines without errors' {
    $output = Show-ServiceList
    $output | Should -Not -BeNullOrEmpty
    $output.Count | Should -Be 4
  }
}

Describe 'Show-LogConfig' {
  It 'outputs human-readable config' {
    $output = Show-LogConfig -ServiceKey 'ollama'
    $output | Should -Not -BeNullOrEmpty
    ($output -join "`n") | Should -Match 'ollama'
  }

  It 'outputs JSON with -JsonOut' {
    $output = Show-LogConfig -ServiceKey 'ollama' -JsonOut
    $output | Should -Not -BeNullOrEmpty
    $output | Should -Match '"ollama"'
  }
}

Describe 'Test-ServiceIsSystemScope' {
  It 'returns true for a system-scope entry' {
    $entry = @{ hostEntry = @{ scope = 'system' } }
    Test-ServiceIsSystemScope -ResolvedEntry $entry | Should -Be $true
  }

  It 'returns false for a user-scope entry' {
    $entry = @{ hostEntry = @{ scope = 'user' } }
    Test-ServiceIsSystemScope -ResolvedEntry $entry | Should -Be $false
  }

  It 'returns false when scope is absent' {
    $entry = @{ hostEntry = @{} }
    Test-ServiceIsSystemScope -ResolvedEntry $entry | Should -Be $false
  }
}

Describe 'Get-ServiceLogDirList with instances' {
  It 'expands the instance directory for a concrete instance' {
    $dirs = @(Get-ServiceLogDirList -ServiceKey 'cloud-drive' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work')
    $dirs | Should -Contain (Join-Path 'TestDrive:\nucleus\logs' 'cloud-drive-mount-work')
  }

  It 'expands every live instance when no instance id is given' {
    Mock Get-NucleusPrefixInstanceList {
      return @('\NucleusCloudMount\NucleusCloudMount-a', '\NucleusCloudMount\NucleusCloudMount-b')
    }

    $dirs = @(Get-ServiceLogDirList -ServiceKey 'cloud-drive')

    $dirs | Should -Contain (Join-Path 'TestDrive:\nucleus\logs' 'cloud-drive-mount-a')
    $dirs | Should -Contain (Join-Path 'TestDrive:\nucleus\logs' 'cloud-drive-mount-b')
  }

  It 'leaves a service without instanceDirs unchanged' {
    $dirs = @(Get-ServiceLogDirList -ServiceKey 'ollama' -InstanceId 'ignored')
    $dirs.Count | Should -Be 0
  }

  It 'reads an instance log file that the whole-service query would miss' {
    $instanceDir = Join-Path 'TestDrive:\nucleus\logs' 'cloud-drive-mount-work'
    New-Item -Path $instanceDir -ItemType Directory -Force > $null
    New-Item -Path (Join-Path $instanceDir 'stdout.log') -ItemType File -Force > $null

    @(Get-ServiceLogFile -ServiceKey 'cloud-drive' -InstanceId '\NucleusCloudMount\NucleusCloudMount-work').Count | Should -Be 1
    @(Get-ServiceLogFile -ServiceKey 'cloud-drive').Count | Should -Be 0
  }
}
# ---------------------------------------------------------------------------
# Unblock action and --Unblock flag (Task 5 coverage; unverified on this host)
# ---------------------------------------------------------------------------

Describe 'svc unblock CLI surface' {
  It 'includes unblock in ValidActions' {
    $assignment = $ast.Find({
      $args[0] -is [System.Management.Automation.Language.AssignmentStatementAst] -and
      $args[0].Left -is [System.Management.Automation.Language.VariableExpressionAst] -and
      $args[0].Left.VariablePath.UserPath -eq 'ValidActions'
    }, $true)
    $assignment | Should -Not -BeNullOrEmpty
    $values = @(
      $assignment.Right.FindAll({
        $args[0] -is [System.Management.Automation.Language.StringConstantExpressionAst]
      }, $true) | ForEach-Object { $_.Value }
    )
    $values | Should -Contain 'unblock'
  }

  It 'declares the Unblock switch parameter' {
    $paramAst = $ast.Find({
      $args[0] -is [System.Management.Automation.Language.ParameterAst] -and
      $args[0].Name.VariablePath.UserPath -eq 'Unblock'
    }, $true)
    $paramAst | Should -Not -BeNullOrEmpty
    ($paramAst.Attributes.TypeName.Name -contains 'switch') | Should -Be $true
  }

  It 'rejects -Unblock outside start and restart' {
    # Top-level validation in svc.ps1 rejects -Unblock for actions other than
    # start/restart before any elevation or service-manager call.
    $svcPs1Content | Should -Match '\$Unblock -and \$Action -notin @\(''start'', ''restart''\)'
    $svcPs1Content | Should -Match 'Write-NucleusError "-Unblock is only valid with start and restart"'
  }
}

Describe 'svc unblock action dispatch' {
  BeforeEach {
    Mock Clear-HealthRecord { }
    Mock Write-NucleusError { param([string]$Message) $null = $Message }
    Mock Write-NucleusWarning { param([string]$Message) $null = $Message }
    Mock Write-NucleusInfo { param([string]$CommandName, [string]$Message) $null = $CommandName, $Message }
    Mock Invoke-ServiceAction { return $true }
    $Script:Json = $false
    $Script:SkipSystemScope = $false
    $Script:Enable = $false
    $Script:Disable = $false
    $Script:Unblock = $false
  }

  # Extract the service-action switch arm (start/stop/restart/enable/disable/unblock)
  # so ordering and configured-target behavior can be exercised in isolation.
  # AST extraction follows the file's existing style.
  BeforeAll {
    $actionArm = $ast.FindAll({
      $args[0] -is [System.Management.Automation.Language.SwitchStatementAst] -and
      $args[0].Condition.Extent.Text -eq '$Action'
    }, $true) | ForEach-Object {
      $_.Clauses | Where-Object {
        $_.Item1.Extent.Text -match "'unblock'"
      }
    } | Select-Object -First 1
    if ($null -eq $actionArm) {
      throw 'could not locate the service-action switch arm containing unblock'
    }
    $body = $actionArm.Item2.Extent.Text.Trim()
    $Script:UnblockActionArm = $body.Substring(1, $body.Length - 2)
  }

  It 'clears and reports a configured but not loaded target for unblock action' {
    $Action = 'unblock'
    $ServiceName = @('cloud-drive\NucleusCloudMount-work')
    $resolved = @([pscustomobject]@{
      class       = 'configured'
      instanceId  = 'cloud-drive\NucleusCloudMount-work'
      registryKey = 'cloud-drive'
      displayName = 'Cloud Drive Mounts'
      hostEntry   = @{ type = 'windows-schtask'; taskPath = '\NucleusCloudMount\NucleusCloudMount-work'; configured = $true }
    })
    $null = $Action, $ServiceName, $resolved
    $overallExit = 0
    Mock Resolve-ServiceName { return @($resolved) }

    $output = & ([scriptblock]::Create($Script:UnblockActionArm))

    ($output -join "`n") | Should -Match 'unblocked cloud-drive\\NucleusCloudMount-work'
    $overallExit | Should -Be 0
    Should -Invoke Clear-HealthRecord -Exactly 1 -ParameterFilter { $Instance -eq 'cloud-drive\NucleusCloudMount-work' }
    Should -Invoke Invoke-ServiceAction -Exactly 0
    Should -Invoke Write-NucleusError -Exactly 0
  }

  It 'clears blocked state before start when -Unblock is set' {
    $Action = 'start'
    $ServiceName = @('ollama')
    $Unblock = $true
    $Enable = $false
    $Disable = $false
    $resolved = @([pscustomobject]@{
      class       = 'live'
      instanceId  = 'ollama'
      registryKey = 'ollama'
      displayName = 'Ollama'
      hostEntry   = @{ type = 'windows-native'; service = 'ollama' }
    })
    $null = $ServiceName, $Unblock, $Enable, $Disable, $resolved
    $overallExit = 0
    $Script:callOrder = [System.Collections.Generic.List[string]]::new()
    Mock Clear-HealthRecord {
      param([string]$Instance)
      $Script:callOrder.Add("clear:$Instance")
    }
    Mock Invoke-ServiceAction {
      param([string]$Action, [hashtable]$HostEntry)
      $null = $HostEntry
      $Script:callOrder.Add("action:$Action")
      return $true
    }
    Mock Get-ServiceActionWarning { return $null }

    $null = & ([scriptblock]::Create($Script:UnblockActionArm))

    $overallExit | Should -Be 0
    $Script:callOrder.Count | Should -Be 2
    $Script:callOrder[0] | Should -Be 'clear:ollama'
    $Script:callOrder[1] | Should -Be 'action:start'
  }

  It 'clears blocked state before restart when -Unblock is set' {
    $Action = 'restart'
    $ServiceName = @('ollama')
    $Unblock = $true
    $Enable = $false
    $Disable = $false
    $resolved = @([pscustomobject]@{
      class       = 'live'
      instanceId  = 'ollama'
      registryKey = 'ollama'
      displayName = 'Ollama'
      hostEntry   = @{ type = 'windows-native'; service = 'ollama' }
    })
    $null = $ServiceName, $Unblock, $Enable, $Disable, $resolved
    $overallExit = 0
    $Script:callOrder = [System.Collections.Generic.List[string]]::new()
    Mock Clear-HealthRecord {
      param([string]$Instance)
      $Script:callOrder.Add("clear:$Instance")
    }
    Mock Invoke-ServiceAction {
      param([string]$Action, [hashtable]$HostEntry)
      $null = $HostEntry
      $Script:callOrder.Add("action:$Action")
      return $true
    }

    $null = & ([scriptblock]::Create($Script:UnblockActionArm))

    $overallExit | Should -Be 0
    $Script:callOrder.Count | Should -Be 2
    $Script:callOrder[0] | Should -Be 'clear:ollama'
    $Script:callOrder[1] | Should -Be 'action:restart'
  }
}
