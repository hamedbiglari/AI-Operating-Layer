param(
    [string]$Python = 'D:\AIOL-Test\relationship-venv\Scripts\python.exe',
    [string[]]$TestFiles = @('tests\test_relationships.py'),
    [switch]$GraphScale
)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Python environment missing: $Python" }

$previous = @{}
foreach ($key in @('DATABASE_URL', 'TEST_DATABASE_URL', 'REDIS_URL', 'APP_ENV')) {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}
$name = 'aiol-relationship-check-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$database = 'aiol_graph_test'
$publish = '127.0.0.1:55433:5432'
if ($GraphScale) {
    $database = 'aiol_graph_scale_' + [guid]::NewGuid().ToString('N')
    $publish = '127.0.0.1::5432'
}
$containerId = $null
try {
    $containerId = docker --context desktop-linux run --detach --rm --pull never `
        --name $name --publish $publish `
        --tmpfs /var/lib/postgresql/data:rw,size=512m `
        --env POSTGRES_USER=aiol_test --env POSTGRES_PASSWORD=aiol_local_test_only `
        --env "POSTGRES_DB=$database" pgvector/pgvector:pg16
    if ($LASTEXITCODE -ne 0 -or -not $containerId) { throw 'Isolated PostgreSQL could not start.' }

    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        docker --context desktop-linux exec $name pg_isready -h 127.0.0.1 -U aiol_test -d $database *> $null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Isolated PostgreSQL did not become ready.' }

    $port = docker --context desktop-linux port $containerId 5432/tcp
    if ($LASTEXITCODE -ne 0 -or $port -notmatch '^127\.0\.0\.1:(\d+)$') { throw 'Isolated PostgreSQL port could not be verified.' }
    $env:DATABASE_URL = "postgresql+psycopg://aiol_test:aiol_local_test_only@127.0.0.1:$($Matches[1])/$database"
    $env:TEST_DATABASE_URL = $env:DATABASE_URL
    $env:REDIS_URL = 'redis://127.0.0.1:63999/15'
    $env:APP_ENV = 'test'
    Push-Location (Join-Path $repository 'cloud-core')
    try {
        & $Python -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw 'Database migrations failed.' }
        if ($GraphScale) {
            & $Python -m scripts.graph_benchmark
            if ($LASTEXITCODE -ne 0) { throw 'Graph scale and isolation checks failed.' }
            return
        }
        & $Python -m pytest @TestFiles -q --maxfail=1 -p no:cacheprovider
        if ($LASTEXITCODE -ne 0) { throw 'Relationship tests failed.' }
        Write-Host 'RELATIONSHIP TESTS PASSED'
    }
    finally { Pop-Location }
}
finally {
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
    if ($containerId) { docker --context desktop-linux stop $containerId | Out-Null }
}
