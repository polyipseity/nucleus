<#
.SYNOPSIS
  Normalizes a coding-harness lifecycle event into desktop and Hermes notifications.

.DESCRIPTION
  Windows twin of send-notification.sh: every provisioned harness (pi, opencode,
  Cursor, VS Code Copilot Chat) funnels its hook payload through one entry point
  so message formatting, channel selection, and failure handling have one
  definition.

  The `desktop` channel is reserved for the native OS notifier and never invokes
  Hermes; every other channel goes through `hermes send`, which reuses the
  credentials and channel configuration the Hermes gateway already owns. nucleus
  stores no bot tokens of its own and needs no gateway process for bot channels.

  Invoked as `nucleus-utils harness send-notification ...` via scripts/utils.{sh,ps1}.
  Hooks resolve nucleus-utils through PATH (POSIX nucleus app, Windows nucleus-*
  shim deployed by the nucleus-app-shim step). The sibling harness-bridge-common.ps1
  is dot-sourced for shared helpers so this script does not import repository
  modules by absolute path at runtime. Warning output keeps the F1 shape
  (`<cmd>: warning: <msg>`) on stderr.

.PARAMETER EventName
  Lifecycle event: needs-input, approval, or done; error remains for existing
  callers. Named EventName because PowerShell reserves `Event` as an automatic
  variable.

.PARAMETER Text
  Optional body. When omitted, stdin is read: raw text, or a hook JSON object
  from which .message/.prompt/.text/.tool_name is extracted.

.PARAMETER Json
  Print one typed result document instead of keeping stdout empty; Stop hooks
  read stdout as their own protocol document.

.EXAMPLE
  pwsh -NoProfile -File send-notification.ps1 pi done 'finished the refactor'

.EXAMPLE
  pwsh -NoProfile -File send-notification.ps1 pi done 'finished' -Json

.NOTES
  Exit codes: always 0. A notification is best-effort; it must never block or
  fail the harness that emitted it, and hook runners treat a non-zero exit as a
  denial in some harnesses.

  Config (~\.local\state\nucleus\config.json, `nucleus-config`):
    harness-notify.enable    boolean, default true
    harness-notify.channels  `desktop` and `hermes send` targets
    harness-notify.max-chars integer body cap, default 1200

  The -Json document is
  {version, harness, event, status, channels, delivered, failed, message} with
  status one of delivered, partial, dropped, disabled, or invalid.

    The other two gates belong to their own entry points and do not change what
    this script sends: harness-approval.sources (default ["prompt","hermes"],
    racing under 300/600 second bounds) answers tool calls, and
    harness-drive.enable (default true) decides whether a queued prompt is
    injected after a finished turn.
#>


[CmdletBinding()]
param(
  [Parameter(Position = 0)]
  [string]$Harness,

  [Parameter(Position = 1)]
  [string]$EventName,

  [Parameter(Position = 2)]
  [string]$Text,

  [switch]$Json
)

. (Join-Path $PSScriptRoot '..\..\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# WHY $PSScriptRoot: Windows deploys a copy of this script outside the repository,
# so the shared helpers are resolved beside the copy, never by a repo-relative path.
. (Join-Path -Path $PSScriptRoot -ChildPath '../harness-bridge-common.ps1')

# WHY script scope: the audit line is written from the delivery helper, which
# runs before the process ends, so the start time and the input fingerprint are
# collected here as the run produces them.
$script:auditStart = [datetime]::UtcNow
$script:auditDigest = ''
$script:jsonOutput = $Json
$script:notifyHarness = $Harness
$script:notifyEvent = $EventName
$script:notifyText = $Text
$script:notifyChannels = @()
$script:notifyDelivered = @()
$script:notifyFailed = @()

function Write-HarnessNotifyDocument {
  <#
  .SYNOPSIS
    Prints the one typed notification result document when -Json was requested.
  .PARAMETER Status
    Delivery outcome: delivered, partial, dropped, disabled, or invalid.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [AllowEmptyString()]
    [string]$Status
  )

  if (-not $script:jsonOutput) { return }
  $document = [ordered]@{
    version   = 1
    harness   = $script:notifyHarness
    event     = $script:notifyEvent
    status    = $Status
    channels  = @($script:notifyChannels)
    delivered = @($script:notifyDelivered)
    failed    = @($script:notifyFailed)
    message   = $script:notifyText
  }
  $document | ConvertTo-Json -Compress -Depth 4
}

function Send-HarnessDesktopNotification {
  <#
  .SYNOPSIS
    Sends one native desktop notification, never touching Hermes.
  .PARAMETER Title
    Notification title, built from the harness and event label.
  .PARAMETER Body
    Normalized notification body.
  #>
  [CmdletBinding()]
  [OutputType([bool])]
  param(
    [Parameter(Mandatory)]
    [string]$Title,

    [Parameter(Mandatory)]
    [AllowEmptyString()]
    [string]$Body
  )

  try {
    if ($IsWindows) {
      # WHY WinRT, not a module: the managed toolchain has no toast module and
      # adding one would pull in a NuGet dependency. The API is documented at
      # https://github.com/MicrosoftDocs/winrt-api/blob/docs/windows.ui.notifications/toastnotificationmanager_createtoastnotifier_163337301.md
      # (desktop apps need a Start shortcut with an AppUserModelID).
      $manager = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
      $xml = $manager::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
      $textNodes = $xml.GetElementsByTagName('text')
      $textNodes.Item(0).AppendChild($xml.CreateTextNode($Title)) > $null
      $textNodes.Item(1).AppendChild($xml.CreateTextNode($Body)) > $null
      $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
      $notifier = $manager::CreateToastNotifier()
      $notifier.Show($toast)
      return $true
    }
    if ($IsMacOS) {
      # check-suppress:suppression_doc: absence is the expected case on a host without osascript and is reported below
      $osascript = Get-Command -Name 'osascript' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($null -eq $osascript) {
        Write-HarnessBridgeWarning -CommandName 'send-notification' -Message 'osascript is not on PATH: desktop notification dropped'
        return $false
      }
      # WHY argv: harness text can contain quotes that would break AppleScript.
      # WHY capture: the JSON document must be the only stdout line, while the
      # notifier's own status text still reaches stderr.
      $desktopOutput = & $osascript.Source -e 'on run argv' -e 'display notification (item 2 of argv) with title (item 1 of argv)' -e 'end run' $Title $Body 2>&1
      if ($desktopOutput) { [Console]::Error.WriteLine([string]$desktopOutput) }
      if ($LASTEXITCODE -ne 0) { return $false }
      return $true
    }
    if ($IsLinux) {
      # check-suppress:suppression_doc: absence is the expected case on a host without notify-send and is reported below
      $notifySend = Get-Command -Name 'notify-send' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($null -eq $notifySend) {
        Write-HarnessBridgeWarning -CommandName 'send-notification' -Message 'notify-send is not on PATH: desktop notification dropped'
        return $false
      }
      $desktopOutput = & $notifySend.Source $Title $Body 2>&1
      if ($desktopOutput) { [Console]::Error.WriteLine([string]$desktopOutput) }
      if ($LASTEXITCODE -ne 0) { return $false }
      return $true
    }
    Write-HarnessBridgeWarning -CommandName 'send-notification' -Message "desktop notifications are unsupported on this platform"
    return $false
  }
  catch {
    Write-HarnessBridgeWarning -CommandName 'send-notification' -Message "desktop notification failed: $($_.Exception.Message)"
    return $false
  }
}

function Write-HarnessNotifyAudit {
  <#
  .SYNOPSIS
    Records one notification attempt in the shared audit log.
  .DESCRIPTION
    Best-effort: a notification is advisory, so a failed append warns and the
    delivery result stands.
  .PARAMETER HarnessName
    Harness the notification was about.
  .PARAMETER Summary
    One-line description of the attempt.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$HarnessName,

    [Parameter(Mandatory)]
    [AllowEmptyString()]
    [string]$Summary
  )

  try {
    Write-HarnessBridgeAuditEvent -Kind 'notify' -Harness $HarnessName -Summary $Summary `
      -Digest $script:auditDigest -StartTime $script:auditStart
  }
  catch {
    Write-HarnessBridgeWarning -CommandName 'send-notification' -Message "could not write the harness audit log: $($_.Exception.Message)"
  }
}

function Get-HarnessBridgeNotifyConfig {
  <#
  .SYNOPSIS
    Reads the harness-notify config section merged over the declared defaults.
  .PARAMETER ConfigPath
    Absolute path to the nucleus runtime config file.
  #>
  [CmdletBinding()]
  [OutputType([hashtable])]
  param(
    [Parameter(Mandatory)]
    [string]$ConfigPath
  )

  $config = @{
    enable      = $true
    channels    = @('telegram', 'ntfy', 'discord')
    'max-chars' = 1200
  }

  if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) { return $config }
  $raw = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8
  if ([string]::IsNullOrWhiteSpace($raw)) { return $config }

  # Malformed JSON throws: the caller treats that as "not notifying", matching the
  # POSIX twin.
  $parsed = ConvertFrom-Json -InputObject $raw -AsHashtable
  if ($parsed -isnot [hashtable] -or -not $parsed.ContainsKey('harness-notify')) { return $config }
  $section = $parsed['harness-notify']
  if ($section -isnot [hashtable]) { return $config }

  foreach ($key in $section.Keys) { $config[$key] = $section[$key] }
  return $config
}

function Send-HarnessNotification {
  <#
  .SYNOPSIS
    Fans one normalized lifecycle event out to every configured Hermes channel.
  .PARAMETER Harness
    Harness name used as the subject prefix.
  .PARAMETER Text
    Optional body; the event label is used when it is empty.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$Harness,

    [Parameter(Mandatory)]
    [ValidateSet('done', 'needs-input', 'approval', 'error')]
    [string]$EventName,

    [string]$Text,

    [Parameter(Mandatory)]
    [string]$ConfigPath
  )

  try {
    $config = Get-HarnessBridgeNotifyConfig -ConfigPath $ConfigPath
  }
  catch {
    Write-HarnessBridgeWarning -CommandName 'send-notification' -Message 'could not parse nucleus config: not notifying'
    Write-HarnessNotifyDocument -Status 'invalid'
    return
  }

  # WHY normalize here: a null config or a null/empty entry is not a target;
  # the emitted document and the delivery loop must name the same channels.
  $script:notifyChannels = @(
    @($config.channels) |
      ForEach-Object { [string]$_ } |
      Where-Object { -not [string]::IsNullOrEmpty($_) }
  )
  if (-not $config.enable) {
    Write-HarnessNotifyDocument -Status 'disabled'
    return
  }

  $label = switch ($EventName) {
    'done' { 'finished' }
    'needs-input' { 'needs input' }
    'approval' { 'approval needed' }
    default { 'error' }
  }

  if ([string]::IsNullOrWhiteSpace($Text)) { $Text = $label }
  $maxChars = [int]$config['max-chars']
  if ($maxChars -gt 0 -and $Text.Length -gt $maxChars) { $Text = $Text.Substring(0, $maxChars) }
  $script:notifyText = $Text

  # WHY: selecting the first match mirrors how a shell resolves a bare command;
  # more than one hermes on PATH otherwise yields a list, which cannot be invoked.
  $hermes = Get-Command -Name 'hermes' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1  # check-suppress:suppression_doc: absence is the expected case and is reported right below
  $subject = "[$Harness] $label"
  $desktopDone = $false
  $hermesNeeded = $false

  foreach ($target in $script:notifyChannels) {
    if ([string]::IsNullOrWhiteSpace($target)) { continue }
    if ($target -eq 'desktop') {
      if ($desktopDone) { continue }
      $desktopDone = $true
      if (Send-HarnessDesktopNotification -Title $subject -Body $Text) {
        $script:notifyDelivered += @('desktop')
      }
      else {
        $script:notifyFailed += @('desktop')
      }
      continue
    }
    if ($null -eq $hermes) {
      $script:notifyFailed += @($target)
      $hermesNeeded = $true
      continue
    }
    $Text | & $hermes.Source send --to $target --subject $subject --file - --quiet
    if ($LASTEXITCODE -ne 0) {
      $script:notifyFailed += @($target)
      Write-HarnessBridgeWarning -CommandName 'send-notification' -Message "delivery to '$target' failed"
    }
    else {
      $script:notifyDelivered += @($target)
    }
  }

  if ($hermesNeeded) {
    Write-HarnessBridgeWarning -CommandName 'send-notification' -Message 'hermes is not on PATH: notification dropped'
  }
  if ($script:notifyDelivered.Count -eq 0) {
    Write-HarnessNotifyAudit -HarnessName $Harness -Summary "${label}: notification dropped"
  }
  else {
    Write-HarnessNotifyAudit -HarnessName $Harness -Summary "${label}: ${Text}"
  }

  if ($script:notifyDelivered.Count -gt 0 -and $script:notifyFailed.Count -eq 0) {
    Write-HarnessNotifyDocument -Status 'delivered'
  }
  elseif ($script:notifyDelivered.Count -gt 0) {
    Write-HarnessNotifyDocument -Status 'partial'
  }
  else {
    Write-HarnessNotifyDocument -Status 'dropped'
  }
}

# WHY: strict mode errors on reading an uninitialized variable, and
# $LASTEXITCODE only exists after the first native command.
$global:LASTEXITCODE = 0

try {
  if ([string]::IsNullOrWhiteSpace($Harness) -or [string]::IsNullOrWhiteSpace($EventName)) {
    Write-HarnessBridgeWarning -CommandName 'send-notification' -Message 'usage: nucleus-utils harness send-notification <harness> <event> [text]'
    Write-HarnessNotifyDocument -Status 'invalid'
    exit 0
  }

  if ($EventName -notin @('done', 'needs-input', 'approval', 'error')) {
    Write-HarnessBridgeWarning -CommandName 'send-notification' -Message "unknown event '$EventName': not notifying"
    Write-HarnessNotifyDocument -Status 'invalid'
    exit 0
  }

  $script:notifyHarness = $Harness
  $script:notifyEvent = $EventName

  if ([string]::IsNullOrWhiteSpace($Text) -and [Console]::IsInputRedirected) {
    $stdin = [Console]::In.ReadToEnd()
    $script:auditDigest = Get-HarnessBridgeDigest -Text $stdin
    if (-not [string]::IsNullOrWhiteSpace($stdin)) {
      if ($stdin.TrimStart().StartsWith('{')) {
        $payload = $null
        try { $payload = ConvertFrom-Json -InputObject $stdin -AsHashtable }
        catch { $Text = $stdin }
        if ($null -ne $payload -and $payload -is [hashtable]) {
          foreach ($field in @('message', 'prompt', 'text', 'tool_name')) {
            if ($payload.ContainsKey($field) -and -not [string]::IsNullOrWhiteSpace([string]$payload[$field])) {
              $Text = [string]$payload[$field]
              break
            }
          }
        }
      }
      else {
        $Text = $stdin
      }
    }
  }

  Send-HarnessNotification -Harness $Harness -EventName $EventName -Text $Text -ConfigPath (Get-HarnessBridgeConfigPath)
}
catch {
  Write-HarnessBridgeWarning -CommandName 'send-notification' -Message $_.Exception.Message
  Write-HarnessNotifyDocument -Status 'invalid'
}

exit 0
