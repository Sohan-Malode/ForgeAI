$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$buildDirectory = Join-Path $root 'build'
$exe = Join-Path $buildDirectory 'CombinedSandbox.exe'
$exit = 2
try {
    if ($PSVersionTable.PSVersion -lt [Version]'5.1') { throw "Windows PowerShell 5.1+ required; found $($PSVersionTable.PSVersion)." }
    if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne [Runtime.InteropServices.Architecture]::X64) { throw 'Only Windows x64 can run this prototype.' }
    Write-Output "PowerShell $($PSVersionTable.PSVersion); OS architecture x64"
    & "$PSScriptRoot\build.ps1" -OutputPath $exe
    if ($LASTEXITCODE -ne 0) { throw "Build failed with exit code $LASTEXITCODE" }
    & $exe
    $exit = $LASTEXITCODE
}
catch { Write-Error $_; $exit = 2 }
finally {
    if (Test-Path -LiteralPath $buildDirectory) {
        $resolvedBuild = (Resolve-Path -LiteralPath $buildDirectory).Path
        if ($resolvedBuild.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolvedBuild -Recurse -Force
            Write-Output 'BUILD_ARTIFACT_CLEANED=1'
        }
    }
}
exit $exit
