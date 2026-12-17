$ErrorActionPreference = 'Stop'
$stageRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$testsRoot = Join-Path $stageRoot 'tests'
$combinedRoot = (Resolve-Path -LiteralPath (Join-Path $stageRoot '..')).Path
$runRoot = Join-Path $testsRoot ('run-' + [Guid]::NewGuid().ToString('N'))
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$package = Join-Path $combinedRoot 'stage_d\packages\lib\net45\Newtonsoft.Json.dll'
$expectedPackageHash = 'f0c07af0e84d4dd4da4bd7823ba4535bc0481b3bf623ed40b659b68147a6bb75'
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
    $exe = Join-Path $runRoot 'StageB4Tests.exe'
    $source = Join-Path $stageRoot 'NativeBrokerHost.cs'
    $testSource = Join-Path $stageRoot 'tests\NativeBrokerHostTests.cs'
    $stageB2 = Join-Path $combinedRoot 'stage_b2\BackendBroker.cs'
    $stageB3 = Join-Path $combinedRoot 'stage_b3\NativePeer.cs'
    $stageD = Join-Path $combinedRoot 'stage_d\BoundedIpc.cs'
    & $csc /nologo /target:exe /platform:x64 /optimize+ "/out:$exe" "/reference:$localAssembly" $source $testSource $stageB2 $stageB3 $stageD
    if ($LASTEXITCODE -ne 0) { throw "Stage B.4 test compilation failed with exit code $LASTEXITCODE." }
    $output = & $exe 2>&1
    $testExit = $LASTEXITCODE
    $output | ForEach-Object { Write-Output $_ }
    if ($testExit -ne 0 -or -not ($output -match 'STAGE_B4_SUMMARY=passed:\d+ failed:0 skipped:\d+ inconclusive:\d+')) { throw "Stage B.4 test suite failed with exit code $testExit." }
    $exitCode = 0
}
catch { Write-Error $_; Write-Output "STAGE_B4_RUNNER_FAILURE=$($_.Exception.Message)" }
finally {
    if (Test-Path -LiteralPath $runRoot) {
        try {
            if (-not (Test-Path -LiteralPath $pathSource -PathType Leaf)) { throw 'PathIntegrity source unavailable; preserving test artifacts.' }
            Add-Type -Path $pathSource -ErrorAction Stop
            $resolved = (Resolve-Path -LiteralPath $runRoot).Path
            $prefix = $testsRoot + [IO.Path]::DirectorySeparatorChar
            if (-not $resolved.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)) { throw 'Resolved test root escaped Stage B.4 tests directory.' }
            $guard = [ForgeAISandboxStageC1.PathIntegrity]::CaptureTree($resolved)
            try { $identity = $guard.RootIdentity; $guard.VerifyUnchanged() } finally { $guard.Dispose() }
            [ForgeAISandboxStageC1.PathIntegrity]::VerifyCleanupTarget($resolved,$identity)
            Remove-Item -LiteralPath $resolved -Recurse -Force
            if (Test-Path -LiteralPath $resolved) { throw 'Stage B.4 temporary test directory remains.' }
            Write-Output 'STAGE_B4_FIXTURES_CLEANED=1;path_identity_and_tree_verified=1'
        } catch { $preserve=$true; $exitCode=1; Write-Output "STAGE_B4_CLEANUP_PENDING=1;preserved_run_root=$runRoot;reason=$($_.Exception.Message)" }
    }
}
if ($preserve) { exit 1 }
exit $exitCode
