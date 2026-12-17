param([string]$OutputPath = "$PSScriptRoot\build\StageBNativeLauncher.exe")
$ErrorActionPreference = 'Stop'

if (-not [Environment]::Is64BitOperatingSystem -or -not [Environment]::Is64BitProcess) {
    throw 'Stage B prototype requires a 64-bit Windows process and OS.'
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'The existing .NET Framework x64 C# compiler is required; nothing will be installed.'
}
$outDir = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
& $compiler /nologo /target:exe /platform:x64 /optimize+ "/out:$OutputPath" "$PSScriptRoot\launcher\StageBNativeLauncher.cs" "$PSScriptRoot\..\stage_c1\PathIntegrity.cs"
if ($LASTEXITCODE -ne 0) { throw "Stage B native launcher build failed with exit code $LASTEXITCODE" }
Write-Output "STAGE_B_LAUNCHER_BUILT=$OutputPath"
