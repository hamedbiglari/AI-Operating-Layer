#requires -Version 5.1
param(
    [Parameter(Mandatory)][string]$MakeNsis,
    [Parameter(Mandatory)][string]$RenderedInstaller
)

$ErrorActionPreference = 'Stop'
$template = Get-Item -LiteralPath $RenderedInstaller
$rendered = [IO.File]::ReadAllText($template.FullName)
if ($rendered -notmatch '(?m)^!define INSTALLMODE "currentUser"\r?$' -or
    $rendered -notmatch 'AIOL_READ_EXISTING_INSTALL') {
    throw 'Expected the rendered AIOL current-user installer with early discovery.'
}

$id = 'AIOLLifecycle-' + [Guid]::NewGuid().ToString('N')
$directory = Join-Path $env:LOCALAPPDATA $id
$keyPrefix = "Software\$id"
$productName = "$keyPrefix\$id"
$uninstallName = "Software\Microsoft\Windows\CurrentVersion\Uninstall\$id"
$application = Join-Path $directory "$id.exe"
$uninstaller = Join-Path $directory 'uninstall.exe'
$files = [Collections.Generic.List[string]]::new()
$payloadMatch = [regex]::Match($rendered, '(?m)^!define MAINBINARYSRCPATH "([^"]+)"(?=\r?$)')
if (-not $payloadMatch.Success) { throw 'Could not identify the rendered payload source.' }
$payload = Join-Path $template.DirectoryName "$id.exe"
$files.Add($payload)
Write-Output "Test identity: $id"

function New-TestInstaller([string]$Version) {
    $name = "$id-$Version"
    $script = Join-Path $template.DirectoryName "$name.nsi"
    $setup = Join-Path $template.DirectoryName "$name.exe"
    $files.Add($script)
    $files.Add($setup)
    $defines = [ordered]@{
        PRODUCTNAME = $id
        MANUFACTURER = $id
        BUNDLEID = "app.aiol.test.$($id.ToLowerInvariant())"
        MAINBINARYNAME = $id
        MAINBINARYSRCPATH = $payload
        OUTFILE = $setup
        VERSION = $Version
        VERSIONWITHBUILD = "$Version.0"
        INSTALLWEBVIEW2MODE = 'skip'
    }
    $configured = $rendered
    foreach ($define in $defines.Keys) {
        $pattern = '(?m)^!define ' + $define + ' "[^"]*"(?=\r?$)'
        if ([regex]::Matches($configured, $pattern).Count -ne 1) {
            throw "Could not uniquely replace installer define $define."
        }
        $replacement = '!define {0} "{1}"' -f $define, $defines[$define]
        $configured = [regex]::Replace($configured, $pattern, $replacement)
    }
    [IO.File]::WriteAllText($script, $configured, [Text.UTF8Encoding]::new($true))
    & $MakeNsis /V2 $script | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Installer compilation failed for $Version." }
    return $setup
}

function Invoke-InstallerProcess([string]$Executable, [string[]]$Arguments) {
    $process = Start-Process -FilePath $Executable -ArgumentList $Arguments -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -ne 0) { throw "$Executable exited $($process.ExitCode)." }
}

function Assert-Installation([string]$Version) {
    $product = Get-Item -LiteralPath "HKCU:\$productName"
    $record = Get-ItemProperty -LiteralPath "HKCU:\$uninstallName"
    $checks = @(
        @{ Key = 'Persisted path'; Actual = $product.GetValue(''); Expected = $directory }
        @{ Key = 'InstallLocation'; Actual = $record.InstallLocation; Expected = ('"{0}"' -f $directory) }
        @{ Key = 'UninstallString'; Actual = $record.UninstallString; Expected = ('"{0}"' -f $uninstaller) }
        @{ Key = 'DisplayIcon'; Actual = $record.DisplayIcon; Expected = ('"{0}"' -f $application) }
        @{ Key = 'DisplayVersion'; Actual = $record.DisplayVersion; Expected = $Version }
        @{ Key = 'Application file'; Actual = (Test-Path -LiteralPath $application -PathType Leaf); Expected = $true }
        @{ Key = 'Uninstaller file'; Actual = (Test-Path -LiteralPath $uninstaller -PathType Leaf); Expected = $true }
    )
    foreach ($check in $checks) {
        if ($check.Actual -ne $check.Expected) {
            throw "$($check.Key): expected '$($check.Expected)', observed '$($check.Actual)'."
        }
    }
}

function Assert-Uninstalled {
    if ((Test-Path -LiteralPath $application) -or (Test-Path -LiteralPath $uninstaller) -or
        (Test-Path -LiteralPath "HKCU:\$uninstallName")) { throw 'Installed artifacts remain.' }
}

try {
    Copy-Item -LiteralPath $payloadMatch.Groups[1].Value -Destination $payload
    $oldSetup = New-TestInstaller '0.1.0'
    $newSetup = New-TestInstaller '0.1.1'
    Invoke-InstallerProcess $oldSetup @('/S', '/NS')
    Assert-Installation '0.1.0'
    Write-Output 'PASS clean installation under isolated identity'

    Invoke-InstallerProcess $newSetup @('/S', '/NS')
    Assert-Installation '0.1.1'
    Write-Output 'PASS cross-version upgrade under isolated identity'

    Invoke-InstallerProcess $uninstaller @('/S')
    Assert-Uninstalled
    Write-Output 'PASS registered uninstallation under isolated identity'

    $oldPath = 'C:\aiolpt\win-install-test'
    $productKey = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($productName)
    $recordKey = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($uninstallName)
    try {
        $productKey.SetValue('', $oldPath)
        $recordKey.SetValue('UninstallString', ('"{0}\uninstall.exe"' -f $oldPath))
        $recordKey.SetValue('DisplayVersion', '0.1.0')
    } finally {
        $recordKey.Dispose()
        $productKey.Dispose()
    }
    Invoke-InstallerProcess $newSetup @('/S', '/NS')
    Assert-Installation '0.1.1'
    Write-Output 'PASS reinstallation with a stale registration under isolated identity'

    Invoke-InstallerProcess $uninstaller @('/S')
    Assert-Uninstalled
    Write-Output 'PASS final removal under isolated identity'
} finally {
    if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
        Invoke-InstallerProcess $uninstaller @('/S')
    }
    foreach ($name in @($uninstallName, $productName, $keyPrefix)) {
        [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKey($name, $false)
    }
    foreach ($file in $files) {
        if (Test-Path -LiteralPath $file -PathType Leaf) { Remove-Item -LiteralPath $file }
    }
}
