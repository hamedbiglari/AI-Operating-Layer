[CmdletBinding()]
param([string]$Candidate = 'native-signin-p0-20261229')

$ErrorActionPreference = 'Stop'
if ($Candidate -notmatch '^native-[a-z0-9-]+$') { throw 'Invalid preview candidate name.' }
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$config = Join-Path $PSScriptRoot 'tauri.windows.preview.json'
$output = Join-Path $repo "release-artifacts/windows/$Candidate"
if (Test-Path -LiteralPath $output) { throw 'Choose a new candidate name to preserve existing evidence.' }

Push-Location $repo
try {
    & node apps/shared/scripts/export-platforms.mjs --check
    if ($LASTEXITCODE -ne 0) { throw 'Export the canonical client sources before building.' }
    $commit = & git rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Could not identify the source commit.' }
    $inputs = @('apps/windows/app', 'apps/windows/src-tauri/src', 'apps/windows/src-tauri/capabilities',
        'apps/windows/src-tauri/icons', 'apps/windows/src-tauri/tauri.conf.json', 'apps/windows/src-tauri/Cargo.toml',
        'apps/windows/src-tauri/Cargo.lock', 'apps/windows/src-tauri/build.rs', 'apps/windows/package-lock.json',
        'tools/owner-preview/tauri.windows.preview.json')
    $getSourceManifest = {
        Get-ChildItem -LiteralPath $inputs -File -Recurse | Sort-Object FullName | ForEach-Object {
            [ordered]@{ path = $_.FullName.Substring($repo.Length + 1); sha256 = (Get-FileHash -LiteralPath $_.FullName).Hash }
        }
    }
    $sources = @(& $getSourceManifest)
    Push-Location apps/windows
    try {
        & npm.cmd run build -- --no-bundle --features owner-preview --config $config
        if ($LASTEXITCODE -ne 0) { throw "Windows build exited with $LASTEXITCODE." }
    } finally { Pop-Location }
    if (($sources | ConvertTo-Json -Compress) -ne (@(& $getSourceManifest) | ConvertTo-Json -Compress)) {
        throw 'Build inputs changed during compilation.'
    }
    $target = Join-Path $output 'exe/aiol-client.exe'
    New-Item -ItemType Directory -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath apps/windows/src-tauri/target/release/aiol-client.exe -Destination $target
    $binary = Get-Item -LiteralPath $target
    [ordered]@{
        candidate = $Candidate
        source_commit = $commit
        source_state = 'working tree, see source file hashes'
        architecture = 'x86_64'
        config = 'development loopback'
        credential_service = 'app.aiol.ownerpreview'
        signing_status = (Get-AuthenticodeSignature -LiteralPath $target).Status.ToString()
        runtime_acceptance = 'pending'
        build_command = 'npm run build -- --no-bundle --features owner-preview --config ../../tools/owner-preview/tauri.windows.preview.json'
        build_timestamp_utc = $binary.LastWriteTimeUtc.ToString('o')
        rust = (& rustc --version)
        node = (& node --version)
        outputs = @([ordered]@{ path = $target.Substring($repo.Length + 1); bytes = $binary.Length; sha256 = (Get-FileHash -LiteralPath $target).Hash })
        sources = $sources
    } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $output 'manifest.json') -Encoding UTF8
    Write-Output $target
} finally { Pop-Location }
