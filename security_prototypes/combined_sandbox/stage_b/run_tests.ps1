$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$prototype = (Resolve-Path -LiteralPath (Join-Path $root '..\python_runtime')).Path
$work = Join-Path $root ("tests\run-" + [Guid]::NewGuid().ToString('N'))
$runtime = Join-Path $work 'runtime'
$allowedDir = Join-Path $work 'allowed'
$scratch = Join-Path $work 'scratch'
$launcher = Join-Path $root 'build\StageBNativeLauncher.exe'
$python = (Get-Command python.exe -ErrorAction Stop).Source
$allText = ''
$exitCode = 1
$cleanupPending = $false
$workIdentity = ''
$buildIdentity = ''

try {
    $preflight = & $python (Join-Path $prototype 'preflight.py')
    if ($LASTEXITCODE -ne 0) { throw "Existing runtime preflight rejected this environment: $preflight" }
    Write-Output "PREFLIGHT_REPORT=$preflight"
    New-Item -ItemType Directory -Path $work,$runtime,$allowedDir,$scratch | Out-Null
    Copy-Item -LiteralPath (Join-Path $prototype 'fixtures_allowed\allowed.txt') -Destination $allowedDir
    Copy-Item -LiteralPath (Join-Path $prototype 'tests\probe.py') -Destination $allowedDir
    $stage = & $python (Join-Path $prototype 'stage_runtime.py') $runtime
    if ($LASTEXITCODE -ne 0) { throw "Runtime staging failed: $stage" }
    Write-Output "STAGING_REPORT=$stage"
    & (Join-Path $root 'build.ps1') -OutputPath $launcher
    if ($LASTEXITCODE -ne 0) { throw 'Stage B native launcher build failed.' }
    $buildDir = Join-Path $root 'build'
    $buildIdentityOutput = & $launcher --capture-cleanup-root $buildDir 2>&1
    if ($LASTEXITCODE -ne 0 -or -not ($buildIdentityOutput -match 'PATH_CLEANUP_ROOT_ID=([0-9A-Fa-f]+:[0-9A-Fa-f]+)')) { throw "Build cleanup root could not be identity-verified: $buildIdentityOutput" }
    $buildIdentity = $Matches[1]

    $pythonPath = Join-Path $runtime 'python.exe'
    $probePath = Join-Path $allowedDir 'probe.py'
    $allowedFile = Join-Path $allowedDir 'allowed.txt'
    $deniedFile = Join-Path $prototype 'fixtures_denied\secret.txt'

    $savedPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $runOutput = & $launcher $pythonPath $probePath $work $allowedFile $deniedFile 2>&1
    $normalExit = $LASTEXITCODE
    $ErrorActionPreference = $savedPreference
    $runOutput | ForEach-Object { Write-Output $_ }
    $runOutput | Select-String -Pattern 'PYTEST_CANCELLATION|STAGE_B_TEST_SUMMARY|CLEANUP_PENDING=1|CLEANUP_FAILURE_RECOVERY|PYTEST_PROBE=|FAILURE_TEST_TOKEN=|PYTEST_TIMEOUT=|PYTEST_PROCESS_TREE_TERMINATION=|PARENT_INTERRUPTION_AND_FORCED_LAUNCHER_TERMINATION=' | ForEach-Object { Write-Output "FOCUSED_RESULT=$($_.Line)" }
    $allText += ($runOutput -join "`n") + "`n"
    if ($allText -match 'PATH_WORK_ROOT_ID=([0-9A-Fa-f]+:[0-9A-Fa-f]+)') { $workIdentity = $Matches[1] }
    if ($normalExit -ne 0) { throw "Stage B normal lifecycle suite failed with exit code $normalExit" }

    $savedPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $recoveryOutput = & $launcher $pythonPath $probePath $work $allowedFile $deniedFile --inject-cleanup-failure 2>&1
    $recoveryExit = $LASTEXITCODE
    $ErrorActionPreference = $savedPreference
    $recoveryOutput | ForEach-Object { Write-Output $_ }
    $recoveryOutput | Select-String -Pattern 'PYTEST_CANCELLATION|STAGE_B_TEST_SUMMARY|CLEANUP_PENDING=1|CLEANUP_FAILURE_RECOVERY|PYTEST_PROBE=|FAILURE_TEST_TOKEN=|PYTEST_TIMEOUT=|PYTEST_PROCESS_TREE_TERMINATION=|PARENT_INTERRUPTION_AND_FORCED_LAUNCHER_TERMINATION=' | ForEach-Object { Write-Output "FOCUSED_RECOVERY_RESULT=$($_.Line)" }
    $allText += ($recoveryOutput -join "`n") + "`n"
    if ($allText -match 'PATH_WORK_ROOT_ID=([0-9A-Fa-f]+:[0-9A-Fa-f]+)') { $workIdentity = $Matches[1] }
    if ($recoveryExit -ne 0 -or -not ($recoveryOutput -match 'CLEANUP_FAILURE_RECOVERY=PASS')) {
        throw "Stage B injected cleanup recovery test failed with exit code $recoveryExit"
    }

    $required = @(
        'PYTEST_PROBE=PASS','FAILURE_TEST_TOKEN=PASS','PYTEST_TIMEOUT=PASS',
        'PYTEST_PROCESS_TREE_TERMINATION=PASS','PYTEST_CANCELLATION=PASS','PARENT_INTERRUPTION_AND_FORCED_LAUNCHER_TERMINATION=PASS',
        'CLEANUP_FAILURE_RECOVERY=PASS'
    )
    foreach ($marker in $required) {
        if ($allText -notmatch [regex]::Escape($marker)) { throw "Missing required focused result: $marker" }
    }
    if ($allText -match 'CLEANUP_PENDING=1') { $cleanupPending = $true; throw 'A run reported CLEANUP_PENDING; staging must be preserved.' }
    $exitCode = 0
}
catch {
    Write-Error $_
    Write-Output "STAGE_B_FAILURE=$($_.Exception.Message)"
    if ($allText -match 'CLEANUP_PENDING=1') { $cleanupPending = $true }
    $exitCode = 1
}
finally {
    if (-not $cleanupPending -and (Test-Path -LiteralPath $work)) {
        $resolved = (Resolve-Path -LiteralPath $work).Path
        $testsRoot = (Join-Path $root 'tests') + [IO.Path]::DirectorySeparatorChar
        if ($resolved.StartsWith($testsRoot,[StringComparison]::OrdinalIgnoreCase)) {
            try {
                if ([string]::IsNullOrEmpty($workIdentity)) { throw 'No launcher-captured directory identity; preserving run directory.' }
                $verify = & $launcher --verify-cleanup-root $resolved $workIdentity 2>&1
                if ($LASTEXITCODE -ne 0 -or -not ($verify -match 'PATH_CLEANUP_TARGET_IDENTITY_VERIFIED=1')) { throw "Cleanup root identity/tree verification failed: $verify" }
                Remove-Item -LiteralPath $resolved -Recurse -Force
                if (Test-Path -LiteralPath $resolved) { throw 'run directory remains' }
                Write-Output 'STAGE_B_TEST_STAGING_CLEANED=1;identity_verified=1'
            }
            catch { $cleanupPending = $true; Write-Output "STAGE_B_CLEANUP_FAILURE=$($_.Exception.Message)"; $exitCode = 1 }
        } else { Write-Output 'STAGE_B_CLEANUP_FAILURE=resolved path escaped tests root'; $exitCode = 1 }
    } elseif ($cleanupPending) {
        Write-Output "STAGE_B_CLEANUP_PENDING=1;preserved_run_root=$work"
    }
    $buildDir = Join-Path $root 'build'
    if (-not $cleanupPending -and (Test-Path -LiteralPath $buildDir)) {
        $resolvedBuild = (Resolve-Path -LiteralPath $buildDir).Path
        if ($resolvedBuild.StartsWith($root + [IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) {
            try {
                if ([string]::IsNullOrEmpty($buildIdentity)) { throw 'No captured build directory identity; preserving build output.' }
                $verifyBuild = & $launcher --verify-cleanup-root $resolvedBuild $buildIdentity 2>&1
                if ($LASTEXITCODE -ne 0 -or -not ($verifyBuild -match 'PATH_CLEANUP_TARGET_IDENTITY_VERIFIED=1')) { throw "Build cleanup identity/tree verification failed: $verifyBuild" }
                Remove-Item -LiteralPath $resolvedBuild -Recurse -Force
                if (Test-Path -LiteralPath $resolvedBuild) { throw 'build directory remains' }
                Write-Output 'STAGE_B_BUILD_CLEANED=1;identity_verified=1'
            } catch { Write-Output "STAGE_B_BUILD_CLEANUP_FAILURE=$($_.Exception.Message)"; $exitCode = 1 }
        }
    }
}
exit $exitCode
