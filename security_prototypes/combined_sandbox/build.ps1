param([string]$OutputPath = "$PSScriptRoot\build\CombinedSandbox.exe")
$ErrorActionPreference = 'Stop'

if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne [Runtime.InteropServices.Architecture]::X64) {
    throw 'The combined prototype launcher is currently x64 only.'
}
$compilerCandidates = @(
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
)
$compiler = $compilerCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $compiler) { throw 'The .NET Framework C# compiler was not found. Nothing will be installed automatically.' }
$outputDirectory = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
& $compiler /nologo /target:exe /platform:x64 "/out:$OutputPath" "$PSScriptRoot\launcher\CombinedSandbox.cs"
if ($LASTEXITCODE -ne 0) { throw "Combined launcher compilation failed with exit code $LASTEXITCODE" }
Write-Output "Built $OutputPath"
