$ErrorActionPreference = 'Stop'
$buildDirectory = Join-Path $PSScriptRoot 'build'
$exe = Join-Path $buildDirectory 'JobObjectPrototype.exe'
$testExit = 2

try {
    if ($PSVersionTable.PSVersion -lt [Version]'5.1') {
        throw "Windows PowerShell 5.1 or newer is required; detected $($PSVersionTable.PSVersion)."
    }
    Write-Output "PowerShell $($PSVersionTable.PSVersion)"
    & "$PSScriptRoot\build.ps1" -OutputPath $exe
    if ($LASTEXITCODE -ne 0) { throw "Build failed with exit code $LASTEXITCODE" }
    & $exe
    $testExit = $LASTEXITCODE
}
catch {
    Write-Error $_
    $testExit = 2
}
finally {
    if (Test-Path -LiteralPath $buildDirectory) {
        $resolvedBuild = (Resolve-Path -LiteralPath $buildDirectory).Path
        $resolvedRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
        if ($resolvedBuild.StartsWith($resolvedRoot + [IO.Path]::DirectorySeparatorChar,
            [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolvedBuild -Recurse -Force
            Write-Output 'BUILD_ARTIFACT_CLEANED=1'
        }
    }
}

exit $testExit
