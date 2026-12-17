$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$python = (Get-Command python.exe -ErrorAction Stop).Source
$work = Join-Path $root ("tests\run-" + [Guid]::NewGuid().ToString('N'))
$runtime = Join-Path $work 'runtime'
$allowedDir = Join-Path $work 'allowed'
$scratch = Join-Path $work 'scratch'
$denied = Join-Path $root 'fixtures_denied\secret.txt'
$buildDir = Join-Path $root 'build'
$exe = Join-Path $buildDir 'PythonRuntimeLauncher.exe'
$code = 2
try {
    $preflight = & $python "$root\preflight.py"
    if ($LASTEXITCODE -ne 0) { throw "Preflight rejected this environment: $preflight" }
    Write-Output "PREFLIGHT_REPORT=$preflight"
    New-Item -ItemType Directory -Path $work,$runtime,$allowedDir,$scratch | Out-Null
    Copy-Item -LiteralPath "$root\fixtures_allowed\allowed.txt" -Destination $allowedDir
    $stage = & $python "$root\stage_runtime.py" $runtime
    if ($LASTEXITCODE -ne 0) { throw "Runtime staging failed: $stage" }
    Write-Output "STAGING_REPORT=$stage"
    Copy-Item -LiteralPath "$root\tests\probe.py" -Destination $allowedDir
    & "$root\build.ps1" -OutputPath $exe
    if ($LASTEXITCODE -ne 0) { throw 'Native launcher build failed.' }
    & $exe (Join-Path $runtime 'python.exe') (Join-Path $allowedDir 'probe.py') $work (Join-Path $allowedDir 'allowed.txt') $denied
    $code = $LASTEXITCODE
}
catch { Write-Error $_; $code = 2 }
finally {
    if (Test-Path -LiteralPath $work) {
        $resolved = (Resolve-Path -LiteralPath $work).Path
        if ($resolved.StartsWith((Join-Path $root 'tests') + [IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) {
            try { Remove-Item -LiteralPath $resolved -Recurse -Force; Write-Output 'STAGED_RUNTIME_AND_TEST_FILES_CLEANED=1' }
            catch { Write-Output "CLEANUP_FAILURE=$($_.Exception.Message)"; $code = 1 }
        } else { Write-Output 'CLEANUP_FAILURE=Resolved test root escaped tests directory'; $code = 1 }
    }
    if (Test-Path -LiteralPath $buildDir) {
        $resolvedBuild=(Resolve-Path -LiteralPath $buildDir).Path
        if($resolvedBuild.StartsWith($root + [IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) { Remove-Item -LiteralPath $resolvedBuild -Recurse -Force; Write-Output 'BUILD_CLEANED=1' }
    }
}
exit $code
