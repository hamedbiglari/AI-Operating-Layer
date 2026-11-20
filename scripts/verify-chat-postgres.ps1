# Run from host Windows PowerShell with access to Docker Desktop.
param(
    [string]$Python = 'python',
    [switch]$MigrationOnly,
    [switch]$ResearchPrivacyOnly,
    [switch]$JobKeyOnly
)

if (@($MigrationOnly, $ResearchPrivacyOnly, $JobKeyOnly).Where({ $_.IsPresent }).Count -gt 1) {
    Write-Error 'Choose only one of -MigrationOnly, -ResearchPrivacyOnly, or -JobKeyOnly.'
    exit 2
}

$ErrorActionPreference = 'Continue'  # Preserve native exit codes in PowerShell 5.1.
$core = Join-Path (Split-Path -Parent $PSScriptRoot) 'cloud-core'
$runId = [guid]::NewGuid().ToString('N').Substring(0, 12)
$scratch = Join-Path $env:TEMP "aiol-chat-postgres-$runId"
$appDatabase = "aiol_chat_$runId"
$gateDatabase = "f1gate_$runId"
$password = [guid]::NewGuid().ToString('N')
$containers = @()
$variables = 'DATABASE_URL', 'F1GATE_DATABASE_URL', 'REDIS_URL', 'AIOL_SOURCE_STORE', 'AIOL_EMIT_STAGE_EVENTS'
$previous = @{}
foreach ($name in $variables) { $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }

function Get-LocalPort([string]$container, [int]$port) {
    $endpoint = & docker port $container "$port/tcp"
    if ($LASTEXITCODE -ne 0 -or $endpoint -isnot [string] -or $endpoint -notmatch '^127\.0\.0\.1:(\d+)$') {
        throw "Expected a loopback-only port for $container."
    }
    return [int]$Matches[1]
}

& docker version --format '{{.Server.Version}}'
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Docker Engine is unavailable here. Run this script from host Windows PowerShell with Docker Desktop running.'
    exit 2
}

$exitCode = 2
$locationPushed = $false
try {
    New-Item -ItemType Directory -Path $scratch -ErrorAction Stop | Out-Null
    Write-Host "Preparing isolated Python dependencies in $scratch."
    & $Python -m venv (Join-Path $scratch 'venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the temporary Python environment.' }
    $venvPython = Join-Path $scratch 'venv\Scripts\python.exe'
    & $venvPython -m pip install --disable-pip-version-check --quiet -r (Join-Path $core 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

    $pg = & docker run --detach --name "aiol-chat-pg-$runId" --publish '127.0.0.1::5432' --env POSTGRES_USER=aiol_verify --env "POSTGRES_PASSWORD=$password" pgvector/pgvector:pg16
    if ($LASTEXITCODE -ne 0) { throw 'Could not start disposable PostgreSQL.' }
    $containers += $pg
    $redis = & docker run --detach --name "aiol-chat-redis-$runId" --publish '127.0.0.1::6379' redis:7-alpine
    if ($LASTEXITCODE -ne 0) { throw 'Could not start disposable Redis.' }
    $containers += $redis

    $pgPort = Get-LocalPort $pg 5432
    $redisPort = Get-LocalPort $redis 6379
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        & docker exec $pg pg_isready -h 127.0.0.1 -U aiol_verify -d postgres *> $null
        $ready = $LASTEXITCODE -eq 0
        if (-not $ready) { Start-Sleep -Seconds 1 }
    } until ($ready -or [DateTime]::UtcNow -ge $deadline)
    if (-not $ready) { throw 'Disposable PostgreSQL did not become ready within 45 seconds.' }
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        $pong = & docker exec $redis redis-cli ping 2>$null
        $ready = $LASTEXITCODE -eq 0 -and $pong -ceq 'PONG'
        if (-not $ready) { Start-Sleep -Seconds 1 }
    } until ($ready -or [DateTime]::UtcNow -ge $deadline)
    if (-not $ready) { throw 'Disposable Redis did not become ready within 45 seconds.' }
    foreach ($database in @($appDatabase, $gateDatabase)) {
        & docker exec $pg createdb -U aiol_verify $database
        if ($LASTEXITCODE -ne 0) { throw "Could not create disposable database $database." }
    }
    $env:DATABASE_URL = "postgresql+psycopg://aiol_verify:${password}@127.0.0.1:${pgPort}/$appDatabase"
    $env:F1GATE_DATABASE_URL = "postgresql+psycopg://aiol_verify:${password}@127.0.0.1:${pgPort}/$gateDatabase"
    $env:REDIS_URL = "redis://127.0.0.1:$redisPort/0"
    $env:AIOL_SOURCE_STORE = Join-Path $scratch 'sources'
    $env:AIOL_EMIT_STAGE_EVENTS = 'false'

    @'
import os
import sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

port, app_database, gate_database = sys.argv[1:]
for key, database in (("DATABASE_URL", app_database), ("F1GATE_DATABASE_URL", gate_database)):
    url = make_url(os.environ[key])
    assert (url.host, url.port, url.database) == ("127.0.0.1", int(port), database)
    with create_engine(url).connect() as connection:
        assert connection.scalar(text("select current_database()")) == database
    print(f"Verified {key}: 127.0.0.1:{port}/{database}")
'@ | & $venvPython - $pgPort $appDatabase $gateDatabase
    if ($LASTEXITCODE -ne 0) { throw 'Disposable database identity check failed.' }

    Push-Location $core -ErrorAction Stop
    $locationPushed = $true
    $testFiles = @(
        'tests/test_chat.py', 'tests/test_chat_research.py', 'tests/test_chat_privacy.py',
        'tests/test_f1_gate.py', 'tests/test_gate_migration.py', 'tests/test_platform_admin.py',
        'tests/test_phase17_ai_execution.py'
    )
    if ($MigrationOnly) {
        $testFiles = @('tests/test_gate_migration.py')
    } else {
        if ($ResearchPrivacyOnly) {
            $testFiles = @('tests/test_research_privacy_schema.py')
        } elseif ($JobKeyOnly) {
            $testFiles = @(
                'tests/test_ai_center.py::test_public_job_creation_rejects_reserved_prefixes',
                'tests/test_ai_center.py::test_job_creation_is_idempotent_and_tenant_scoped',
                'tests/test_chat_privacy.py::test_existing_chat_job_creation_does_not_return_private_metadata',
                'tests/test_v4_context_synthesis.py::test_full_run_map_reduce_audit_everything_accounted_for'
            )
        }
        & $venvPython -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw 'Application database migration failed.' }
    }
    $exitCode = 0
    $passedFiles = 0
    foreach ($testFile in $testFiles) {
        Write-Host "Running pytest -q $testFile"
        & $venvPython -m pytest -q $testFile
        $testCode = $LASTEXITCODE
        Write-Host "Exit code for ${testFile}: $testCode"
        if ($testCode -eq 0) { $passedFiles++ }
        if ($testCode -ne 0 -and $exitCode -eq 0) { $exitCode = $testCode }
    }
    Write-Host "Pytest files with exit code 0: $passedFiles/$($testFiles.Count)."
} catch {
    Write-Host $_.Exception.Message
    $exitCode = 2
} finally {
    if ($locationPushed) { Pop-Location }
    foreach ($name in $variables) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
    foreach ($container in $containers) {
        & docker rm --force --volumes $container | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Could not remove disposable container $container."
            if ($exitCode -eq 0) { $exitCode = 2 }
        }
    }
    if (Test-Path -LiteralPath $scratch) {
        $resolved = (Resolve-Path -LiteralPath $scratch).Path
        $tempRoot = (Resolve-Path -LiteralPath $env:TEMP).Path
        if ((Split-Path -Parent $resolved) -eq $tempRoot -and
            (Split-Path -Leaf $resolved) -eq "aiol-chat-postgres-$runId") {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}
exit $exitCode
