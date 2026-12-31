[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Executable,
    [Parameter(Mandatory)][string]$EvidenceDirectory,
    [switch]$Baseline,
    [switch]$KeyboardOnly,
    [switch]$EmailCodeOnly,
    [ValidateSet('admin@aiol.test', 'user@aiol.test')][string]$EmailCodeAccount = 'user@aiol.test'
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\Preview.Common.ps1"
$artifact = (Resolve-Path -LiteralPath $Executable).Path
$artifactDirectory = Split-Path -Parent $artifact
$manifest = Get-Content -LiteralPath (Join-Path (Split-Path -Parent $artifactDirectory) 'manifest.json') -Raw | ConvertFrom-Json
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$relative = $artifact.Substring($repo.Length + 1)
if (!$artifact.StartsWith($repo + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Select an Owner Preview candidate in this repository.'
}
$entry = @($manifest.outputs | Where-Object { ($_.path -replace '/', '\') -eq $relative })
if ($entry.Count -ne 1 -or (Get-FileHash -LiteralPath $artifact).Hash -ne $entry[0].sha256) {
    throw 'Candidate hash did not match its release manifest.'
}
if (!$Baseline -and $manifest.credential_service -ne 'app.aiol.ownerpreview') {
    throw 'Credential entry requires a build with the isolated preview vault.'
}

$runner = Join-Path $repo 'apps/shared/e2e/windows-owner-preview.mjs'
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
try {
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
} finally {
    $listener.Stop()
}
$oldArguments = $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS
$oldProfile = $env:WEBVIEW2_USER_DATA_FOLDER
try {
    $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--remote-debugging-address=127.0.0.1 --remote-debugging-port=$port"
    $env:WEBVIEW2_USER_DATA_FOLDER = Join-Path $env:TEMP ('aiol-webview-test-' + [guid]::NewGuid())
    $previewApp = Start-Process -FilePath $artifact -WorkingDirectory $artifactDirectory -PassThru
    if ($KeyboardOnly) {
        & node $runner $port $EvidenceDirectory keyboard
    } elseif ($Baseline) {
        & node $runner $port $EvidenceDirectory baseline
    } elseif ($EmailCodeOnly) {
        & node $runner $port $EvidenceDirectory email-code $EmailCodeAccount
    } else {
        $accounts = Import-Clixml -LiteralPath $PreviewFile
        [ordered]@{
            'admin@aiol.test' = $accounts.Admin.GetNetworkCredential().Password
            'user@aiol.test' = $accounts.User.GetNetworkCredential().Password
        } | ConvertTo-Json -Compress | & node $runner $port $EvidenceDirectory restart-session
    }
    if ($LASTEXITCODE -ne 0) { throw "Windows UI acceptance exited with $LASTEXITCODE." }
    if (!$Baseline -and !$EmailCodeOnly -and !$KeyboardOnly) {
        $null = $previewApp.CloseMainWindow()
        if (!$previewApp.WaitForExit(10000)) { throw 'Preview did not close for the restart test.' }
        $previewApp = Start-Process -FilePath $artifact -WorkingDirectory $artifactDirectory -PassThru
        & node $runner $port $EvidenceDirectory restore
        if ($LASTEXITCODE -ne 0) { throw "Windows restart acceptance exited with $LASTEXITCODE." }
    }
} finally {
    if ($previewApp -and !$previewApp.HasExited) { $null = $previewApp.CloseMainWindow() }
    $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = $oldArguments
    $env:WEBVIEW2_USER_DATA_FOLDER = $oldProfile
}
