#requires -Version 5.1
param([Parameter(Mandatory)][string]$MakeNsis)

$ErrorActionPreference = 'Stop'
$id = 'AIOLInstallerTest-' + [Guid]::NewGuid().ToString('N')
$keyName = "Software\$id"
$root = New-Item -ItemType Directory -Path (Join-Path $env:LOCALAPPDATA $id)
$valid = New-Item -ItemType Directory -Path (Join-Path $root.FullName 'existing')
$hooks = (Resolve-Path "$PSScriptRoot/../src-tauri/installer-hooks.nsh").Path
$source = Join-Path $root.FullName 'probe.nsi'
$probe = Join-Path $root.FullName 'probe.exe'
$result = Join-Path $root.FullName 'result.txt'
$app = Join-Path $valid.FullName 'aiol-client.exe'
$uninstaller = Join-Path $valid.FullName 'uninstall.exe'
$foreign = Join-Path $root.Parent.FullName ("foreign-" + $id)

function Assert-Discovery([string]$Case, [string]$Expected) {
    $process = Start-Process -FilePath $probe -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -ne 0) { throw "$Case probe failed with exit $($process.ExitCode)." }
    $actual = [IO.File]::ReadAllText($result)
    if ($actual -ne $Expected) {
        throw "$Case expected '$Expected', received '$actual'."
    }
    Write-Output "PASS $Case"
}

$key = $null
$entry = $null
try {
    @"
Unicode true
SilentInstall silent
RequestExecutionLevel user
Name "$id"
OutFile "$probe"
!include LogicLib.nsh
!define PRODUCTNAME "$id"
!define MANUPRODUCTKEY "$keyName"
!define UNINSTKEY "$keyName\Uninstall"
!define MAINBINARYNAME "aiol-client"
!include "$hooks"
Var ExistingInstall
Section
  SetShellVarContext current
  !insertmacro AIOL_READ_EXISTING_INSTALL `$ExistingInstall
  FileOpen `$0 "$result" w
  FileWrite `$0 `$ExistingInstall
  FileClose `$0
SectionEnd
"@ | Set-Content -LiteralPath $source -Encoding UTF8
    & $MakeNsis /V2 $source
    if ($LASTEXITCODE -ne 0) { throw "Probe compilation failed with exit $LASTEXITCODE." }
    Assert-Discovery 'clean identity without registration' ''

    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($keyName)
    $entry = $key.CreateSubKey('Uninstall')
    $key.SetValue('', $valid.FullName)
    $entry.SetValue('UninstallString', ('"{0}"' -f $uninstaller))
    Assert-Discovery 'registered directory without installed files' ''

    [IO.File]::WriteAllText($app, 'test payload')
    Assert-Discovery 'broken uninstall registration with missing uninstaller' ''
    [IO.File]::WriteAllText($uninstaller, 'test uninstaller')
    Assert-Discovery 'valid existing installation for upgrade or reinstall' $valid.FullName

    $entry.SetValue('UninstallString', ('"{0}" /unexpected' -f $uninstaller))
    Assert-Discovery 'unexpected uninstall command' ''
    $entry.SetValue('UninstallString', ('"{0}"' -f $uninstaller))

    $lock = [IO.File]::Open($uninstaller, 'Open', 'ReadWrite', 'None')
    try { Assert-Discovery 'unreadable uninstaller' '' }
    finally { $lock.Dispose() }
    Assert-Discovery 'readable again after sharing lock release' $valid.FullName

    $null = New-Item -ItemType Directory -Path $foreign
    $foreignApp = Join-Path $foreign 'aiol-client.exe'
    $foreignUninstaller = Join-Path $foreign 'uninstall.exe'
    [IO.File]::WriteAllText($foreignApp, 'foreign payload')
    [IO.File]::WriteAllText($foreignUninstaller, 'foreign uninstaller')
    $key.SetValue('', $foreign)
    $entry.SetValue('UninstallString', ('"{0}"' -f $foreignUninstaller))
    Assert-Discovery 'stale registration outside the test product root' ''

    $key.SetValue('', 'C:\aiolpt\win-install-test')
    $entry.SetValue('UninstallString', '"C:\aiolpt\win-install-test\uninstall.exe"')
    Assert-Discovery 'historical stale path under test identity' ''
} finally {
    if ($entry) { $entry.Dispose(); $key.DeleteSubKey('Uninstall') }
    if ($key) { $key.Dispose(); [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKey($keyName) }
    foreach ($path in @($app, $uninstaller, $source, $probe, $result, $foreignApp, $foreignUninstaller)) {
        if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) { Remove-Item -LiteralPath $path }
    }
    foreach ($path in @($valid.FullName, $root.FullName, $foreign)) {
        if (Test-Path -LiteralPath $path) { [IO.Directory]::Delete($path) }
    }
}
