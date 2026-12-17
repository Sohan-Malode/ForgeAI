$ErrorActionPreference = 'Stop'
$stageRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$combinedRoot = (Resolve-Path -LiteralPath (Join-Path $stageRoot '..')).Path
$testRoot = Join-Path $stageRoot 'tests'
$runRoot = Join-Path $testRoot ('run-' + [Guid]::NewGuid().ToString('N'))
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$package = Join-Path $combinedRoot 'stage_d\packages\lib\net45\Newtonsoft.Json.dll'
$expectedPackageHash = 'f0c07af0e84d4dd4da4bd7823ba4535bc0481b3bf623ed40b659b68147a6bb75'
$stageD = Join-Path $combinedRoot 'stage_d\BoundedIpc.cs'
$pathSource = Join-Path $combinedRoot 'stage_c1\PathIntegrity.cs'
$preserve = $false
$exitCode = 1

try {
    if (-not [Environment]::Is64BitProcess -or -not (Test-Path -LiteralPath $csc -PathType Leaf)) { throw 'Existing x64 .NET Framework compiler unavailable; no installation/elevation will be attempted.' }
    if ((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant() -cne $expectedPackageHash) { throw 'Verified Newtonsoft.Json assembly hash mismatch.' }
    New-Item -ItemType Directory -Path $runRoot | Out-Null
    $localAssembly = Join-Path $runRoot 'Newtonsoft.Json.dll'
    Copy-Item -LiteralPath $package -Destination $localAssembly
    if ((Get-FileHash -LiteralPath $localAssembly -Algorithm SHA256).Hash.ToLowerInvariant() -cne $expectedPackageHash) { throw 'Temporary assembly copy failed hash verification.' }
    $exe = Join-Path $runRoot 'StageB2Tests.exe'
    $source = Join-Path $stageRoot 'BackendBroker.cs'
    $testSource = Join-Path $stageRoot 'tests\StageB2Tests.cs'
    & $csc /nologo /target:exe /platform:x64 /optimize+ "/out:$exe" "/reference:$localAssembly" $source $testSource $stageD $pathSource
    if ($LASTEXITCODE -ne 0) { throw "Stage B.2 test compilation failed with exit code $LASTEXITCODE." }
    $fixtureRoot = Join-Path $runRoot 'fixtures'
    $output = & $exe $fixtureRoot 2>&1
    $testExit = $LASTEXITCODE
    $output | ForEach-Object { Write-Output $_ }
    if ($testExit -ne 0 -or -not ($output -match 'STAGE_B2_SUMMARY=passed:\d+ failed:0 skipped:\d+ inconclusive:0')) { throw "Stage B.2 test suite failed with exit code $testExit." }
    $exitCode = 0
}
catch { Write-Error $_; Write-Output "STAGE_B2_RUNNER_FAILURE=$($_.Exception.Message)" }
finally {
    if (Test-Path -LiteralPath $runRoot) {
        try {
            if (-not (Test-Path -LiteralPath $pathSource -PathType Leaf)) { throw 'PathIntegrity source unavailable; preserving artifacts.' }
            Add-Type -Path $pathSource -ErrorAction Stop
            $resolved = (Resolve-Path -LiteralPath $runRoot).Path
            $prefix = $testRoot + [IO.Path]::DirectorySeparatorChar
            if (-not $resolved.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)) { throw 'Resolved fixture root escaped the Stage B.2 tests directory.' }
            $guard = [ForgeAISandboxStageC1.PathIntegrity]::CaptureTree($resolved)
            try { $identity = $guard.RootIdentity; $guard.VerifyUnchanged() } finally { $guard.Dispose() }
            [ForgeAISandboxStageC1.PathIntegrity]::VerifyCleanupTarget($resolved,$identity)
            Remove-Item -LiteralPath $resolved -Recurse -Force
            if (Test-Path -LiteralPath $resolved) { throw 'Stage B.2 temporary run directory remains.' }
            Write-Output 'STAGE_B2_FIXTURES_CLEANED=1;path_identity_and_tree_verified=1'
        } catch { $preserve=$true; $exitCode=1; Write-Output "STAGE_B2_CLEANUP_PENDING=1;preserved_run_root=$runRoot;reason=$($_.Exception.Message)" }
    }
}
if ($preserve) { exit 1 }
exit $exitCode
