param(
    [Parameter(Mandatory=$true)][string]$Root,
    [ValidateSet('codex','claude','deepseek','gapgpt')][string]$Client,
    [ValidateSet('Launch','Check','Mcp')][string]$Mode = 'Launch',
    [string]$ProfileId = 'default',
    [string]$Executable,
    [string[]]$ClientArgs = @()
)
$ErrorActionPreference = 'Stop'
if ($ProfileId -notmatch '^[A-Za-z0-9_-]+$') { throw 'Invalid profile ID.' }
$rootPath = (Resolve-Path -LiteralPath $Root).Path
$kit = Join-Path $rootPath 'Recovery-Kit'
$registration = Get-Content -LiteralPath (Join-Path $kit "registrations\$ProfileId.json") -Raw | ConvertFrom-Json
if ($Client -and $Client -notin $registration.clients) { throw "Client registration is missing: $Client" }
foreach ($key in @('AIOL_GRAPHIFY_HOME','AIOL_GRAPHIFY_ROOT','AIOL_CONTEXT_ROOT','AIOL_GRAPHIFY_REPO')) {
    $value = $registration.environment.$key
    if (-not $value) { throw "Registration is missing $key" }
    [Environment]::SetEnvironmentVariable($key, $value, 'Process')
}
$runtime = Join-Path $rootPath 'Runtime\Application\Scripts'
$env:Path = "$runtime;$env:Path"
$python = Join-Path $runtime 'python.exe'
$context = $env:AIOL_CONTEXT_ROOT
if ($Mode -eq 'Check') {
    $result = & $python (Join-Path $PSScriptRoot '..\shared.py') path
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    [pscustomobject]@{ client=$Client; graph=$result; context=$context } | ConvertTo-Json -Compress
    exit 0
}
if ($Mode -eq 'Mcp') {
    & $python (Join-Path $PSScriptRoot 'recover.py') mcp --root $rootPath --repo $context
    exit $LASTEXITCODE
}
if (-not $Client) { throw 'Specify a client to launch.' }
if (-not $Executable) {
    $command = Get-Command "$Client.cmd" -ErrorAction SilentlyContinue
    if (-not $command) { $command = Get-Command $Client -ErrorAction Stop }
    $Executable = $command.Source
}
Push-Location -LiteralPath $context
try {
    & $Executable @ClientArgs
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
