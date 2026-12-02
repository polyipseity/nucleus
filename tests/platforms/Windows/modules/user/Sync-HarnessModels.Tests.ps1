<#
.SYNOPSIS
    Pester coverage for the Windows harness model provisioning module.
.DESCRIPTION
    Drives Sync-HarnessModel against a fixture registry, home directory, and a
    Python stub. The assertions cover harness selection, host-split path
    selection, config directory creation, hard errors, and merge failure propagation.
.NOTES
    Environment variables: a temporary Python stub log, exit code, and the original argument log are set at script scope and restored afterward.
    Exit codes: 0 on success; 1 on failure
#>

Describe 'Sync-HarnessModel' {
    BeforeAll {
        $script:moduleRoot = Join-Path -Path $PSScriptRoot -ChildPath '..\..\..\..\..\src\platforms\Windows\modules'
        Import-Module (Join-Path -Path $script:moduleRoot -ChildPath 'Format-NucleusOutput.psm1') -Force
        . (Join-Path -Path $script:moduleRoot -ChildPath 'user\Sync-HarnessModels.ps1')

        $script:tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('nucleus-harness-models-' + [guid]::NewGuid().ToString('N'))
        $script:repoRoot = Join-Path -Path $script:tempRoot -ChildPath 'repo'
        $script:homeDir = Join-Path -Path $script:tempRoot -ChildPath 'home'
        $script:emptyHome = Join-Path -Path $script:tempRoot -ChildPath 'empty-home'
        $null = New-Item -ItemType Directory -Path (Join-Path -Path $script:repoRoot -ChildPath 'src\modules\configs') -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
        $null = New-Item -ItemType Directory -Path (Join-Path -Path $script:repoRoot -ChildPath 'src\scripts\agents') -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
        $null = New-Item -ItemType Directory -Path (Join-Path -Path $script:homeDir -ChildPath '.pi\agent') -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
        $null = New-Item -ItemType Directory -Path (Join-Path -Path $script:homeDir -ChildPath '.codex') -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
        $null = New-Item -ItemType Directory -Path (Join-Path -Path $script:homeDir -ChildPath 'AppData\Roaming\Code\User') -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
        $null = New-Item -ItemType Directory -Path $script:emptyHome -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup

        $registry = @{
            version    = 1
            harnesses = @(
                @{
                    harness = 'pi'
                    path    = '~/.pi/agent/models.json'
                    format  = 'json'
                    slot    = @{ kind = 'dotted-key'; path = 'providers.litellm' }
                    payload = 'src/users/default/pi/litellm-models.json'
                }
                @{
                    harness = 'vscode'
                    path    = @{
                        MacBook = '~/Library/Application Support/Code/User/chatLanguageModels.json'
                        NixOS   = '~/.config/Code/User/chatLanguageModels.json'
                        Windows = '~/AppData/Roaming/Code/User/chatLanguageModels.json'
                    }
                    format  = 'json'
                    slot    = @{ kind = 'named-array-item'; arrayPath = '$'; matchKey = 'name'; matchValue = 'LiteLLM' }
                    payload = 'src/users/default/vscode/litellm-entry.json'
                }
                @{
                    harness = 'copilot'
                    path    = '~/.copilot/providers.json'
                    format  = 'json'
                    slot    = @{ kind = 'dotted-key'; path = 'providers.litellm' }
                    payload = 'src/users/default/copilot/litellm-providers.json'
                }
                @{
                    harness = 'codex'
                    path    = '~/.codex/config.toml'
                    format  = 'toml'
                    slot    = @{
                        kind         = 'toml-provider-table'
                        topLevelKey  = 'model_provider'
                        table        = 'model_providers.litellm'
                    }
                    payload = 'src/users/default/codex/litellm-config.toml'
                }
            )
        }
        $script:registryPath = Join-Path -Path $script:repoRoot -ChildPath 'src\modules\configs\harness-models.json'
        $registry | ConvertTo-Json -Depth 8 | Set-Content -Path $script:registryPath
        $toolPath = Join-Path -Path $script:repoRoot -ChildPath 'src\scripts\agents\merge-harness-models.py'
        Set-Content -Path $toolPath -Value '# Python stub: the module only checks that the tool exists.'

        $script:pythonStub = Join-Path -Path $script:tempRoot -ChildPath 'python-stub.ps1'
        Set-Content -Path $script:pythonStub -Value @'
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
if ($env:HARNESS_PY_ARGS_LOG) {
  Add-Content -LiteralPath $env:HARNESS_PY_ARGS_LOG -Value ($Rest -join "`n")
}
if ($env:HARNESS_PY_EXIT) {
  exit [int]$env:HARNESS_PY_EXIT
}
'@
        $script:argsLog = Join-Path -Path $script:tempRoot -ChildPath 'python-args.log'
        Set-Content -Path $script:argsLog -Value ''
        $script:originalPyArgsLog = $env:HARNESS_PY_ARGS_LOG
        $env:HARNESS_PY_ARGS_LOG = $script:argsLog
        $script:originalPyExit = $env:HARNESS_PY_EXIT
    }

    AfterAll {
        $env:HARNESS_PY_EXIT = $script:originalPyExit
        $env:HARNESS_PY_ARGS_LOG = $script:originalPyArgsLog
        if ($script:tempRoot -and (Test-Path -LiteralPath $script:tempRoot)) {
            # check-suppress:suppression_doc: cleanup in test teardown -- failure is acceptable
            Remove-Item -LiteralPath $script:tempRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    It 'merges every registered harness and only the current host path' {
        Set-Content -Path $script:argsLog -Value ''
        @(Sync-HarnessModel -Enabled:$true -RepoRoot $script:repoRoot -PythonExe $script:pythonStub -HostName 'Windows' -HomeDirectory $script:homeDir) > $null

        $argsText = Get-Content -LiteralPath $script:argsLog -Raw
        $argsText | Should -Match -- '--harness\s+pi'
        $argsText | Should -Match -- '--harness\s+vscode'
        $argsText | Should -Match -- '--harness\s+codex'
        $argsText | Should -Match -- '--harness\s+copilot'
        $argsText | Should -Match -- '--host\s+Windows'
        $argsText | Should -Match -- "--home\s+$([regex]::Escape($script:homeDir))"
        $argsText | Should -Match -- "--registry\s+$([regex]::Escape($script:registryPath))"
        (Test-Path -LiteralPath (Join-Path -Path $script:homeDir -ChildPath '.copilot')) | Should -BeTrue
        (Test-Path -LiteralPath (Join-Path -Path $script:homeDir -ChildPath 'Library')) | Should -BeFalse
        (Test-Path -LiteralPath (Join-Path -Path $script:homeDir -ChildPath '.config')) | Should -BeFalse
    }

    It 'creates config directories and merges every harness when none exist' {
        Set-Content -Path $script:argsLog -Value ''
        $lines = @(Sync-HarnessModel -Enabled:$true -RepoRoot $script:repoRoot -PythonExe $script:pythonStub -HostName 'Windows' -HomeDirectory $script:emptyHome)
        $argsText = Get-Content -LiteralPath $script:argsLog -Raw
        $argsText | Should -Match -- '--harness\s+pi'
        $argsText | Should -Match -- '--harness\s+vscode'
        $argsText | Should -Match -- '--harness\s+copilot'
        $argsText | Should -Match -- '--harness\s+codex'
        ($lines -join "`n") | Should -Not -Match 'no installed harness config directories'
        foreach ($relative in @('.pi\agent', '.copilot', '.codex', 'AppData\Roaming\Code\User')) {
            (Test-Path -LiteralPath (Join-Path -Path $script:emptyHome -ChildPath $relative) -PathType Container) | Should -BeTrue
        }
    }

    It 'fails hard when the registry is missing' {
        { Sync-HarnessModel -Enabled:$true -RepoRoot $script:tempRoot -PythonExe $script:pythonStub -HostName 'Windows' -HomeDirectory $script:homeDir } | Should -Throw
    }

    It 'fails hard when the Python interpreter is missing' {
        $missingPython = Join-Path -Path $script:tempRoot -ChildPath 'no-python.exe'
        { Sync-HarnessModel -Enabled:$true -RepoRoot $script:repoRoot -PythonExe $missingPython -HostName 'Windows' -HomeDirectory $script:homeDir } | Should -Throw
    }

    It 'propagates a non-zero merge exit code' {
        Set-Content -Path $script:argsLog -Value ''
        $env:HARNESS_PY_EXIT = '3'
        try {
            { Sync-HarnessModel -Enabled:$true -RepoRoot $script:repoRoot -PythonExe $script:pythonStub -HostName 'Windows' -HomeDirectory $script:homeDir } | Should -Throw
        }
        finally {
            $env:HARNESS_PY_EXIT = $script:originalPyExit
        }
    }

    It 'accepts an empty PythonExe and reaches the function body' {
        Set-Content -Path $script:argsLog -Value ''
        $lines = @(Sync-HarnessModel -Enabled:$false -RepoRoot $script:repoRoot -PythonExe '' -HostName 'Windows' -HomeDirectory $script:homeDir)
        ($lines -join "`n") | Should -Match 'disabled - skipping harness model provisioning'
        (Get-Content -LiteralPath $script:argsLog -Raw).Trim() | Should -BeNullOrEmpty
    }

    It 'resolves the managed interpreter when PythonExe is empty' {
        $managedLocalAppData = Join-Path -Path $script:tempRoot -ChildPath 'managed-user-root'
        $managedUserRoot = Join-Path -Path $managedLocalAppData -ChildPath 'nucleus'
        $managedPython = Get-NucleusHarnessPythonExe -UserRoot $managedUserRoot
        $null = New-Item -ItemType Directory -Path (Split-Path -Path $managedPython -Parent) -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
        $markerPath = Join-Path -Path $script:tempRoot -ChildPath 'managed-python.log'
        Set-Content -LiteralPath $markerPath -Value ''
        if ($IsWindows) {
            # WHY: a copied pwsh apphost needs the adjacent runtime files; copying
            # only pwsh.exe fails at startup with hostfxr 0x8000809A.
            Copy-Item -Path (Join-Path -Path $PSHOME -ChildPath '*') -Destination (Split-Path -Path $managedPython -Parent) -Recurse -Force
            Copy-Item -LiteralPath ([Environment]::ProcessPath) -Destination $managedPython -Force
            $fixtureTool = Join-Path -Path $script:repoRoot -ChildPath 'src\scripts\agents\merge-harness-models.py'
            Set-Content -LiteralPath $fixtureTool -Value @'
if ($env:NUCLEUS_TEST_MANAGED_PY_MARKER) {
  Add-Content -LiteralPath $env:NUCLEUS_TEST_MANAGED_PY_MARKER -Value 'managed-python'
}
exit 0
'@
        } else {
            $body = "#!/bin/sh`nprintf 'managed-python\n' >> `"`$NUCLEUS_TEST_MANAGED_PY_MARKER`"`nexit 0`n"
            $null = Set-Content -LiteralPath $managedPython -Value $body -NoNewline # check-suppress:suppression_doc: Set-Content returns nothing useful, discarded in test setup
            [System.IO.File]::SetUnixFileMode($managedPython, [System.IO.UnixFileMode]::UserRead -bor [System.IO.UnixFileMode]::UserWrite -bor [System.IO.UnixFileMode]::UserExecute)
        }
        $unusedArgsLog = Join-Path -Path $script:tempRoot -ChildPath 'fallback-python-args.log'
        $savedLocalAppData = $env:LOCALAPPDATA
        $savedMarker = $env:NUCLEUS_TEST_MANAGED_PY_MARKER
        $savedArgsLog = $env:HARNESS_PY_ARGS_LOG
        try {
            $env:LOCALAPPDATA = $managedLocalAppData
            $env:NUCLEUS_TEST_MANAGED_PY_MARKER = $markerPath
            $env:HARNESS_PY_ARGS_LOG = $unusedArgsLog
            $lines = @(Sync-HarnessModel -Enabled:$true -RepoRoot $script:repoRoot -PythonExe '' -HostName 'Windows' -HomeDirectory $script:homeDir)
        } finally {
            $env:LOCALAPPDATA = $savedLocalAppData
            $env:NUCLEUS_TEST_MANAGED_PY_MARKER = $savedMarker
            $env:HARNESS_PY_ARGS_LOG = $savedArgsLog
        }
        ($lines -join "`n") | Should -Match 'merged model slots for 4 harness'
        (Get-Content -LiteralPath $markerPath -Raw) | Should -Match 'managed-python'
        (Test-Path -LiteralPath $unusedArgsLog) | Should -BeFalse
    }

    It 'forwards MasterKeyFile to merge-harness-models' {
        Set-Content -Path $script:argsLog -Value ''
        $masterKeyFile = Join-Path -Path $script:tempRoot -ChildPath 'secrets\env_litellm_master_key'
        $null = New-Item -ItemType Directory -Path (Split-Path -Path $masterKeyFile -Parent) -Force # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded in test setup
        Set-Content -LiteralPath $masterKeyFile -Value 'test-litellm-master-key' -NoNewline
        @(Sync-HarnessModel -Enabled:$true -RepoRoot $script:repoRoot -PythonExe $script:pythonStub -HostName 'Windows' -HomeDirectory $script:homeDir -MasterKeyFile $masterKeyFile) > $null
        $argsText = Get-Content -LiteralPath $script:argsLog -Raw
        $argsText | Should -Match -- '--litellm-master-key-file'
        $argsText | Should -Match -- ([regex]::Escape($masterKeyFile))
    }

    It 'does nothing when disabled' {
        Set-Content -Path $script:argsLog -Value ''
        @(Sync-HarnessModel -Enabled:$false -RepoRoot $script:repoRoot -PythonExe $script:pythonStub -HostName 'Windows' -HomeDirectory $script:homeDir) > $null
        (Get-Content -LiteralPath $script:argsLog -Raw).Trim() | Should -BeNullOrEmpty
    }
}
