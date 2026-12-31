[CmdletBinding()]
param([switch]$NoLaunch)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\Preview.Common.ps1"
if (!$NoLaunch) {
    $candidate = Join-Path $PSScriptRoot '../../release-artifacts/windows/native-login-design-20261229'
    $exe = (Resolve-Path -LiteralPath (Join-Path $candidate 'exe/aiol-client.exe')).Path
    $manifest = Get-Content -LiteralPath (Join-Path $candidate 'manifest.json') -Raw | ConvertFrom-Json
    $entries = @($manifest.outputs | Where-Object { (Split-Path -Leaf $_.path) -eq 'aiol-client.exe' })
    if ($entries.Count -ne 1 -or (Get-FileHash -LiteralPath $exe).Hash -ne $entries[0].sha256) {
        throw 'Owner Preview executable did not match its release manifest.'
    }
}
function New-PreviewCredential([string]$Name) {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $value = ([BitConverter]::ToString($bytes)).Replace('-', '').ToLowerInvariant()
    [pscredential]::new($Name, (ConvertTo-SecureString $value -AsPlainText -Force))
}
if (!(Test-Path -LiteralPath $PreviewFile)) {
    New-Item -ItemType Directory -Force -Path $PreviewVault | Out-Null
    @{
        Admin = New-PreviewCredential 'admin@aiol.test'
        User = New-PreviewCredential 'user@aiol.test'
        Api = New-PreviewCredential 'preview-api'
        Database = New-PreviewCredential 'preview-db'
    } | Export-Clixml -LiteralPath $PreviewFile
}
try {
    $saved = Import-PreviewSecrets
    Invoke-PreviewCompose up -d --no-build
    $deadline = (Get-Date).AddSeconds(90)
    do {
        try {
            $health = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8010/api/v1/health/live' -TimeoutSec 2
            if ($health.StatusCode -eq 200) { break }
        } catch { Start-Sleep -Seconds 2 }
    } while ((Get-Date) -lt $deadline)
    if (!$health -or $health.StatusCode -ne 200) { throw 'Preview API did not become healthy.' }
    @{
        'admin@aiol.test' = $saved.Admin.GetNetworkCredential().Password
        'user@aiol.test' = $saved.User.GetNetworkCredential().Password
    } | ConvertTo-Json -Compress | & docker compose -f $PreviewCompose exec -T api python /opt/preview/provision.py
    if ($LASTEXITCODE -ne 0) { throw "Preview provisioning failed ($LASTEXITCODE)." }
    if (!$NoLaunch) {
        Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
    }
    Invoke-PreviewCompose ps
    Write-Output 'Web App login: http://127.0.0.1:8010/web-app/#screen-login'
    Write-Output 'API health: http://127.0.0.1:8010/api/v1/health/live'
    Write-Output 'Email inbox: http://127.0.0.1:8025/'
} finally { Clear-PreviewSecrets }
