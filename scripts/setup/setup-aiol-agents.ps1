param(
    [switch]$InstallTools,
    [switch]$InstallSkills,
    [switch]$InstallClaudeMem,
    [switch]$CaptureBaseline,
    [switch]$VerifyBaseline,
    [switch]$ExportSkillBundle,
    [switch]$RestoreSkillBundle,
    [string]$BundlePath,
    [string]$ExpectedBundleSha256,
    [string]$GraphRoot,
    [string]$ContextRoot,
    [string]$GraphifyHome
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$manifestPath = Join-Path $PSScriptRoot 'aiol-agent-manifest.json'
$lockPath = Join-Path $PSScriptRoot 'aiol-agent-lock.json'
if (-not (Test-Path -LiteralPath $manifestPath)) { throw "Setup manifest is missing: $manifestPath" }
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$baseline = if (Test-Path -LiteralPath $lockPath) { Get-Content -LiteralPath $lockPath -Raw | ConvertFrom-Json } else { $null }
if ($baseline -and $baseline.kit_version -ne $manifest.kit_version -and -not $CaptureBaseline -and ($VerifyBaseline -or $ExportSkillBundle -or $RestoreSkillBundle)) {
    throw "Setup lock kit version $($baseline.kit_version) does not match manifest $($manifest.kit_version). Install or update tools first, then run -CaptureBaseline before verification or bundle operations."
}

if ($GraphifyHome) {
    $homePath = (Resolve-Path -LiteralPath $GraphifyHome).Path
    $cli = Join-Path $homePath 'Runtime\Application\Scripts\graphify.exe'
    if (-not (Test-Path -LiteralPath $cli -PathType Leaf)) {
        throw "Install the dedicated Graphify runtime with $($manifest.shared_graph.recovery) install --runtime first."
    }
    & $cli --version
    if ($LASTEXITCODE -ne 0) { throw 'Dedicated Graphify runtime verification failed.' }
    [Environment]::SetEnvironmentVariable($manifest.shared_graph.runtime_environment, $homePath, 'User')
    Set-Item -LiteralPath "Env:$($manifest.shared_graph.runtime_environment)" -Value $homePath
    if (-not ($GraphRoot -or $InstallTools -or $InstallSkills -or $InstallClaudeMem -or $CaptureBaseline -or $VerifyBaseline -or $ExportSkillBundle -or $RestoreSkillBundle)) { return }
}

if ($GraphRoot) {
    $graphCommand = Join-Path (Join-Path $PSScriptRoot '..\..') ($manifest.shared_graph.command -replace '/', '\')
    $resolvedRoot = (Resolve-Path -LiteralPath $GraphRoot).Path
    & python $graphCommand --root $resolvedRoot path
    if ($LASTEXITCODE -ne 0) { throw 'Publish or repair the shared graph before registering its location.' }
    if (-not $ContextRoot) { $ContextRoot = Join-Path $PSScriptRoot '..\..' }
    $resolvedContext = (Resolve-Path -LiteralPath $ContextRoot).Path
    foreach ($file in $manifest.shared_graph.context_files) {
        if (-not (Test-Path -LiteralPath (Join-Path $resolvedContext $file) -PathType Leaf)) {
            throw "Missing project context file: $file"
        }
    }
    [Environment]::SetEnvironmentVariable($manifest.shared_graph.context_environment, $resolvedContext, 'User')
    Set-Item -LiteralPath "Env:$($manifest.shared_graph.context_environment)" -Value $resolvedContext
    [Environment]::SetEnvironmentVariable($manifest.shared_graph.environment, $resolvedRoot, 'User')
    Set-Item -LiteralPath "Env:$($manifest.shared_graph.environment)" -Value $resolvedRoot
    Write-Host 'Shared graph registered. Start coding clients from a fresh process to pick up the environment.'
    if (-not ($InstallTools -or $InstallSkills -or $InstallClaudeMem -or $CaptureBaseline -or $VerifyBaseline -or $ExportSkillBundle -or $RestoreSkillBundle)) { return }
}

function Write-Section([string]$Title) {
    Write-Host "`n=== $Title ===" -ForegroundColor Cyan
}

function Find-Command([string]$Name) {
    if ($Name -eq 'graphify') {
        $registered = [Environment]::GetEnvironmentVariable($manifest.shared_graph.runtime_environment)
        if (-not $registered) { $registered = [Environment]::GetEnvironmentVariable($manifest.shared_graph.runtime_environment, 'User') }
        if ($registered) {
            $cli = Join-Path $registered 'Runtime\Application\Scripts\graphify.exe'
            if (Test-Path -LiteralPath $cli -PathType Leaf) { return Get-Command $cli }
        }
    }
    return Get-Command $Name -ErrorAction SilentlyContinue
}

function Invoke-CapturedCommand([string]$CommandPath,[string[]]$Arguments) {
    # Redirect native output through System.Diagnostics so Windows PowerShell
    # 5.1 does not promote harmless stderr warnings (for example Codex's
    # PATH-alias warning) into terminating NativeCommandError records.
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $isCmdShim = [IO.Path]::GetExtension($CommandPath) -ieq '.cmd'
    if ($isCmdShim) {
        $commandLine = '"' + $CommandPath + '"'
        foreach ($argument in $Arguments) {
            $quoted = '"' + ([string]$argument).Replace('"','\"') + '"'
            $commandLine += ' ' + $quoted
        }
        $start.FileName = $env:ComSpec
        $start.Arguments = '/d /s /c "' + $commandLine + '"'
    } else {
        $start.FileName = $CommandPath
        $quotedArguments = foreach ($argument in $Arguments) {
            '"' + ([string]$argument).Replace('"','\"') + '"'
        }
        $start.Arguments = ($quotedArguments -join ' ')
    }
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $start
    try {
        if (-not $process.Start()) { throw "Could not start command: $CommandPath" }
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $process.WaitForExit()
        $stdout = $stdoutTask.Result
        $stderr = $stderrTask.Result
        $combined = @($stdout.Trim(),$stderr.Trim()) | Where-Object { $_ }
        return [pscustomobject]@{ exit_code=$process.ExitCode; output=($combined -join "`n") }
    } finally {
        $process.Dispose()
    }
}

function Get-LockedVersion([string]$Key) {
    if (-not $baseline) { return $null }
    $locked = $baseline.tools | Where-Object { $_.key -eq $Key } | Select-Object -First 1
    if ($locked) { return [string]$locked.version }
    return $null
}

function Get-CurrentInventory {
    $tools = @()
    foreach ($check in $manifest.version_checks) {
        if ($check.source -eq 'windows-uninstall-registry') {
            $registryPaths = @(
                'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
                'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
            )
            $entry = Get-ItemProperty -Path $registryPaths -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -eq $check.display_name } | Select-Object -First 1
            if ($entry) { $tools += [pscustomobject]@{ key=$check.key; command='registry'; status='found'; version=[string]$entry.DisplayVersion; output=[string]$entry.DisplayName } }
            else { $tools += [pscustomobject]@{ key=$check.key; command='registry'; status='missing'; version=$null; output=$null } }
            continue
        }
        if ($check.source -eq 'claude-mem-plugin-cache') {
            $cachePath = Join-Path $HOME '.claude\plugins\cache\thedotmack\claude-mem'
            $installed = @()
            if (Test-Path -LiteralPath $cachePath) {
                $installed = @(Get-ChildItem -LiteralPath $cachePath -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } | Sort-Object { [version]$_.Name } -Descending)
            }
            if ($installed.Count) { $tools += [pscustomobject]@{ key=$check.key; command='plugin-cache'; status='found'; version=$installed[0].Name; output=$installed[0].Name } }
            else { $tools += [pscustomobject]@{ key=$check.key; command='plugin-cache'; status='missing'; version=$null; output=$null } }
            continue
        }
        # Prefer Windows command shims over PowerShell wrapper scripts. Some
        # npm-generated .ps1 shims turn a child process's stderr into a
        # terminating NativeCommandError under Windows PowerShell 5.1, which
        # can abort baseline capture even when the CLI itself is installed.
        $commandName = if ($check.command -in @('npm','npx','playwright-cli')) { "$($check.command).cmd" } else { $check.command }
        $cmd = Find-Command $commandName
        if (-not $cmd) {
            $tools += [pscustomobject]@{ key=$check.key; command=$check.command; status='missing'; version=$null; output=$null }
            continue
        }
        $commandPath = $cmd.Source
        if ([IO.Path]::GetExtension($commandPath) -ieq '.ps1') {
            $cmdShim = [IO.Path]::ChangeExtension($commandPath,'.cmd')
            if (Test-Path -LiteralPath $cmdShim -PathType Leaf) { $commandPath = $cmdShim }
        }
        $cmdArgs = [string[]]$check.args
        $commandResult = Invoke-CapturedCommand $commandPath $cmdArgs
        $raw = [string]$commandResult.output
        if ($commandResult.exit_code -ne 0) {
            $tools += [pscustomobject]@{ key=$check.key; command=$check.command; status='missing'; version=$null; output=$null }
            continue
        }
        $version = $raw
        if ($raw -match '(\d+\.\d+(?:\.\d+)?(?:[-+][A-Za-z0-9.-]+)?)') { $version = $Matches[1] }
        $safeOutput = $raw
        if ($HOME) { $safeOutput = $safeOutput -replace [regex]::Escape([string]$HOME), '<USERPROFILE>' }
        $safeOutput = [regex]::Replace($safeOutput,'(?i)C:(?:\\+|/+)Users(?:\\+|/+)[^\\/\r\n"]+','C:\Users\<USER>')
        $tools += [pscustomobject]@{ key=$check.key; command=$check.command; status='found'; version=$version; output=$safeOutput }
    }

    $skills = @()
    foreach ($root in $manifest.skill_roots) {
        $rootPath = Join-Path $HOME ($root.relative_path -replace '/', '\')
        if (-not (Test-Path -LiteralPath $rootPath)) { continue }
        foreach ($skillDirectory in Get-ChildItem -LiteralPath $rootPath -Directory -Force -ErrorAction SilentlyContinue) {
            $manifestFile = Join-Path $skillDirectory.FullName 'SKILL.md'
            if (-not (Test-Path -LiteralPath $manifestFile -PathType Leaf)) { continue }
            $skillDir = $skillDirectory.FullName
            $fileHashes = @()
            foreach ($file in Get-ChildItem -LiteralPath $skillDir -File -Recurse -ErrorAction SilentlyContinue) {
                $relative = $file.FullName.Substring($skillDir.Length).TrimStart('\')
                $segments = $relative -split '\\'
                if (@($segments | Where-Object { $manifest.skill_exclude_directories -contains $_ }).Count -gt 0) { continue }
                $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                $fileHashes += [pscustomobject]@{ path=$relative; sha256=$hash }
            }
            $skillName = Split-Path -Leaf $skillDir
            $skills += [pscustomobject]@{ agent=$root.agent; name=$skillName; files=@($fileHashes | Sort-Object path) }
        }
    }
    $assets = @()
    $projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    foreach ($asset in $manifest.portable_project_assets) {
        $assetPath = Join-Path $projectRoot ($asset.source_path -replace '/', '\')
        if (-not (Test-Path -LiteralPath $assetPath)) { $assets += [pscustomobject]@{ id=$asset.id; status='missing'; sha256=$null; source_commit=$null }; continue }
        $exclude = [string[]]$asset.exclude_directories
        $commit = $null
        if (Test-Path -LiteralPath (Join-Path $assetPath '.git')) { $commit = (& git -C $assetPath rev-parse HEAD 2>$null | Out-String).Trim() }
        $assets += [pscustomobject]@{ id=$asset.id; status='found'; sha256=(Get-DirectoryFingerprint $assetPath $exclude); source_commit=$commit }
    }
    return [pscustomobject]@{ schema_version=1; kit_version=$manifest.kit_version; captured_utc=(Get-Date).ToUniversalTime().ToString('o'); tools=$tools; skills=@($skills | Sort-Object agent,name); assets=@($assets | Sort-Object id) }
}

function Get-DirectoryFingerprint([string]$Path,[string[]]$ExcludeDirectories=@()) {
    if (-not $ExcludeDirectories -or $ExcludeDirectories.Count -eq 0) { $ExcludeDirectories = [string[]]$manifest.skill_exclude_directories }
    $rows = @()
    foreach ($file in Get-ChildItem -LiteralPath $Path -File -Recurse -Force) {
        $relative = $file.FullName.Substring($Path.Length).TrimStart('\')
        $segments = $relative -split '\\'
        if (@($segments | Where-Object { $ExcludeDirectories -contains $_ }).Count -gt 0) { continue }
        $digest = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $rows += "$relative`0$digest"
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes(($rows | Sort-Object) -join "`n")
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Assert-SkillBundleSafe([string]$Path) {
    $blockedNames = @('auth.json','credentials.json','settings.local.json','hooks.json','config.toml','id_rsa','id_ed25519')
    foreach ($file in Get-ChildItem -LiteralPath $Path -File -Recurse -Force) {
        if ($blockedNames -contains $file.Name.ToLowerInvariant() -or $file.Name -match '^\.env(?:\.|$)') {
            throw "Refusing to bundle a sensitive or machine-specific file: $($file.Name)"
        }
        if ($file.Extension -notmatch '^\.(png|jpe?g|gif|webp|ico|pdf|zip|gz|woff2?|ttf|eot|mp4|mp3|wasm|exe|dll)$' -and $file.Length -lt 5242880) {
            $content = [IO.File]::ReadAllText($file.FullName)
            if ($content -match '(?i)(sk-ant-[A-Za-z0-9_-]{16,}|sk-proj-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{16,}|(?:api[_-]?key|secret|token|password)\s*[:=]\s*["'']([A-Za-z0-9_./+=-]{24,})["''])') {
                throw "Refusing to bundle a file that appears to contain a credential: $($file.Name)"
            }
        }
    }
}

function Export-SkillBundle([string]$TargetPath) {
    if (-not $TargetPath) { throw 'Pass -BundlePath with -ExportSkillBundle.' }
    if (-not $baseline) { throw 'Run -CaptureBaseline first. The lock is required to bind the archive checksum to the setup kit.' }
    $absoluteTarget = [IO.Path]::GetFullPath($TargetPath)
    $projectRootPath = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')).TrimEnd('\') + '\'
    if ($absoluteTarget.StartsWith($projectRootPath,[StringComparison]::OrdinalIgnoreCase)) { throw 'Store the skill bundle outside the Git repository, on private encrypted storage.' }
    $parent = Split-Path -Parent $absoluteTarget
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    if (Test-Path -LiteralPath $absoluteTarget) { throw "Bundle already exists; choose a new path: $absoluteTarget" }
    # Keep the staging path short: deeply nested agent-router references can
    # exceed the classic Windows MAX_PATH limit when staged below a packaged
    # PowerShell TEMP directory.
    $projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')).TrimEnd('\')
    $stage = Join-Path $projectRoot ('.ab-' + [guid]::NewGuid().ToString('N').Substring(0,8))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $inventory = @()
        foreach ($root in $manifest.skill_roots) {
            $source = Join-Path $HOME ($root.relative_path -replace '/', '\')
            if (-not (Test-Path -LiteralPath $source)) { continue }
            foreach ($skillDir in Get-ChildItem -LiteralPath $source -Directory -Force) {
                if (-not (Test-Path -LiteralPath (Join-Path $skillDir.FullName 'SKILL.md'))) { continue }
                $destination = Join-Path (Join-Path $stage ($root.relative_path -replace '/', '\')) $skillDir.Name
                New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
                foreach ($file in Get-ChildItem -LiteralPath $skillDir.FullName -File -Recurse -Force) {
                    $relative = $file.FullName.Substring($skillDir.FullName.Length).TrimStart('\')
                    $segments = $relative -split '\\'
                    if (@($segments | Where-Object { $manifest.skill_exclude_directories -contains $_ }).Count -gt 0) { continue }
                    $outFile = Join-Path $destination $relative
                    New-Item -ItemType Directory -Path (Split-Path -Parent $outFile) -Force | Out-Null
                    Copy-Item -LiteralPath $file.FullName -Destination $outFile
                }
                Assert-SkillBundleSafe $destination
                $inventory += [pscustomobject]@{ agent=$root.agent; name=$skillDir.Name; relative_path=(Join-Path ($root.relative_path -replace '/', '\') $skillDir.Name); sha256=(Get-DirectoryFingerprint $destination) }
            }
        }
        $assets = @()
        $projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
        foreach ($asset in $manifest.portable_project_assets) {
            $source = Join-Path $projectRoot ($asset.source_path -replace '/', '\')
            $expected = Join-Path $source ($asset.expected_file -replace '/', '\')
            if (-not (Test-Path -LiteralPath $expected)) { throw "Required portable asset file missing: $expected" }
            $destination = Join-Path $stage ($asset.archive_path -replace '/', '\')
            New-Item -ItemType Directory -Path $destination -Force | Out-Null
            $exclude = [string[]]$asset.exclude_directories
            foreach ($file in Get-ChildItem -LiteralPath $source -File -Recurse -Force) {
                $relative = $file.FullName.Substring($source.Length).TrimStart('\')
                $segments = $relative -split '\\'
                if (@($segments | Where-Object { $exclude -contains $_ }).Count -gt 0) { continue }
                $outFile = Join-Path $destination $relative
                New-Item -ItemType Directory -Path (Split-Path -Parent $outFile) -Force | Out-Null
                Copy-Item -LiteralPath $file.FullName -Destination $outFile
            }
            Assert-SkillBundleSafe $destination
            $commit = (& git -C $source rev-parse HEAD 2>$null | Out-String).Trim()
            $assets += [pscustomobject]@{ id=$asset.id; relative_path=$asset.archive_path; restore_path=$asset.restore_path; source_repository=$asset.repository; source_commit=$commit; excluded_directories=$exclude; sha256=(Get-DirectoryFingerprint $destination) }
        }
        $bundleManifest = [pscustomobject]@{ schema_version=1; kit_version=$manifest.kit_version; created_utc=(Get-Date).ToUniversalTime().ToString('o'); skills=@($inventory | Sort-Object agent,name); assets=@($assets | Sort-Object id) }
        Set-Content -LiteralPath (Join-Path $stage 'bundle-manifest.json') -Value ($bundleManifest | ConvertTo-Json -Depth 8) -Encoding UTF8
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::CreateFromDirectory($stage,$absoluteTarget,[IO.Compression.CompressionLevel]::Optimal,$false)
        $bundleHash = (Get-FileHash -LiteralPath $absoluteTarget -Algorithm SHA256).Hash.ToLowerInvariant()
        $baseline | Add-Member -NotePropertyName bundle_sha256 -NotePropertyValue $bundleHash -Force
        Set-Content -LiteralPath $lockPath -Value ($baseline | ConvertTo-Json -Depth 14) -Encoding UTF8
        Write-Host "Skill bundle created: $absoluteTarget"
        Write-Host "SHA-256: $bundleHash"
        Write-Host 'This archive contains agent skill folders and the local router tree; it excludes credentials and the router .git history.'
    } finally {
        $stageRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')).TrimEnd('\') + '\'
        $stageFull = [IO.Path]::GetFullPath($stage)
        if ($stageFull.StartsWith($stageRoot,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $stageFull) -match '^\.ab-[0-9a-f]{8}$') {
            Remove-Item -LiteralPath $stageFull -Recurse -Force
        }
    }
}

function Restore-SkillBundle([string]$SourcePath) {
    if (-not $SourcePath -or -not (Test-Path -LiteralPath $SourcePath -PathType Leaf)) { throw 'Pass an existing -BundlePath with -RestoreSkillBundle.' }
    if (-not $baseline -or -not $baseline.bundle_sha256) { throw 'The setup lock or its bundle SHA-256 is missing. Restore the matching lock from the source laptop first.' }
    $expected = if ($ExpectedBundleSha256) { $ExpectedBundleSha256.ToLowerInvariant() } else { ([string]$baseline.bundle_sha256).ToLowerInvariant() }
    if ($expected -notmatch '^[0-9a-f]{64}$') { throw 'Expected bundle checksum must be a 64-character SHA-256 hex string.' }
    $actualBundleHash = (Get-FileHash -LiteralPath $SourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualBundleHash -ne $expected) { throw 'Skill bundle SHA-256 does not match the source-laptop lock.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $absoluteSource = [IO.Path]::GetFullPath($SourcePath)
    $projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')).TrimEnd('\')
    $stage = Join-Path $projectRoot ('.ar-' + [guid]::NewGuid().ToString('N').Substring(0,8))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $archive = [IO.Compression.ZipFile]::OpenRead($absoluteSource)
        try {
            if ($archive.Entries.Count -gt 5000) { throw 'Bundle contains too many archive entries.' }
            $uncompressedBytes = ($archive.Entries | Measure-Object Length -Sum).Sum
            if ($uncompressedBytes -gt 268435456) { throw 'Bundle exceeds the 256 MiB extraction limit.' }
            $stagePrefix = [IO.Path]::GetFullPath($stage).TrimEnd('\') + '\'
            foreach ($entry in $archive.Entries) {
                $entryTarget = [IO.Path]::GetFullPath((Join-Path $stage ($entry.FullName -replace '/', '\')))
                if (-not $entryTarget.StartsWith($stagePrefix,[StringComparison]::OrdinalIgnoreCase)) { throw 'Bundle has an unsafe path entry.' }
            }
        } finally { $archive.Dispose() }
        [IO.Compression.ZipFile]::ExtractToDirectory($absoluteSource,$stage)
        $bundleManifestPath = Join-Path $stage 'bundle-manifest.json'
        if (-not (Test-Path -LiteralPath $bundleManifestPath)) { throw 'Bundle manifest is missing.' }
        $bundle = Get-Content -LiteralPath $bundleManifestPath -Raw | ConvertFrom-Json
        if ($bundle.schema_version -ne 1) { throw "Unsupported skill bundle schema: $($bundle.schema_version)" }
        foreach ($skill in $bundle.skills) {
            $source = Join-Path $stage $skill.relative_path
            if (-not (Test-Path -LiteralPath $source) -or (Get-DirectoryFingerprint $source) -ne $skill.sha256) {
                throw "Skill bundle fingerprint mismatch: $($skill.name) ($($skill.agent))"
            }
            Assert-SkillBundleSafe $source
            $destination = Join-Path $HOME $skill.relative_path
            if (Test-Path -LiteralPath $destination) {
                if ((Get-DirectoryFingerprint $destination) -ne $skill.sha256) { throw "Existing skill differs; nothing was overwritten: $($skill.name) at $destination" }
            }
        }
        $projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
        foreach ($asset in $bundle.assets) {
            $source = Join-Path $stage $asset.relative_path
            $excluded = [string[]]$asset.excluded_directories
            if (-not (Test-Path -LiteralPath $source) -or (Get-DirectoryFingerprint $source $excluded) -ne $asset.sha256) {
                throw "Project asset fingerprint mismatch: $($asset.id)"
            }
            Assert-SkillBundleSafe $source
            $destination = Join-Path $projectRoot $asset.restore_path
            if (Test-Path -LiteralPath $destination) {
                if ((Get-DirectoryFingerprint $destination $excluded) -ne $asset.sha256) { throw "Existing project asset differs; nothing was overwritten: $destination" }
            }
        }
        foreach ($skill in $bundle.skills) {
            $source = Join-Path $stage $skill.relative_path
            $destination = Join-Path $HOME $skill.relative_path
            if (Test-Path -LiteralPath $destination) {
                Write-Host "Already present and identical: $($skill.name) [$($skill.agent)]"
            } else {
                New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
                Copy-Item -LiteralPath $source -Destination $destination -Recurse
                Write-Host "Restored: $($skill.name) [$($skill.agent)]"
            }
        }
        foreach ($asset in $bundle.assets) {
            $source = Join-Path $stage $asset.relative_path
            $destination = Join-Path $projectRoot $asset.restore_path
            if (Test-Path -LiteralPath $destination) {
                Write-Host "Project asset already present and identical: $($asset.id)"
            } else {
                New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
                Copy-Item -LiteralPath $source -Destination $destination -Recurse
                Write-Host "Restored project asset: $($asset.id)"
            }
        }
        Write-Host 'Skill restore complete. Restart Codex and Claude Code, then run -VerifyBaseline.'
    } finally {
        $stageRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')).TrimEnd('\') + '\'
        $stageFull = [IO.Path]::GetFullPath($stage)
        if ($stageFull.StartsWith($stageRoot,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $stageFull) -match '^\.ar-[0-9a-f]{8}$') {
            Remove-Item -LiteralPath $stageFull -Recurse -Force
        }
    }
}

Write-Section 'AIOL agent setup audit'
Write-Host "PowerShell: $($PSVersionTable.PSVersion)"
Write-Host "Repository: $((Get-Location).Path)"

if ($InstallTools) {
    Write-Section 'Install prerequisites and coding agents'
    foreach ($package in $manifest.package_managers.winget) {
        $cmdArgs = @('install','--id',$package.id,'--exact','--accept-package-agreements','--accept-source-agreements')
        $version = Get-LockedVersion $package.version_key
        if ($version) { $cmdArgs += @('--version',$version) }
        if (-not (Find-Command 'winget')) { throw 'winget is required. Install App Installer, reopen PowerShell, and retry.' }
        & winget @cmdArgs
        if ($LASTEXITCODE -ne 0) { throw "winget failed for $($package.id), locked version '$version' (exit $LASTEXITCODE)" }
    }
    foreach ($package in $manifest.package_managers.npm_global) {
        if (-not (Find-Command 'npm')) { Write-Warning 'npm is not visible. Reopen PowerShell and rerun -InstallTools.'; break }
        $version = Get-LockedVersion $package.version_key
        $spec = if ($version) { "$($package.package)@$version" } else { $package.package }
        & npm.cmd install --global $spec
        if ($LASTEXITCODE -ne 0) { throw "npm install failed for $spec (exit $LASTEXITCODE)" }
    }
    foreach ($package in $manifest.package_managers.uv_tools) {
        if (-not (Find-Command 'uv')) { Write-Warning 'uv is not visible. Reopen PowerShell and rerun -InstallTools.'; break }
        $version = Get-LockedVersion $package.version_key
        $spec = if ($version) { "$($package.package)==$version" } else { $package.package }
        & uv tool install $spec
        if ($LASTEXITCODE -ne 0) { throw "uv tool install failed for $spec (exit $LASTEXITCODE)" }
    }
}

if ($InstallSkills) {
    Write-Section 'Install skills for Codex and Claude Code'
    if (-not (Find-Command 'node')) { throw 'Node.js is required. Install Node.js 22.20+ and reopen PowerShell.' }
    if (-not (Find-Command 'npx.cmd')) { throw 'npx.cmd is required. Reopen PowerShell after installing Node.js.' }
    $nodeVersionText = (& node --version).Trim().TrimStart('v')
    $nodeVersion = [version]$nodeVersionText
    if ($nodeVersion -lt [version]'22.20') { throw "Node.js 22.20+ is required by the Skills CLI; found $nodeVersionText" }
    $skillsVersion = [string]$manifest.skill_cli.version
    if ($skillsVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'The Skills CLI version must be pinned as an exact semver in the manifest.' }
    $skillsPackage = "$($manifest.skill_cli.package)@$skillsVersion"
    foreach ($item in $manifest.skill_sources) {
        if ([string]$item.ref -notmatch '^[0-9a-f]{40}$') {
            throw "Skill source $($item.repo) must have a pinned 40-character commit in the manifest."
        }
        $source = "$($item.repo)@$($item.ref)"
        $arguments = @('--yes',$skillsPackage,'add',$source,'--global','--agent','codex','claude-code','--yes')
        foreach ($skill in $item.skills) { $arguments += @('--skill',$skill) }
        & npx.cmd @arguments
        if ($LASTEXITCODE -ne 0) { throw "Skill installation failed for $source (exit $LASTEXITCODE)" }
    }
    foreach ($installer in $manifest.skill_installers) {
        $cmd = Find-Command $installer.command
        if (-not $cmd) { throw "Required skill installer command missing: $($installer.command)" }
        $cmdArgs = [string[]]$installer.args
        & $cmd.Source @cmdArgs
        if ($LASTEXITCODE -ne 0) { throw "$($installer.name) failed (exit $LASTEXITCODE)" }
    }
    Write-Host 'Restart Codex and Claude Code, then inspect their skill lists.'
}

if ($InstallClaudeMem) {
    Write-Section 'Install Claude-Mem (optional)'
    if (-not (Find-Command 'bun')) {
        Write-Warning 'Bun is required. Run -InstallTools, open a new PowerShell, then rerun -InstallClaudeMem.'
    } elseif (Find-Command 'npx') {
        $claudeMemVersion = Get-LockedVersion 'claude-mem'
        $claudeMemPackage = if ($claudeMemVersion) { "claude-mem@$claudeMemVersion" } else { 'claude-mem' }
        & npx.cmd --yes $claudeMemPackage install
        if ($LASTEXITCODE -ne 0) { throw "claude-mem install failed (exit $LASTEXITCODE)" }
        & npx.cmd --yes $claudeMemPackage repair
        if ($LASTEXITCODE -ne 0) { throw "claude-mem repair failed (exit $LASTEXITCODE)" }
        $launcher = Find-Command 'claude-mem'
        if (-not $launcher) { throw 'Claude-Mem launcher is missing after install/repair.' }
        & $launcher.Source start
        if ($LASTEXITCODE -ne 0) { throw "claude-mem worker start failed (exit $LASTEXITCODE)" }
        $doctorOutput = (& npx.cmd --yes $claudeMemPackage doctor 2>&1 | Out-String)
        Write-Host $doctorOutput
        if ($LASTEXITCODE -ne 0 -or $doctorOutput -notmatch 'Worker daemon\s+healthy') { throw 'Claude-Mem doctor did not confirm a healthy worker.' }
    } elseif (Find-Command 'bun') {
        Write-Warning 'Node/npm is required. Reopen PowerShell after installing Node.js, then rerun -InstallClaudeMem.'
    }
}

if ($CaptureBaseline) {
    Write-Section 'Capture portable tool and skill baseline'
    $current = Get-CurrentInventory
    $json = $current | ConvertTo-Json -Depth 12
    Set-Content -LiteralPath $lockPath -Value $json -Encoding UTF8
    Write-Host "Baseline lock written: $lockPath"
    Write-Host 'Review and commit this lock with the manifest. It contains versions and hashes only, not settings or credentials.'
}

if ($ExportSkillBundle) { Export-SkillBundle $BundlePath }
if ($RestoreSkillBundle) { Restore-SkillBundle $BundlePath }

if ($VerifyBaseline) {
    Write-Section 'Verify against captured baseline'
    if (-not $baseline) { throw "Baseline lock missing: run -CaptureBaseline on the source laptop first." }
    if ($baseline.kit_version -ne $manifest.kit_version) { throw 'Manifest changed since baseline capture; refresh and review the lock.' }
    $current = Get-CurrentInventory
    $differences = @()
    foreach ($expected in $baseline.tools) {
        $actual = $current.tools | Where-Object { $_.key -eq $expected.key } | Select-Object -First 1
        if (-not $actual -or $actual.version -ne $expected.version -or $actual.status -ne $expected.status) {
            $got = if ($actual) { $actual.version } else { 'missing' }
            $differences += "tool $($expected.key): expected $($expected.version), found $got"
        }
    }
    $expectedSkills = @($baseline.skills | ConvertTo-Json -Depth 12 -Compress)
    $actualSkills = @($current.skills | ConvertTo-Json -Depth 12 -Compress)
    if (($expectedSkills -join '') -ne ($actualSkills -join '')) { $differences += 'skill files or SHA-256 fingerprints differ from captured baseline' }
        foreach ($expectedAsset in $baseline.assets) {
            $actualAsset = $current.assets | Where-Object { $_.id -eq $expectedAsset.id } | Select-Object -First 1
            if (-not $actualAsset -or $actualAsset.status -ne $expectedAsset.status -or $actualAsset.sha256 -ne $expectedAsset.sha256) {
                $differences += "portable project asset differs: $($expectedAsset.id)"
                continue
            }
            if ($expectedAsset.source_commit -and $actualAsset.source_commit -and $actualAsset.source_commit -ne $expectedAsset.source_commit) {
                $differences += "portable project asset source commit differs: $($expectedAsset.id)"
            }
        }
    if ($differences.Count) { throw ($differences -join [Environment]::NewLine) }
    Write-Host 'PASS: versions and installed skill file hashes match the captured baseline.'
}

Write-Section 'Installed command versions'
$inventory = Get-CurrentInventory
foreach ($entry in $inventory.tools) {
    if ($entry.status -eq 'missing') { Write-Host ("MISSING  {0}" -f $entry.key) -ForegroundColor DarkYellow }
    else { Write-Host ("FOUND    {0}: {1}" -f $entry.key, $entry.output) }
}

Write-Section 'Next checks'
Write-Host 'Sign in separately in Codex and Claude Code. Never copy session/token files from another machine.'
Write-Host 'For AIOL continuity, read docs/ai-context/PROJECT_CURSOR.md and verify live Git status.'
