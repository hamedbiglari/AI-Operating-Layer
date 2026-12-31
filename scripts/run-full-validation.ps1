param(
    [switch]$SkipBrowser,
    [switch]$SkipBackend,
    [string[]]$BackendTestFiles = @()
)

# Run from any directory in Windows PowerShell 5.1. Disposable containers only.
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $repo 'cloud-core\.venv\Scripts\python.exe'
$userLocal = Join-Path $env:USERPROFILE 'AppData\Local'
$graphPython = Join-Path $userLocal 'Programs\Python\Python313\python.exe'
$tempRoot = Join-Path $userLocal 'Temp'
$originalLocation = (Get-Location).Path
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$runId = [guid]::NewGuid().ToString('N').Substring(0, 8)
$logDir = Join-Path $tempRoot "aiol-validation-$stamp-$runId"
$pgName = "aiol-validation-pg-$runId"
$redisName = "aiol-validation-redis-$runId"
$pgId = $null
$redisId = $null
$saved = @{}

function Assert-Exit([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "$step failed (exit $LASTEXITCODE). Logs: $logDir" }
}

function Get-LocalPort([string]$container, [string]$internal) {
    $mapping = @(docker --context desktop-linux port $container "$internal/tcp")
    Assert-Exit "docker port $container"
    $line = @($mapping | Where-Object { $_ -match '^127\.0\.0\.1:(\d+)$' } | Select-Object -First 1)
    $match = if ($line.Count -eq 1) { [regex]::Match($line[0], '^127\.0\.0\.1:(\d+)$') }
    if (-not $match -or -not $match.Success) {
        throw "Cannot verify a loopback-only port for $container : $($mapping -join ', ')"
    }
    return $match.Groups[1].Value
}

function Invoke-Python([string]$label, [string[]]$arguments) {
    Write-Host "[$(Get-Date -Format HH:mm:ss)] $label" -ForegroundColor Cyan
    $log = Join-Path $logDir "$label.log"
    # PowerShell 5.1 wraps native stderr in error records; Continue keeps the native exit code.
    $ErrorActionPreference = 'Continue'
    & $python @arguments 2>&1 | Tee-Object -FilePath $log
    $exitCode = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($exitCode -ne 0) { throw "$label failed (exit $exitCode). See $log" }
    Write-Host "PASS $label" -ForegroundColor Green
}

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python virtual environment missing: $python" }
foreach ($key in @('DATABASE_URL', 'TEST_DATABASE_URL', 'F1GATE_DATABASE_URL', 'REDIS_URL',
                    'AIOL_SOURCE_STORE', 'AIOL_EMIT_STAGE_EVENTS', 'APP_ENV',
                    'PLAYWRIGHT_CORE', 'PW_EXE', 'PUPPETEER_EXECUTABLE_PATH')) {
    $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}

try {
    Set-Location $repo
    if (-not $SkipBackend) {
        docker --context desktop-linux info --format '{{.ServerVersion}}'
        Assert-Exit 'Docker Desktop Linux engine access'
        docker --context desktop-linux image inspect pgvector/pgvector:pg16 | Out-Null
        Assert-Exit 'pgvector/pgvector:pg16 image (run docker pull pgvector/pgvector:pg16 if absent)'
        docker --context desktop-linux image inspect redis:7-alpine | Out-Null
        Assert-Exit 'redis:7-alpine image (run docker pull redis:7-alpine if absent)'

        # No host volume: the two databases disappear with this dedicated container.
        $pgId = docker --context desktop-linux run -d --rm --pull never --name $pgName `
            -p '127.0.0.1::5432' -e POSTGRES_USER=aiol_test `
            -e POSTGRES_PASSWORD=aiol_local_test_only -e POSTGRES_DB=aiol_validation `
            pgvector/pgvector:pg16
        Assert-Exit 'Start disposable PostgreSQL'
        $redisId = docker --context desktop-linux run -d --rm --pull never --name $redisName `
            -p '127.0.0.1::6379' redis:7-alpine
        Assert-Exit 'Start disposable Redis'

        $ready = $false
        for ($i = 0; $i -lt 60; $i++) {
            # Probe TCP, not the initdb temporary Unix socket; otherwise createdb can race shutdown
            # of PostgreSQL's temporary initialization server.
            docker --context desktop-linux exec $pgName pg_isready -h 127.0.0.1 -U aiol_test -d aiol_validation *> $null
            if ($LASTEXITCODE -eq 0) { $ready = $true; break }
            Start-Sleep -Seconds 1
        }
        if (-not $ready) { throw 'Disposable PostgreSQL did not become ready in 60 seconds.' }
        docker --context desktop-linux exec $pgName createdb -U aiol_test f1gate_validation
        Assert-Exit 'Create disposable F1Gate database'
        $redisReady = $false
        for ($i = 0; $i -lt 30; $i++) {
            $pong = docker --context desktop-linux exec $redisName redis-cli ping 2>$null
            if ($LASTEXITCODE -eq 0 -and $pong.Trim() -eq 'PONG') { $redisReady = $true; break }
            Start-Sleep -Seconds 1
        }
        if (-not $redisReady) { throw 'Disposable Redis did not return PONG in 30 seconds.' }

        $pgPort = Get-LocalPort $pgName '5432'
        $redisPort = Get-LocalPort $redisName '6379'
        $env:DATABASE_URL = "postgresql+psycopg://aiol_test:aiol_local_test_only@127.0.0.1:$pgPort/aiol_validation"
        $env:TEST_DATABASE_URL = $env:DATABASE_URL
        $env:F1GATE_DATABASE_URL = "postgresql+psycopg://aiol_test:aiol_local_test_only@127.0.0.1:$pgPort/f1gate_validation"
        $env:REDIS_URL = "redis://127.0.0.1:$redisPort/0"
        $env:AIOL_SOURCE_STORE = Join-Path $logDir 'sources'
        $env:AIOL_EMIT_STAGE_EVENTS = 'false'
        $env:APP_ENV = 'test'
        Write-Host "Disposable PostgreSQL 127.0.0.1:$pgPort; Redis 127.0.0.1:$redisPort" -ForegroundColor Cyan

        Push-Location (Join-Path $repo 'cloud-core')
        try {
            Invoke-Python 'alembic' @('-m', 'alembic', 'upgrade', 'head')
            $pytestArgs = @('-m', 'pytest', '-v', '--tb=short', '-p', 'no:cacheprovider',
                '--basetemp', (Join-Path $logDir 'pytest-tmp'))
            if ($BackendTestFiles.Count -gt 0) {
                # Focused regression passes should not be forced to meet the full-suite coverage gate.
                $pytestArgs += $BackendTestFiles
            }
            else {
                $pytestArgs += @('--durations=20', '--cov=app', '--cov-report=term-missing',
                    "--cov-report=xml:$logDir\coverage.xml", '--cov-fail-under=92')
            }
            Invoke-Python 'pytest' $pytestArgs
        }
        finally { Pop-Location }
    }

    if (-not $SkipBrowser) {
        $pwRoot = Join-Path $tempRoot 'aiol-playwright-1.56.1'
        $env:PLAYWRIGHT_CORE = Join-Path $pwRoot 'node_modules\playwright-core'
        if (-not (Test-Path -LiteralPath (Join-Path $env:PLAYWRIGHT_CORE 'package.json'))) {
            $ErrorActionPreference = 'Continue'
            npm install --no-save --prefix $pwRoot playwright-core@1.56.1
            $ErrorActionPreference = 'Stop'
            Assert-Exit 'Install playwright-core 1.56.1'
        }
        $env:PW_EXE = & node -e 'process.stdout.write(require(process.env.PLAYWRIGHT_CORE).chromium.executablePath())'
        Assert-Exit 'Locate Chromium via Playwright'
        if (-not (Test-Path -LiteralPath $env:PW_EXE -PathType Leaf)) {
            & node (Join-Path $env:PLAYWRIGHT_CORE 'cli.js') install chromium
            Assert-Exit 'Install Playwright Chromium'
            $env:PW_EXE = & node -e 'process.stdout.write(require(process.env.PLAYWRIGHT_CORE).chromium.executablePath())'
        }
        if (-not (Test-Path -LiteralPath $env:PW_EXE -PathType Leaf)) { throw "Chromium missing: $env:PW_EXE" }
        $shell = Join-Path $userLocal 'ms-playwright\chromium_headless_shell-1194\chrome-win\headless_shell.exe'
        if (Test-Path -LiteralPath $shell -PathType Leaf) { $env:PUPPETEER_EXECUTABLE_PATH = $shell }

        $tests = @(Select-String -Path (Join-Path $repo '.github\workflows\ci.yml') `
            -Pattern 'node ui-test-harness/e2e/[^ ]+\.js' | ForEach-Object { $_.Matches.Value.Substring(5) })
        $tests += @('ui-test-harness/e2e/knowledge-locale.js',
                    'ui-test-harness/e2e/product-locale.js',
                    'ui-test-harness/e2e/wallet-ledger-review.js')
        $tests = @($tests | Select-Object -Unique)
        foreach ($test in $tests) {
            if (-not (Test-Path -LiteralPath $test)) { throw "Browser script missing: $test" }
            Write-Host "[$(Get-Date -Format HH:mm:ss)] $test" -ForegroundColor Cyan
            $name = [IO.Path]::GetFileNameWithoutExtension($test)
            $ErrorActionPreference = 'Continue'
            & node $test 2>&1 | Tee-Object -FilePath (Join-Path $logDir "$name-browser.log")
            $exitCode = $LASTEXITCODE
            $ErrorActionPreference = 'Stop'
            if ($exitCode -ne 0) { throw "$test failed (exit $exitCode). Logs: $logDir" }
        }
        & node ui-test-harness/i18n-coverage.js --require `
            'screen-knowledge,screen-sources,screen-detail,screen-processing,screen-provenance,screen-add,screen-matrix,screen-coverage,screen-knowledge-detail,screen-ai-executions,screen-memory,screen-chat-settings,screen-ai-catalog,screen-ai-center,screen-chat,screen-visibility,screen-visibility-detail,screen-access,screen-products,screen-device-intel,screen-login,screen-signup,screen-login-code,screen-site-blog,screen-site-sections,screen-site-subscribers,screen-settings,screen-admin-users,screen-admin-user-detail,screen-admin-overview,screen-admin-orgs' `
            | Tee-Object -FilePath (Join-Path $logDir 'i18n.log')
        Assert-Exit 'Required translation coverage'
        $ErrorActionPreference = 'Continue'
        & npm test --prefix apps/shared 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'shared-client.log')
        $npmExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($npmExit -ne 0) { throw "Shared client tests failed (exit $npmExit). Logs: $logDir" }
        Assert-Exit 'Shared client unit tests'
        $ErrorActionPreference = 'Continue'
        & npm run check:sync --prefix apps/shared 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'design-sync.log')
        $npmExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($npmExit -ne 0) { throw "Design system sync failed (exit $npmExit). Logs: $logDir" }
        Assert-Exit 'Design system sync'
    }
    if (-not (Test-Path -LiteralPath $graphPython -PathType Leaf)) {
        throw "Graphify Python missing: $graphPython"
    }
    & $graphPython -B -u (Join-Path $repo 'scripts\test-graphify.py')
    Assert-Exit 'Graphify PDF and graph verification'
    Write-Host "ALL SELECTED CHECKS PASSED. Logs: $logDir" -ForegroundColor Green
}
finally {
    foreach ($key in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process')
    }
    if ($redisId) { docker --context desktop-linux stop $redisId | Out-Null }
    if ($pgId) { docker --context desktop-linux stop $pgId | Out-Null }
    Set-Location $originalLocation
    Write-Host "Validation logs: $logDir"
}
