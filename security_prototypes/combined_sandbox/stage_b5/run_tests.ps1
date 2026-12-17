$ErrorActionPreference='Stop'
$stageRoot=(Resolve-Path -LiteralPath $PSScriptRoot).Path
$combinedRoot=(Resolve-Path -LiteralPath (Join-Path $stageRoot '..')).Path
$runRoot=Join-Path (Join-Path $stageRoot 'tests') ('run-'+[Guid]::NewGuid().ToString('N'))
$csc=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$package=Join-Path $combinedRoot 'stage_d\packages\lib\net45\Newtonsoft.Json.dll'
$expected='f0c07af0e84d4dd4da4bd7823ba4535bc0481b3bf623ed40b659b68147a6bb75'
$sources=@((Join-Path $stageRoot 'WindowsExecutionAdapter.cs'),(Join-Path $stageRoot 'tests\StageB5Tests.cs'),(Join-Path $combinedRoot 'stage_b2\BackendBroker.cs'),(Join-Path $combinedRoot 'stage_b3\NativePeer.cs'),(Join-Path $combinedRoot 'stage_b4\NativeBrokerHost.cs'),(Join-Path $combinedRoot 'stage_d\BoundedIpc.cs'),(Join-Path $combinedRoot 'stage_c1\PathIntegrity.cs'))
$exitCode=1;$preserve=$false
try {
    if(-not [Environment]::Is64BitProcess -or -not (Test-Path -LiteralPath $csc -PathType Leaf)){throw 'Existing x64 .NET Framework compiler unavailable; no installation/elevation will be attempted.'}
    if((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant() -cne $expected){throw 'Verified Newtonsoft.Json assembly hash mismatch.'}
    New-Item -ItemType Directory -Path $runRoot | Out-Null
    $local=Join-Path $runRoot 'Newtonsoft.Json.dll';Copy-Item -LiteralPath $package -Destination $local
    if((Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant() -cne $expected){throw 'Temporary assembly copy hash mismatch.'}
    $exe=Join-Path $runRoot 'StageB5Tests.exe'
    & $csc /nologo /target:exe /platform:x64 /optimize+ "/out:$exe" "/reference:$local" $sources
    if($LASTEXITCODE -ne 0){throw "Stage B.5 compile failed: $LASTEXITCODE"}
    $output=& $exe 2>&1;$testExit=$LASTEXITCODE;$output|ForEach-Object{Write-Output $_}
    if($testExit -ne 0 -or -not ($output -match 'STAGE_B5_SUMMARY=passed:\d+ failed:0 skipped:\d+ inconclusive:\d+')){throw "Stage B.5 focused tests failed: $testExit"}
    $exitCode=0
} catch { Write-Error $_;Write-Output "STAGE_B5_RUNNER_FAILURE=$($_.Exception.Message)" }
finally {
    if(Test-Path -LiteralPath $runRoot){try{
        $pathSource=Join-Path $combinedRoot 'stage_c1\PathIntegrity.cs';Add-Type -Path $pathSource -ErrorAction Stop
        $resolved=(Resolve-Path -LiteralPath $runRoot).Path;$prefix=(Join-Path $stageRoot 'tests')+[IO.Path]::DirectorySeparatorChar
        if(-not $resolved.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)){throw 'Resolved temporary fixture escaped the Stage B.5 tests root.'}
        $guard=[ForgeAISandboxStageC1.PathIntegrity]::CaptureTree($resolved);try{$identity=$guard.RootIdentity;$guard.VerifyUnchanged()}finally{$guard.Dispose()}
        [ForgeAISandboxStageC1.PathIntegrity]::VerifyCleanupTarget($resolved,$identity);Remove-Item -LiteralPath $resolved -Recurse -Force
        if(Test-Path -LiteralPath $resolved){throw 'Temporary fixture remains.'};Write-Output 'STAGE_B5_FIXTURES_CLEANED=1;identity_verified=1'
    }catch{$preserve=$true;$exitCode=1;Write-Output "STAGE_B5_CLEANUP_PENDING=1;preserved=$runRoot;reason=$($_.Exception.Message)"}}
}
if($preserve){exit 1};exit $exitCode
