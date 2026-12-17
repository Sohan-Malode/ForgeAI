$ErrorActionPreference = 'Stop'

$stageDRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$testsRoot = Join-Path $stageDRoot 'tests'
$runRoot = Join-Path $testsRoot ('run-' + [Guid]::NewGuid().ToString('N'))
$packagePath = Join-Path $stageDRoot 'packages\lib\net45\Newtonsoft.Json.dll'
$expectedAssemblyHash = 'f0c07af0e84d4dd4da4bd7823ba4535bc0481b3bf623ed40b659b68147a6bb75'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$pathIntegritySource = Join-Path $stageDRoot '..\stage_c1\PathIntegrity.cs'
$exitCode = 1
$preserveRunRoot = $false

try {
    if (-not [Environment]::Is64BitProcess -or -not (Test-Path -LiteralPath $csc -PathType Leaf)) {
        throw 'Stage D tests require the existing 64-bit .NET Framework C# compiler; no installation or elevation will be attempted.'
    }
    if (-not (Test-Path -LiteralPath $packagePath -PathType Leaf)) { throw 'Verified Newtonsoft.Json 13.0.4 net45 assembly is missing.' }
    $assemblyHash = (Get-FileHash -LiteralPath $packagePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($assemblyHash -cne $expectedAssemblyHash) { throw "Newtonsoft.Json assembly hash mismatch: $assemblyHash" }

    New-Item -ItemType Directory -Path $runRoot | Out-Null
    $localAssembly = Join-Path $runRoot 'Newtonsoft.Json.dll'
    Copy-Item -LiteralPath $packagePath -Destination $localAssembly
    if ((Get-FileHash -LiteralPath $localAssembly -Algorithm SHA256).Hash.ToLowerInvariant() -cne $expectedAssemblyHash) {
        throw 'Temporary Newtonsoft.Json test copy hash mismatch.'
    }

    $exe = Join-Path $runRoot 'StageDTests.exe'
    $source = Join-Path $stageDRoot 'BoundedIpc.cs'
    $testSource = Join-Path $testsRoot 'StageDTests.cs'
    & $csc /nologo /target:exe /platform:x64 /optimize+ "/out:$exe" "/reference:$localAssembly" $source $testSource $pathIntegritySource
    if ($LASTEXITCODE -ne 0) { throw "Stage D test compilation failed with exit code $LASTEXITCODE." }

    $output = & $exe 2>&1
    $testExit = $LASTEXITCODE
    $output | ForEach-Object { Write-Output $_ }
    if ($testExit -ne 0 -or -not ($output -match 'STAGE_D_SUMMARY=passed:\d+ failed:0 skipped:\d+ inconclusive:0')) {
        throw "Stage D focused tests failed with exit code $testExit."
    }
    $exitCode = 0
}
catch {
    Write-Error $_
    Write-Output "STAGE_D_TEST_RUNNER_FAILURE=$($_.Exception.Message)"
}
finally {
    if (Test-Path -LiteralPath $runRoot) {
        try {
            if (-not (Test-Path -LiteralPath $pathIntegritySource -PathType Leaf)) { throw 'Stage C.1 PathIntegrity source unavailable; preserving test artifacts.' }
            Add-Type -Path $pathIntegritySource -ErrorAction Stop
            $resolved = (Resolve-Path -LiteralPath $runRoot).Path
            $rootPrefix = $testsRoot + [IO.Path]::DirectorySeparatorChar
            if (-not $resolved.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw 'Resolved run root escaped the Stage D tests directory.' }
            $guard = [ForgeAISandboxStageC1.PathIntegrity]::CaptureTree($resolved)
            try {
                $identity = $guard.RootIdentity
                $guard.VerifyUnchanged()
            } finally { $guard.Dispose() }
            [ForgeAISandboxStageC1.PathIntegrity]::VerifyCleanupTarget($resolved, $identity)
            Remove-Item -LiteralPath $resolved -Recurse -Force
            if (Test-Path -LiteralPath $resolved) { throw 'Temporary Stage D test directory remains after cleanup.' }
            Write-Output 'STAGE_D_TEST_FIXTURES_CLEANED=1;path_identity_and_tree_verified=1'
        }
        catch {
            $preserveRunRoot = $true
            $exitCode = 1
            Write-Output "STAGE_D_CLEANUP_PENDING=1;preserved_run_root=$runRoot;reason=$($_.Exception.Message)"
        }
    }
}

if ($preserveRunRoot) { exit 1 }
exit $exitCode
