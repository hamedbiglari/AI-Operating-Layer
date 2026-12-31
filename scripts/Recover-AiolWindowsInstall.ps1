#requires -Version 5.1
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('Audit', 'Plan', 'Apply')]
    [string]$Mode = 'Audit',
    [string]$BackupDirectory
)

$ErrorActionPreference = 'Stop'
$old = 'C:\aiolpt\win-install-test'
$exe = Join-Path $old 'aiol-client.exe'
$uninstaller = Join-Path $old 'uninstall.exe'
$product = 'HKCU:\Software\AIOL\AIOL'
$uninstall = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AIOL'

function Get-PathState([string]$Path) {
    try {
        $null = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        'Present'
    } catch [System.Management.Automation.ItemNotFoundException] {
        'Missing'
    } catch [System.UnauthorizedAccessException] {
        'Access denied'
    }
}

$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$programs = [Environment]::GetFolderPath('Programs')
$shortcuts = @(
    @{ Path = (Join-Path $desktop 'AIOL.lnk'); Backup = 'desktop.lnk' }
    @{ Path = (Join-Path $programs 'AIOL.lnk'); Backup = 'start-menu.lnk' }
)
$data = @(
    (Join-Path $env:APPDATA 'app.aiol.client')
    (Join-Path $env:LOCALAPPDATA 'app.aiol.client')
    (Join-Path $env:APPDATA 'AIOL')
    (Join-Path $env:LOCALAPPDATA 'AIOL')
)
$directoryState = Get-PathState $old
$exeState = Get-PathState $exe
$uninstallerState = Get-PathState $uninstaller
Write-Output "Account: $([Security.Principal.WindowsIdentity]::GetCurrent().Name)"
Write-Output "Old directory: $directoryState; executable: $exeState; uninstaller: $uninstallerState"
foreach ($path in $data) { Write-Output "Data candidate: $path ($(Get-PathState $path))" }

function Test-StaleRegistration {
    if ((Get-PathState $product) -ne 'Present' -or
        (Get-PathState $uninstall) -ne 'Present') { return $false }
    $productKey = Get-Item -LiteralPath $product
    $uninstallKey = Get-Item -LiteralPath $uninstall
    return ($productKey.GetValue('') -eq $old -and
        $uninstallKey.GetValue('DisplayName') -eq 'AIOL' -and
        ([string]$uninstallKey.GetValue('InstallLocation')).Trim('"') -eq $old -and
        ([string]$uninstallKey.GetValue('DisplayIcon')).Trim('"') -eq $exe -and
        $uninstallKey.GetValue('UninstallString') -eq ('"{0}"' -f $uninstaller) -and
        $productKey.SubKeyCount -eq 0 -and $uninstallKey.SubKeyCount -eq 0)
}
$productState = Get-PathState $product
$uninstallState = Get-PathState $uninstall
$matching = Test-StaleRegistration
Write-Output "Registry: product $productState; uninstall $uninstallState; exact stale record match $matching"
$shell = New-Object -ComObject WScript.Shell
$matchedShortcuts = @(
    foreach ($entry in $shortcuts) {
        $state = Get-PathState $entry.Path
        Write-Host "Shortcut: $($entry.Path) ($state)"
        if ($state -ne 'Present') { continue }
        $shortcut = $shell.CreateShortcut($entry.Path)
        if ($shortcut.TargetPath -eq $exe -and $shortcut.WorkingDirectory -eq $old) { $entry }
    }
)
if ($Mode -eq 'Audit') { return }

$eligible = $matching -and $directoryState -ne 'Access denied' -and
    $exeState -eq 'Missing' -and $uninstallerState -eq 'Missing'
if (-not $eligible) {
    if ($Mode -eq 'Apply') { throw 'The verified stale-install criteria are not met.' }
    Write-Output 'No cleanup proposed. The verified stale-install criteria are not met.'
    return
}
Write-Output "Plan: export and remove $product and $uninstall"
foreach ($entry in $matchedShortcuts) { Write-Output "Plan: back up and remove $($entry.Path)" }
foreach ($path in $data) { Write-Output "Plan: copy existing data candidate to the private backup: $path" }
if ($Mode -eq 'Plan') { return }
if (-not $BackupDirectory) { throw 'Apply requires a new private backup directory.' }
$backupPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BackupDirectory)
foreach ($path in @($data + $old + (Split-Path -Parent $PSScriptRoot))) {
    if ($backupPath.TrimEnd('\') -eq $path.TrimEnd('\') -or
        $backupPath.StartsWith($path.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "The backup directory must be outside $path."
    }
}
if (-not $PSCmdlet.ShouldProcess('verified AIOL registry records and matching shortcuts', 'Back up and remove')) { return }

$backup = New-Item -ItemType Directory -Path $backupPath
foreach ($record in @(
    @{ Key = $product; File = 'product.reg' }
    @{ Key = $uninstall; File = 'uninstall.reg' }
)) {
    & reg.exe export ($record.Key.Replace('HKCU:', 'HKCU')) (Join-Path $backup.FullName $record.File)
    if ($LASTEXITCODE -ne 0) { throw "Registry export failed for $($record.Key)." }
}
foreach ($entry in $matchedShortcuts) {
    Copy-Item -LiteralPath $entry.Path -Destination (Join-Path $backup.FullName $entry.Backup)
}
for ($i = 0; $i -lt $data.Count; $i++) {
    $state = Get-PathState $data[$i]
    if ($state -eq 'Access denied') { throw "Cannot back up $($data[$i])." }
    if ($state -eq 'Present') {
        Copy-Item -LiteralPath $data[$i] -Destination (Join-Path $backup.FullName "data-$i") -Recurse
    }
}
$matchedShortcuts | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $backup.FullName 'shortcuts.json') -Encoding UTF8
Write-Output "Rollback backup: $($backup.FullName)"
if (-not (Test-StaleRegistration) -or (Get-PathState $old) -eq 'Access denied' -or
    (Get-PathState $exe) -ne 'Missing' -or (Get-PathState $uninstaller) -ne 'Missing') {
    throw 'The installation state changed during backup.'
}
foreach ($key in @($product, $uninstall)) {
    [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKey($key.Substring(6))
    if ((Get-PathState $key) -ne 'Missing') { throw "Could not verify removal of $key." }
}
foreach ($entry in $matchedShortcuts) {
    $shortcut = $shell.CreateShortcut($entry.Path)
    if ($shortcut.TargetPath -ne $exe -or $shortcut.WorkingDirectory -ne $old) {
        throw "Shortcut changed during recovery: $($entry.Path)."
    }
    Remove-Item -LiteralPath $entry.Path
    if ((Get-PathState $entry.Path) -ne 'Missing') { throw "Could not verify removal of $($entry.Path)." }
}
