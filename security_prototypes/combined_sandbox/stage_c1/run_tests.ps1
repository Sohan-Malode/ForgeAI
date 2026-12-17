$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$testRoot = Join-Path $root 'tests'
$run = Join-Path $testRoot ('run-' + [Guid]::NewGuid().ToString('N'))
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exitCode = 1
try {
    if (-not [Environment]::Is64BitProcess -or -not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw 'A 64-bit .NET Framework 4.x C# compiler is required; no install or elevation will be attempted.' }
    New-Item -ItemType Directory -Path $run | Out-Null
    $exe = Join-Path $run 'PathIntegrityTests.exe'
    & $compiler /nologo /target:exe /platform:x64 /optimize+ "/out:$exe" (Join-Path $PSScriptRoot 'PathIntegrity.cs') (Join-Path $PSScriptRoot 'PathIntegrityTests.cs')
    if ($LASTEXITCODE -ne 0) { throw "Path integrity test compilation failed: $LASTEXITCODE" }
    $output = & $exe 2>&1
    $testExit = $LASTEXITCODE
    $output | ForEach-Object { Write-Output $_ }
    if ($testExit -ne 0 -or -not ($output -match 'PATH_INTEGRITY_SUMMARY=passed:\d+ failed:0 skipped:\d+ inconclusive:0')) { throw "Path integrity tests failed; exit=$testExit" }
    $exitCode = 0
}
catch { Write-Error $_; Write-Output "PATH_INTEGRITY_RUNNER_FAILURE=$($_.Exception.Message)" }
finally {
    if (Test-Path -LiteralPath $run) {
        $resolved = (Resolve-Path -LiteralPath $run).Path
        if (-not $resolved.StartsWith($testRoot + [IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) { throw 'Refusing cleanup outside the disposable Stage C.1 test root.' }
        $attrs = [IO.File]::GetAttributes($resolved)
        if (($attrs -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Refusing cleanup of a reparse-point test root.' }
        try { Remove-Item -LiteralPath $resolved -Recurse -Force; if (Test-Path -LiteralPath $resolved) { throw 'Temporary test directory remains.' }; Write-Output 'PATH_INTEGRITY_TEST_FIXTURES_CLEANED=1' }
        catch { Write-Output "PATH_INTEGRITY_TEST_CLEANUP_FAILURE=$($_.Exception.Message)"; $exitCode = 1 }
    }
}
exit $exitCode
